"""What every chat begins with is read once and kept in files, and nothing is read a
second time (`assistant.models.kept`).

The turns run through the real engine and gateway against the scripted model server,
which reads as the engine does and counts what was new to it, and keeps its files in the
test's folder. No model, no network.
"""

import json
import re
import threading
from datetime import date
from itertools import pairwise

import drawn
import httpx
import pytest
from fake_model_server import (
    MARK,
    Stalled,
    final,
    overflow,
    read_text,
    reply,
    text_of,
    tool_call,
    written,
)

from assistant import volatile
from assistant.agent import engine, notes, security, top
from assistant.context import builder
from assistant.conversations import attachments, record, store, titles
from assistant.models import gateway, kept, server, wire
from assistant.tools import registry
from assistant.tools.tool import ToolResult

DANA = {"text": "call Dana", "date": "2024-05-16"}


@pytest.fixture
def db(tmp_path):
    """Somebody who has talked before, so every chat begins with the same."""
    path = tmp_path / "app.db"
    record.append_user(
        "an-earlier-chat", record.new_turn_id(), "hello", surface="web", db_path=path
    )
    return path


@pytest.fixture(autouse=True)
def ran(monkeypatch):
    monkeypatch.setattr(registry, "run", lambda name, args: ToolResult(f"{name} ok"))
    monkeypatch.setattr(security, "known_contacts", lambda: frozenset())


@pytest.fixture
def chat(db):
    return store.create_thread(db_path=db)


@pytest.fixture
def folder(keeping):
    return keeping.folder


def turn(db, thread, text, attached=(), **settings):
    return list(
        engine.run_turn(
            thread,
            text,
            surface="web",
            attachments=attachments.described(thread, attached, db_path=db),
            settings=engine.Settings(**settings),
            db_path=db,
        )
    )


def answers(events):
    return events[-1].text


def names(folder):
    """The files there, each by its number, in order."""
    return sorted(file.name for file in folder.iterdir())


def numbers(folder):
    return [name.partition("-")[0] for name in names(folder) if name.endswith(".bin")]


def loads(fake):
    return [name.partition("-")[0] for action, name in fake.files if action != "save"]


def last(fake, messages=None):
    """What the model had to read new for its last request, and how much the last
    `messages` of that request are (None: all but the two instruction messages)."""
    sent = fake.chats[-1].body["messages"]
    asked = sent[2:] if messages is None else sent[-messages:]
    return fake.reads[-1].new, sum(len(written(m)) for m in asked)


def restarted(fake):
    """The same server started again: nothing read, its files still there."""
    fake._held, fake._marks = {0: "", 1: ""}, {0: [], 1: []}
    gateway.use_transport(httpx.MockTransport(fake.handle))


# ---------- what is read ----------


def test_the_next_request_of_a_chat_is_read_from_its_last_message_on(
    keeping, db, chat, model_calls
):
    look = tool_call("list_events", {"date": "2024-05-16"})
    add = tool_call("add_reminder", DANA)
    keeping.script(reply("Hi."), final(tool_calls=[look]), reply("One thing."))
    turn(db, chat, "good morning")
    before = len(keeping.files)

    turn(db, chat, "what's on?")

    first, second = keeping.chats[-2:]
    new = keeping.reads[-2].new
    assert new == len(written(first.body["messages"][-1]))  # the message alone
    assert last(keeping, 1)[0] == last(keeping, 1)[1]  # the result alone
    assert second.body["messages"][-1]["role"] == "tool"

    keeping.script(final(tool_calls=[add]), reply("Done."))
    pause = turn(db, chat, "remind me to call Dana")[-1]
    list(engine.resolve_approval(chat, pause.data["request_id"], True, db_path=db))
    new, message = last(keeping, 1)
    assert new == message  # and after a yes
    assert len(keeping.files) == before  # no file inside a running chat
    assert [r["loaded_messages"] for r in model_calls][1:] == [0] * 4


def test_a_new_chat_after_a_long_one_begins_from_the_file(
    keeping, db, chat, model_calls
):
    keeping.script(*[reply("A long story. " * 50)] * 5)
    for n in range(4):
        turn(db, chat, f"tell me more, {n}")

    turn(db, store.create_thread(db_path=db), "hello there")

    assert loads(keeping) == ["2"]
    new, own = last(keeping)
    assert new == own
    assert model_calls[-1]["loaded_messages"] == 2
    assert model_calls[-1]["prepare_ms"] is not None


@pytest.mark.parametrize(
    ("made", "loaded"), [("summary", ["2"]), (builder.SHORTENED, [])]
)
def test_a_chat_that_was_made_shorter_goes_on_from_what_is_the_same(
    keeping, db, chat, made, loaded, monkeypatch
):
    """A summary takes the first message's place: from the file. A result in short form
    leaves the message before it: from there."""
    long = ToolResult("One thing at nine. " * 200)
    monkeypatch.setattr(registry, "run", lambda name, args: long)
    look = tool_call("list_events", {"date": "2024-05-16"})
    keeping.script(final(tool_calls=[look]), *[reply("Sure.")] * 3)
    turn(db, chat, "what's on?")
    turn(db, chat, "thanks")
    note = {"through": record.entries(chat, db_path=db)[-1].id}
    if made == "summary":
        note["text"] = "They asked what is on."
    record.append_note(chat, None, made, note, db_path=db)

    turn(db, chat, "and now?")

    assert loads(keeping) == loaded
    new, own = last(keeping)
    assert new == own if loaded else new < own


def test_after_a_start_the_first_message_waits_for_no_reading(keeping, db, chat):
    keeping.script(reply("Hi."), reply("Fine."))
    turn(db, chat, "hello")
    restarted(keeping)

    turn(db, chat, "how are you?")

    assert loads(keeping) == ["2"]
    new, own = last(keeping)
    assert new == own


def test_a_request_stopped_while_it_is_read_does_not_count_as_read(keeping, db, chat):
    silent = Stalled()
    keeping.script(silent)
    asking = threading.Thread(target=turn, args=(db, chat, "hello"))
    asking.start()
    assert silent.stalled.wait(5)
    engine.cancel(chat)
    asking.join(5)

    asked = kept.Reading.of(keeping.chats[-1].body)
    run = gateway._run()
    assert gateway._places["chat"].held(run) == asked  # it goes on from there
    assert not gateway._places["chat"].holds(run, asked)  # and has to be read on


# ---------- pictures ----------


def uploaded(db, thread, colour):
    return attachments.upload(thread, drawn.picture("PNG", colour=colour), db_path=db)[
        "id"
    ]


def test_a_chat_with_pictures_is_read_ahead_like_any_other(keeping, db, chat):
    keeping.script(*[reply("Fine.")] * 4)
    turn(db, chat, "which is nicer?", [uploaded(db, chat, c) for c in ("red", "blue")])
    turn(db, chat, "and this one?", [uploaded(db, chat, "green")])
    turn(db, store.create_thread(db_path=db), "something else")

    assert engine.read_ahead(chat, db_path=db)

    ahead = keeping.chats[-1]
    assert ahead.path == wire.READ
    sent = [drawn.as_sent(drawn.picture(colour=c)) for c in ("red", "blue", "green")]
    assert ahead.body["prompt"]["multimodal_data"] == sent
    assert ahead.body["prompt"]["prompt_string"].count(MARK) == 3
    # How many bookmarks pictures leave is not known, so what every chat begins with is
    # loaded from its file, not taken for there. It is not read again.
    assert loads(keeping) == ["2"]

    turn(db, chat, "thanks")
    new, message = last(keeping, 1)
    assert new == message  # nothing of the pictures is read again


def test_a_chat_in_which_somebody_typed_a_mark_is_not_read_ahead(
    keeping, db, chat, caplog
):
    keeping.script(*[reply("Fine.")] * 3)
    typed = "what is <__media_abcdefgh__> here?"
    turn(db, chat, typed, [uploaded(db, chat, "red")])
    turn(db, store.create_thread(db_path=db), "something else")
    before = len(keeping.chats)

    assert not engine.read_ahead(chat, db_path=db)

    assert len(keeping.chats) == before  # nothing was sent to be read
    assert answers(turn(db, chat, "well?")) == "Fine."


def test_a_reading_goes_on_from_the_pictures_it_begins_with():
    def of(*messages):
        return kept.Reading.of(
            wire.request(
                [{"role": "system", "content": "Be brief."}, *messages],
                tools=None,
                think=False,
                options={},
                schema=None,
                place=0,
            )
        )

    def user(text, *images):
        return {"role": "user", "content": text, "images": list(images)}

    one, both = of(user("", "a")), of(user("", "a", "b"))
    whole = of(user("these?", "a", "b"))
    assert one.unfinished and both.unfinished and not whole.unfinished
    assert both.begins_with(one) and whole.begins_with(one) and whole.begins_with(both)
    assert whole.begins_with(whole.first(1)) and not whole.first(1).unfinished
    assert not one.begins_with(both) and not one.begins_with(whole)
    assert not of(user("this?", "b")).begins_with(one)
    assert not of(user("this?", "b")).begins_with(both)
    assert not of({"role": "user", "content": "this?"}).begins_with(one)
    assert not whole.first(1).begins_with(one)
    assert not of(user("other", "a", "b")).begins_with(whole)


# ---------- the files are written ----------


def test_the_first_call_ever_writes_both_files_and_is_answered(keeping, db, chat):
    keeping.script(reply("Hello."))

    assert answers(turn(db, chat, "hi")) == "Hello."

    assert [action for action, _ in keeping.files] == ["save", "save"]
    assert numbers(keeping.folder) == ["1", "2"]
    assert len(names(keeping.folder)) == 2  # nothing half-written is left
    first, second = (
        (keeping.folder / name).read_text() for name in names(keeping.folder)
    )
    whole = keeping.chats[-1].body
    assert first == text_of({**whole, "messages": whole["messages"][:1]})
    assert second == text_of({**whole, "messages": whole["messages"][:2]})
    # each part was read once: the first text, the second, the message
    assert sum(read.new for read in keeping.reads) == keeping.reads[-1].whole

    restarted(keeping)
    before = names(keeping.folder)
    turn(db, store.create_thread(db_path=db), "hello")
    assert keeping.files[2:] == [("restore", before[1])]
    assert names(keeping.folder) == before


def test_what_a_person_interrupts_is_not_read_twice(keeping, db, chat):
    half = Stalled()
    keeping.script_reading(half)
    keeping.script(reply("Hello."))
    done = []
    ahead = threading.Thread(
        target=lambda: done.append(engine.read_ahead(None, db_path=db))
    )
    ahead.start()
    assert half.stalled.wait(5)
    begun = keeping.reads[0]

    assert answers(turn(db, chat, "hi")) == "Hello."

    ahead.join(5)
    assert done == [False]
    assert half.closed.is_set()
    assert keeping.reads[1].new == begun.new - begun.new // 2  # the other half
    assert numbers(keeping.folder) == ["1", "2"]


def test_a_request_without_the_menu_uses_no_file(keeping, db):
    """Nothing begins as it does: the menu is written down first."""
    list(gateway.stream_chat([{"role": "user", "content": "hi"}], **ALONE))
    assert keeping.files == []
    assert names(keeping.folder) == []


ALONE = {
    "purpose": "agent_step",
    "place": "chat",
    "lane": "foreground",
    "turn_id": None,
    "tools": None,
    "think": False,
}


# ---------- the name of a file ----------


def test_the_name_changes_with_what_shapes_the_reading_and_with_nothing_else(
    keeping, db, chat, tmp_path, monkeypatch
):
    monkeypatch.setattr(server.chat, "model", tmp_path / "model.gguf")
    monkeypatch.setattr(server.chat, "engine", tmp_path / "llama-server")

    def now(**settings):
        found = engine.keep_only_the_top(
            settings=engine.Settings(**settings), db_path=db
        )
        assert len(found) == 2
        return found

    base = now()
    turn(db, chat, "hello")
    assert names(keeping.folder) == sorted(base)  # the chat, its message and the time
    turn(db, store.create_thread(db_path=db), "something else")
    assert names(keeping.folder) == sorted(base)
    for file in keeping.folder.iterdir():
        file.unlink()

    seen = set(base)

    def another(**settings):
        found = now(**settings)
        assert seen.isdisjoint(found)  # both have another name
        seen.update(found)

    another(thinking="low")
    (tmp_path / "model.gguf").write_text("a model")
    another()
    (tmp_path / "PINNED").write_text("b1")
    another()
    monkeypatch.setattr(server.chat, "flags", ("-c", "64"))
    another()
    menu = registry.menu()
    monkeypatch.setattr(registry, "menu", lambda: menu[:-1])
    another()
    monkeypatch.setattr(top, "TEXT", top.TEXT + "\n- One more.")
    another()

    # what is known of the person is in the second text alone
    before = now()
    monkeypatch.setattr(top, "KNOWN_HEADING", "What you know")
    after = now()
    assert after[0] == before[0] and after[1] != before[1]


# ---------- a private chat ----------


def test_a_private_chat_goes_on_from_the_first_text_and_leaves_no_file(
    keeping, db, chat, tmp_path
):
    keeping.script(*[reply("Hello.")] * 3)
    turn(db, chat, "hi")
    restarted(keeping)
    before = {f.name: f.read_text() for f in keeping.folder.iterdir()}
    asked = len(keeping.files)
    token = volatile.current.set(volatile.Privacy(tmp_path / "private"))
    try:
        for text in ("a private marker", "and another"):
            turn(tmp_path / "private.db", "private-1", text)
    finally:
        volatile.current.reset(token)

    assert keeping.files[asked:] == [("restore", names(keeping.folder)[0])]
    assert {f.name: f.read_text() for f in keeping.folder.iterdir()} == before
    assert "private marker" not in str(before)


def test_the_first_chat_of_all_may_be_private_and_only_the_first_text_is_kept(
    keeping, db, tmp_path
):
    token = volatile.current.set(volatile.Privacy(tmp_path / "private"))
    try:
        turn(tmp_path / "private.db", "private-1", "a private marker")
    finally:
        volatile.current.reset(token)

    assert numbers(keeping.folder) == ["1"]
    [file] = keeping.folder.iterdir()
    assert file.read_text() == text_of(
        {
            **keeping.chats[-1].body,
            "messages": keeping.chats[-1].body["messages"][:1],
        }
    )


# ---------- what is the same for everyone ----------


@pytest.fixture
def shared(tmp_path, monkeypatch):
    """The folder beside the model that every profile on this Mac has."""
    folder = tmp_path / "beside-the-model"
    folder.mkdir()
    monkeypatch.setattr(server.chat, "shared", folder)
    return folder


def new_profile(keeping, monkeypatch, path):
    """The app started with a profile nobody has talked in: its record."""
    path.mkdir()
    keeping.folder = path / "reading"
    keeping.folder.mkdir()
    monkeypatch.setattr(server.chat, "reading", keeping.folder)
    restarted(keeping)
    keeping.requests.clear()
    keeping.reads.clear()
    return path / "app.db"


def test_a_new_profile_begins_with_what_another_has_read(
    keeping, db, chat, shared, monkeypatch, tmp_path
):
    turn(db, chat, "hi")
    first, _ = names(keeping.folder)
    assert names(shared) == [first]
    everyones = len((shared / first).read_text())

    db = new_profile(keeping, monkeypatch, tmp_path / "new")
    turn(db, store.create_thread(db_path=db), "hello")

    assert keeping.files[0] == ("restore", first)
    assert (
        sum(read.new for read in keeping.reads) == keeping.reads[-1].whole - everyones
    )
    assert numbers(keeping.folder) == ["1", "2"] and names(shared) == [first]


def test_a_damaged_file_of_everyones_is_read_and_shared_again(
    keeping, db, chat, shared, monkeypatch, tmp_path
):
    turn(db, chat, "hi")
    (first,) = names(shared)
    text = (shared / first).read_text()
    (shared / first).write_text("half of it")
    keeping.script(reply("Hello."))

    db = new_profile(keeping, monkeypatch, tmp_path / "new")

    assert answers(turn(db, store.create_thread(db_path=db), "hello")) == "Hello."
    assert loads(keeping) == ["1"]
    assert (shared / first).read_text() == text


def test_of_everyones_files_the_two_used_last_stay(
    keeping, db, chat, shared, monkeypatch, tmp_path
):
    turn(db, chat, "hi")
    (first,) = names(shared)
    turn(db, chat, "think about it", thinking="low")
    (second,) = {*names(shared)} - {first}

    db = new_profile(keeping, monkeypatch, tmp_path / "new")
    chat = store.create_thread(db_path=db)
    turn(db, chat, "hi")  # with the first one
    turn(db, chat, "think hard", thinking="high")

    assert len(names(shared)) == 2
    assert first in names(shared) and second not in names(shared)


def test_a_jobs_instructions_are_read_before_its_first_request_and_shared(
    keeping, shared, monkeypatch, tmp_path
):
    first, second = "Say one word. " + LONG, "Say two words."

    def request(text):
        keeping.script(reply("Lines."))
        asked = [
            {"role": "system", "content": text},
            {"role": "user", "content": "Hi."},
        ]
        gateway.chat(asked, purpose="distill", kept=(1,))
        message = keeping.chats[-1].body["messages"][-1]
        assert keeping.reads[-1].new == len(written(message))  # that alone was read

    gateway.read_instructions("distill", first)
    assert [call.lane for call in keeping.chats] == ["background"] * len(keeping.chats)
    assert max(read.new for read in keeping.reads) < kept.PART * 1.5  # in parts
    (file,) = names(shared)
    assert file.startswith("distill-1-") and names(keeping.folder) == [file]
    request(first)
    calls = len(keeping.requests)
    gateway.read_instructions("distill", first)
    assert len(keeping.requests) == calls  # it is there

    new_profile(keeping, monkeypatch, tmp_path / "new")
    request(first)
    assert names(keeping.folder) == [file]

    gateway.read_instructions("distill", second)  # an update of the app
    assert len(names(shared)) == 1 and names(shared) == names(keeping.folder) != [file]


def test_a_folder_on_another_disk_shares_nothing(
    keeping, db, chat, shared, monkeypatch
):
    def other_disk(*args):
        raise OSError(18, "Cross-device link")

    monkeypatch.setattr(kept.os, "link", other_disk)
    keeping.script(reply("Hello."))
    assert answers(turn(db, chat, "hi")) == "Hello."
    assert numbers(keeping.folder) == ["1", "2"] and names(shared) == []


# ---------- the side place ----------


def test_each_job_in_the_side_place_begins_from_its_own_file(keeping, db, chat):
    def noted(text):
        found = {"wrong": [], "name": None, "lines": [{"heading": "none", "line": ""}]}
        keeping.script(reply(json.dumps(found)))
        notes.take([], [], text, date(2026, 12, 23))
        message_alone()

    def named():
        keeping.script(reply(json.dumps({"title": "Running"})))
        assert titles.name(chat, db_path=db) == "Running"
        message_alone()

    def message_alone():
        asked = keeping.chats[-1].body["messages"][-1]
        assert keeping.reads[-1].new == len(written(asked))

    turn(db, chat, "good morning")
    noted("I run.")
    named()
    own = [name for name in names(keeping.folder) if not name[0].isdigit()]
    assert [name.rpartition("-")[0] for name in own] == ["chat_title-1", "notes-1"]
    for name in own:  # nothing the person said
        text = (keeping.folder / name).read_text()
        assert "good morning" not in text and "I run" not in text

    noted("And I swim.")
    noted("And I row.")  # it holds the beginning still
    named()
    assert loads(keeping) == ["notes", "chat_title"]

    gateway.forget_files()  # those of the chats come and go
    assert names(keeping.folder) == own
    gateway.clear_side()
    named()
    assert loads(keeping) == ["notes", "chat_title", "chat_title"]


# ---------- a job nobody waits for ----------

LONG = " ".join(f"line {n}" for n in range(900))  # read in three parts and a rest


def job(text=LONG, lane="background", kept=()):
    """A job of Splash's own that has `text` read in the side place."""
    asked = [
        {"role": "system", "content": "Say what it is about."},
        {"role": "user", "content": text},
    ]
    said = gateway.chat(asked, purpose="distill", lane=lane, kept=kept)
    return said.content


def texts(fake):
    """What a place was sent to read, request by request."""
    return [
        text_of(seen.body) if seen.path == wire.CHAT else read_text(seen.body["prompt"])
        for seen in fake.chats
    ]


def test_a_job_nobody_waits_for_has_a_long_text_read_in_parts(keeping, model_calls):
    keeping.script(reply("Lines."))

    assert job() == "Lines."

    *parts, whole = texts(keeping)
    assert len(parts) == 3 and len(keeping.replies) == 1
    for before, after in pairwise([*parts, whole]):
        assert after.startswith(before)  # each goes on from the one before it
    for part in parts:
        assert re.search(r" line \d+$| line$", part)  # no word is cut
    new = [read.new for read in keeping.reads]
    assert max(new) < kept.PART * 1.5 and sum(new) == len(whole)
    assert len(model_calls) == 1  # one job, one record


@pytest.mark.parametrize("lane", ["foreground", "ahead", "alongside"])
def test_what_somebody_waits_for_is_read_in_one_go(keeping, lane):
    job(lane=lane)

    assert len(keeping.chats) == 1


def test_a_person_waits_for_the_part_that_is_read(keeping, db, chat):
    silent, stopped = Stalled(), []
    keeping.script_reading(silent)

    def summed_up():
        with pytest.raises(gateway.Preempted):
            job()
        stopped.append(True)

    beside = threading.Thread(target=summed_up)
    beside.start()
    assert silent.stalled.wait(5)

    turn(db, chat, "hi")
    beside.join(5)

    assert stopped and silent.closed.is_set()
    assert [seen.purpose for seen in keeping.chats].count("distill") == 1
    before = len(keeping.reads)
    job()  # later: it goes on from what was read by then
    again = keeping.reads[before:]
    assert sum(read.new for read in again) < again[-1].whole


def test_the_beginning_of_such_a_job_is_kept_and_its_words_are_not(keeping, db):
    job(kept=(1,))
    before = len(keeping.reads)
    job("Something else. " + LONG, kept=(1,))

    [own] = [name for name in names(keeping.folder) if name.startswith("distill-")]
    beginning = (keeping.folder / own).read_text()
    assert "Say what it is about." in beginning and "line" not in beginning
    again = keeping.reads[before:]
    assert max(read.new for read in again) < kept.PART * 1.5
    assert sum(read.new for read in again) == again[-1].whole - len(beginning)


def test_what_does_not_fit_the_window_is_refused_before_a_word_is_read(keeping):
    keeping.script(overflow(30000, server.WINDOW))

    with pytest.raises(gateway.ContextOverflow):
        job(LONG * 3)

    assert len(keeping.chats) == 1


# ---------- something goes wrong ----------


def test_a_damaged_file_is_deleted_and_the_reply_comes(keeping, db, chat, caplog):
    turn(db, chat, "hi")
    damaged = keeping.folder / names(keeping.folder)[1]
    damaged.write_text("half of it")
    keeping.script(reply("Hello."))
    restarted(keeping)

    events = turn(db, store.create_thread(db_path=db), "hello")

    assert answers(events) == "Hello."
    assert loads(keeping) == ["2", "1"]  # the shorter one instead
    assert keeping.holds(0).startswith(damaged.read_text())  # and it is written again
    assert "is no good" in caplog.text


def test_a_server_that_loads_nothing_gives_up_the_files(keeping, db, chat):
    turn(db, chat, "hi")
    held = [
        f.open("rb") for f in keeping.folder.iterdir()
    ]  # so no number is given again
    old = {f.name: f.stat().st_ino for f in keeping.folder.iterdir()}
    keeping.refuses.add("restore")
    restarted(keeping)
    keeping.script(reply("Hello."))

    assert answers(turn(db, store.create_thread(db_path=db), "hello")) == "Hello."

    assert loads(keeping) == ["2", "1"]
    now = {f.name: f.stat().st_ino for f in keeping.folder.iterdir()}
    for file in held:
        file.close()
    assert now.keys() == old.keys()  # both read and written again
    assert set(now.values()).isdisjoint(old.values())


def test_a_server_that_writes_nothing_answers_all_the_same(keeping, db, chat):
    keeping.refuses.add("save")
    keeping.script(reply("Hello."), reply("Fine."))
    assert answers(turn(db, chat, "hi")) == "Hello."
    assert answers(turn(db, chat, "how are you?")) == "Fine."
    assert names(keeping.folder) == []
    assert last(keeping, 1)[0] == last(keeping, 1)[1]


def test_without_a_folder_no_file_is_asked_for(keeping, db, chat):
    keeping.folder.rmdir()
    keeping.script(reply("Hello."))
    assert answers(turn(db, chat, "hi")) == "Hello."
    assert keeping.files == []
    assert len(keeping.chats) == 1


def test_a_reading_that_fails_does_not_fail_the_reply(keeping, db, chat, caplog):
    keeping.script_reading(httpx.ReadError("gone"))
    keeping.script(reply("Hello."))
    assert answers(turn(db, chat, "hi")) == "Hello."
    assert "was not read ahead" in caplog.text


@pytest.fixture
def erased_meanwhile(keeping):
    """The person erases something before the server is done with a file."""
    asked = keeping._slot

    def slot(seen, place):
        gateway.forget_files()
        return asked(seen, place)

    keeping._slot = slot


def test_a_file_that_was_erased_while_it_is_written_is_not_kept(
    keeping, db, chat, erased_meanwhile
):
    keeping.script(reply("Hello."))
    assert answers(turn(db, chat, "hi")) == "Hello."
    assert names(keeping.folder) == []


def test_nor_is_one_the_other_place_writes(keeping, db, erased_meanwhile):
    engine.read_the_top(db_path=db)
    assert "/slots/1" in [seen.path for seen in keeping.requests]  # it wrote one
    assert names(keeping.folder) == []


def test_there_is_one_file_for_each_number_of_messages(keeping, db, chat):
    turn(db, chat, "hi")
    old = names(keeping.folder)
    turn(db, chat, "think about it", thinking="low")
    assert numbers(keeping.folder) == ["1", "2"]
    assert set(names(keeping.folder)).isdisjoint(old)
