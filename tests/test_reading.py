"""When the model reads ahead, and when the files of what every chat begins with are
deleted (`assistant.agent.reading`): the worker on its own, then the whole app.

Everything runs against the scripted model server, which keeps its files in the test's
folder. No model, no network.
"""

import asyncio
import contextlib
import threading
import time
from types import SimpleNamespace

import drawn
import httpx
import pytest
import test_api_app as web
import test_turn_engine as turns
from fake_model_server import Stalled, reply, text_of, written
from fastapi.testclient import TestClient
from kept_note import keep

from assistant import mail_copy, volatile
from assistant.agent import engine, reading, security
from assistant.api import private_chat
from assistant.conversations import attachments, record, store
from assistant.mcp import keychain, signin
from assistant.models import gateway, kept, server
from assistant.tools import registry
from assistant.tools.tool import ToolResult

names, connector = web.names, web.connector
signing = web.signing


@pytest.fixture
def model_server(keeping):
    """The fixtures of the app's tests get the server that keeps files."""
    return keeping


@pytest.fixture
def db(tmp_path):
    """Somebody who has talked before, so every chat begins with the same."""
    path = tmp_path / "app.db"
    chat_with(path, "hello")
    return path


@pytest.fixture
def ran(monkeypatch):
    monkeypatch.setattr(registry, "run", lambda name, args: ToolResult(f"{name} ok"))
    monkeypatch.setattr(security, "known_contacts", lambda: frozenset())


@pytest.fixture
def start(monkeypatch, tmp_path):
    """The app starts as it does, reading ahead included. Traces go to a folder of this
    test."""
    monkeypatch.setattr(web.recorder, "TRACE_DIR", tmp_path / "traces")
    monkeypatch.setattr(security, "known_contacts", lambda: frozenset())


@pytest.fixture
def quick(monkeypatch):
    monkeypatch.setattr(reading, "OPENED_SECONDS", 0.15)
    monkeypatch.setattr(reading, "_LOOK_SECONDS", 0.01)
    monkeypatch.setattr(reading, "_LEAVE_SECONDS", 0.05)


@pytest.fixture
def ahead(db, keeping, ran, quick):
    """The model reads ahead, and has read what a new chat begins with."""
    reading.start(settings=engine.Settings, db_path=db)
    reading.ready()
    web.until(lambda: len(files(keeping)) == 2, "the first reading")
    settled()
    return keeping


def settled():
    """Until nothing is read and nothing is about to be. Room in a long chat, which
    waits until nobody talks, is not."""

    def quiet():
        reader = reading._reader
        return (
            reader._soon() is None and reader._reading is None and not reader._leaving
        )

    web.until(quiet, "the reading to end")


def chat_with(db, text):
    thread_id = store.create_thread(db_path=db)
    turn_id = record.new_turn_id()
    record.append_user(thread_id, turn_id, text, surface="web", db_path=db)
    record.append_assistant(thread_id, turn_id, "Yes.", stop_reason="stop", db_path=db)
    return thread_id


def turn(db, thread_id, text):
    list(engine.run_turn(thread_id, text, surface="web", db_path=db))


def files(fake):
    """What is in each file of the chat's place; a half-written one is not there under
    its name yet."""
    found = {}
    for file in fake.folder.glob("[0-9]*.bin"):
        with contextlib.suppress(FileNotFoundError):  # deleted meanwhile
            found[file.name] = file.read_text()
    return found


def read_ahead(fake):
    """The chats read ahead: what each one's last message says."""
    return [
        seen.json["messages"][-2]["content"].partition("]\n")[2]
        if seen.json["messages"][-1]["role"] == "assistant"
        else None  # what a new chat begins with
        for seen in fake.chats
        if seen.purpose == "read_ahead"
    ]


# ---------- the worker ----------


def test_before_it_is_started_nothing_is_read(keeping, db):
    reading.ready()
    reading.refresh()
    assert reading.turn_ended("a-chat") is False
    reading.gone("a-chat")
    time.sleep(0.05)
    assert keeping.requests == []


def test_of_five_chats_opened_at_once_only_the_last_is_read(ahead, db):
    chats = [chat_with(db, f"chat {n}") for n in range(5)]
    before = len(ahead.reads)
    for thread_id in chats:
        reading.ready(thread_id, opened=True)
        time.sleep(0.01)
    web.until(lambda: len(ahead.reads) > before, "the last chat")
    settled()

    assert read_ahead(ahead)[-1] == "chat 4"
    assert len(ahead.reads) == before + 1
    ahead.script(reply("Fine."))
    turn(db, chats[-1], "and now?")
    said = ahead.chats[-1].body["messages"][-1]
    assert ahead.reads[-1].new == len(written(said))  # its message alone


def test_a_chat_opened_while_another_is_read_stops_that_one(ahead, db):
    one, two = chat_with(db, "chat one"), chat_with(db, "chat two")
    silent = Stalled()
    ahead.script_reading(silent)
    reading.ready(one, opened=True)
    assert silent.stalled.wait(5)
    reading.ready(one, opened=True)  # the same again changes nothing
    time.sleep(0.05)
    assert not silent.closed.is_set()

    reading.ready(two, opened=True)

    assert silent.closed.wait(5)
    settled()
    assert read_ahead(ahead)[-2:] == ["chat one", "chat two"]


def test_a_turn_that_begins_while_its_chat_is_read_goes_on_from_there(ahead, db):
    thread_id = chat_with(db, "a long story " * 30)
    silent = Stalled()
    ahead.script_reading(silent)
    reading.ready(thread_id, opened=True)
    assert silent.stalled.wait(5)
    half = ahead.reads[-1]
    ahead.script(reply("Fine."))

    turn(db, thread_id, "and now?")

    assert silent.closed.is_set()
    settled()
    assert ahead.reads[-1].purpose == "agent_step"  # nothing is read after it
    said = len(written(ahead.chats[-1].body["messages"][-1]))
    assert ahead.reads[-1].new == half.new - half.new // 2 + said


def test_a_wish_is_dropped_when_a_turn_begins_first(ahead, db):
    thread_id = chat_with(db, "chat one")
    before = len(read_ahead(ahead))
    reading.ready(thread_id, opened=True)
    ahead.script(reply("Fine."))
    turn(db, thread_id, "hello again")
    time.sleep(0.25)
    assert len(read_ahead(ahead)) == before


# ---------- room in a long chat ----------


def purposes(fake):
    return [seen.purpose for seen in fake.chats]


@pytest.fixture
def lively(db, keeping, ran, quick, monkeypatch):
    """The model reads ahead for somebody whose chat has grown long: room is due in it,
    though the next turn still fits. The chat, and what sends a message in it."""
    room = turns.summary_settings(db)

    def settings():
        return engine.Settings(context=room, room_waits=True)

    thread_id = store.create_thread(db_path=db)
    turns.seed(
        db, [(f"question {n}", turns.LONG_ANSWER) for n in range(6)], thread=thread_id
    )
    reading.start(settings=settings, db_path=db)
    reading.ready()
    web.until(lambda: len(files(keeping)) == 2, "the first reading")
    settled()

    def ask(text):
        said = {"surface": "web", "settings": settings(), "db_path": db}
        list(engine.run_turn(thread_id, text, **said))
        reading.turn_ended(thread_id, db_path=db)

    return thread_id, ask


def answers(seen):
    return reply(turns.DIGEST if seen.purpose == "summary" else "Fine.")


def summaries(db, thread_id):
    return [
        e
        for e in record.entries(thread_id, db_path=db)
        if e.kind == "note" and e.payload["what"] == "summary"
    ]


def test_room_is_made_once_nobody_has_talked_for_a_while(
    lively, db, keeping, monkeypatch
):
    thread_id, ask = lively
    keeping.script(*[answers] * 20)
    ask("and now?")
    ask("and then?")
    time.sleep(0.1)
    assert purposes(keeping)[-2:] == ["agent_step"] * 2  # they may go on

    monkeypatch.setattr(reading, "QUIET_SECONDS", 0.05)
    ask("that is all")

    web.until(lambda: purposes(keeping)[-1] == "read_ahead", "the room")
    settled()
    since = purposes(keeping)[purposes(keeping).index("summary") :]
    assert set(since[:-1]) == {"summary"} and summaries(db, thread_id)
    asked = len(keeping.requests)
    time.sleep(0.15)
    assert len(keeping.requests) == asked  # once


def test_a_message_within_that_time_puts_it_off(lively, db, keeping, monkeypatch):
    thread_id, ask = lively
    silent = Stalled(after=reply("Fine."))
    keeping.script(answers, silent)
    monkeypatch.setattr(reading, "QUIET_SECONDS", 0.1)
    ask("and now?")
    said = {"surface": "web", "db_path": db}
    talking = threading.Thread(
        target=lambda: list(engine.run_turn(thread_id, "wait", **said))
    )
    talking.start()
    assert silent.stalled.wait(5)
    time.sleep(0.15)  # now it would have been due

    silent.finish()
    talking.join(5)
    settled()
    time.sleep(0.05)

    assert "summary" not in purposes(keeping) and reading._reader._wish is None


def test_they_begin_to_speak_while_room_is_made(lively, db, keeping, monkeypatch):
    thread_id, ask = lively
    silent = Stalled()
    keeping.script(answers, silent)
    monkeypatch.setattr(reading, "QUIET_SECONDS", 0.05)
    ask("and now?")
    assert silent.stalled.wait(5)
    assert purposes(keeping)[-1] == "summary"

    reading.along(thread_id, "one more", None, db_path=db)

    web.until(lambda: keeping.holds().endswith("one more"), "their words")
    assert silent.closed.is_set() and not summaries(db, thread_id)


def test_words_they_never_send_only_put_the_room_off(lively, db, keeping, monkeypatch):
    thread_id, ask = lively
    keeping.script(*[answers] * 20)
    ask("and now?")
    monkeypatch.setattr(reading, "QUIET_SECONDS", 0.05)

    reading.along(thread_id, "one more", None, db_path=db)

    web.until(lambda: "summary" in purposes(keeping), "the room")
    settled()
    assert not keeping.holds().endswith("one more")


def test_a_long_chat_that_is_opened_is_read_first_and_gets_room_later(
    lively, db, keeping, monkeypatch
):
    thread_id, _ = lively
    keeping.script(*[answers] * 20)
    reading.ready(thread_id, opened=True)
    web.until(lambda: "question 5" in keeping.holds(), "the chat")
    settled()
    assert "summary" not in purposes(keeping)
    assert reading._reader._wish.quiet  # it waits

    monkeypatch.setattr(reading, "QUIET_SECONDS", 0.05)
    reading.ready(thread_id, opened=True)

    web.until(lambda: "summary" in purposes(keeping), "the room")


def test_while_it_waits_what_changed_for_every_chat_is_read(
    lively, keeping, monkeypatch
):
    _, ask = lively
    keeping.script(answers)
    ask("and now?")
    monkeypatch.setattr(engine.top, "KNOWN_HEADING", "What you know of them now")

    reading.refresh()

    web.until(lambda: len(files(keeping)) == 2, "the file")
    assert "What you know of them now" in keeping.holds()


def test_while_it_waits_a_deleted_chats_words_go(ahead, db):
    stays, deleted = chat_with(db, "one"), chat_with(db, "two")
    ahead.script(reply("Fine."))
    turn(db, deleted, "a secret")
    reading.turn_ended(stays, db_path=db)

    reading.gone(deleted)

    web.until(lambda: "a secret" not in ahead.holds(), "the words to go")
    settled()
    assert reading._reader._wish.chat.thread_id == stays  # and it still waits


# ---------- what the next chat begins with ----------


@pytest.fixture
def noted(ahead, db):
    """A chat in which they said something that was noted. It goes on with what it was
    told; what a new one begins with is another text now, and its file is gone."""
    thread_id = store.create_thread(db_path=db)
    turn(db, thread_id, "I went to the lake")
    keep(db, "Likes to draw")
    reading.turn_ended(thread_id, db_path=db)
    assert len(files(ahead)) == 1
    return thread_id


def test_once_nobody_talks_the_next_chat_is_made_ready_beside_this_one(
    noted, ahead, db, monkeypatch
):
    monkeypatch.setattr(reading, "QUIET_SECONDS", 0.05)

    reading.turn_ended(noted, db_path=db)

    web.until(lambda: len(files(ahead)) == 2, "the file")
    settled()
    assert "Likes to draw" in files(ahead)[max(files(ahead))]
    beside = ahead.chats[-1]
    assert (beside.lane, beside.body["id_slot"]) == ("background", 1)
    for thread_id in (noted, store.create_thread(db_path=db)):
        turn(db, thread_id, "good morning")
        message = ahead.chats[-1].body["messages"][-1]
        assert ahead.reads[-1].new == len(written(message))  # that alone was read


def test_after_a_goodbye_the_next_chat_is_made_ready_at_once(noted, ahead, db):
    assert reading.QUIET_SECONDS == 60
    reading.over(noted, db_path=db)

    web.until(lambda: len(files(ahead)) == 2, "the file", 3)
    settled()
    turn(db, store.create_thread(db_path=db), "good morning")
    message = ahead.chats[-1].body["messages"][-1]
    assert ahead.reads[-1].new == len(written(message))  # that alone was read


def test_a_goodbye_stops_no_reading_of_another_chat(ahead, db):
    other = chat_with(db, "I went to the lake")
    silent = Stalled()
    ahead.script_reading(silent)
    reading.ready(other, db_path=db)
    assert silent.stalled.wait(5)

    reading.over(chat_with(db, "bye"), db_path=db)

    assert not silent.closed.wait(0.1)
    silent.finish()


def test_the_next_chat_is_made_ready_in_parts(noted, ahead, db, monkeypatch):
    monkeypatch.setattr(kept, "PART", 200)
    monkeypatch.setattr(reading, "QUIET_SECONDS", 0.05)
    before = len(ahead.chats)

    reading.turn_ended(noted, db_path=db)

    web.until(lambda: len(files(ahead)) == 2, "the file")
    settled()
    beside = [
        read
        for seen, read in zip(ahead.chats[before:], ahead.reads[before:], strict=True)
        if seen.lane == "background"
    ]
    assert len(beside) > 3 and max(read.new for read in beside) < 500
    turn(db, store.create_thread(db_path=db), "good morning")
    message = ahead.chats[-1].body["messages"][-1]
    assert ahead.reads[-1].new == len(written(message))  # that alone was read


def test_they_begin_to_speak_while_the_next_chat_is_made_ready(
    noted, ahead, db, monkeypatch
):
    silent = Stalled()
    ahead.script_reading(silent)
    monkeypatch.setattr(reading, "QUIET_SECONDS", 0.05)
    reading.turn_ended(noted, db_path=db)
    assert silent.stalled.wait(5)

    reading.along(noted, "one more", None, db_path=db)

    web.until(lambda: ahead.holds().endswith("one more"), "their words")
    assert silent.closed.is_set()
    web.until(lambda: len(files(ahead)) == 2, "the file, once they are quiet again")


# ---------- a picture, while they write about it ----------


def upload(db, thread_id, colour):
    """A picture uploaded to the chat, as the app says it."""
    data = drawn.picture("PNG", colour=colour)
    picture = attachments.upload(thread_id, data, db_path=db)["id"]
    reading.uploaded(thread_id, picture)
    reading.ready(thread_id, db_path=db)
    return picture


def ask(db, thread_id, text, pictures):
    attached = attachments.described(thread_id, pictures, db_path=db)
    list(
        engine.run_turn(
            thread_id, text, surface="web", attachments=attached, db_path=db
        )
    )


def after_the_pictures(fake):
    """How much of the last request comes after the last picture of its message."""
    asked = text_of(fake.chats[-1].body)
    picture = fake.chats[-1].json["messages"][-1]["images"][-1]
    return len(asked) - asked.rindex(picture) - len(picture)


@pytest.mark.parametrize("new", [False, True])
def test_a_picture_is_read_while_they_write_and_the_message_goes_on_from_it(
    ahead, db, new
):
    thread_id = store.create_thread(db_path=db) if new else chat_with(db, "hello")
    red = upload(db, thread_id, "red")
    settled()
    assert ahead.holds().endswith(drawn.as_sent(drawn.picture(colour="red")))
    blue = upload(db, thread_id, "blue")
    settled()
    sent = drawn.as_sent(drawn.picture(colour="blue"))
    assert ahead.holds().endswith(sent)
    # the second was read alone, with what stands between the two
    assert ahead.reads[-1].new - len(sent) < 80
    loaded = len(ahead.files)
    ahead.script(reply("The red one."))

    ask(db, thread_id, "which is nicer?", [red, blue])

    assert ahead.reads[-1].purpose == "agent_step"
    assert ahead.reads[-1].new == after_the_pictures(ahead)
    assert len(ahead.files) == loaded


def test_a_picture_uploaded_while_another_is_read_goes_on_from_there(ahead, db):
    thread_id = chat_with(db, "hello")
    silent = Stalled()
    ahead.script_reading(silent)
    red = upload(db, thread_id, "red")
    assert silent.stalled.wait(5)
    half = ahead.reads[-1]

    blue = upload(db, thread_id, "blue")

    settled()
    assert silent.closed.is_set()
    first, second = (
        drawn.as_sent(drawn.picture(colour=colour)) for colour in ("red", "blue")
    )
    assert ahead.reads[-1].new < half.new - half.new // 2 + len(second) + 80
    assert first in ahead.holds() and ahead.holds().endswith(second)
    ahead.script(reply("Red."))
    ask(db, thread_id, "which?", [red, blue])
    assert ahead.reads[-1].new == after_the_pictures(ahead)


def test_after_a_picture_is_taken_out_only_the_message_is_read_again(ahead, db):
    thread_id = chat_with(db, "hello")
    reading.ready(thread_id)
    settled()
    loaded = len(ahead.files)
    upload(db, thread_id, "red")
    settled()
    blue = upload(db, thread_id, "blue")
    settled()
    ahead.script(reply("Blue."), reply("Yes."))

    ask(db, thread_id, "what is it?", [blue])

    seen = ahead.chats[-1].json["messages"][-1]["images"]
    assert seen == [drawn.as_sent(drawn.picture(colour="blue"))]
    message = ahead.chats[-1].body["messages"][-1]
    assert after_the_pictures(ahead) < ahead.reads[-1].new == len(written(message))
    assert len(ahead.files) == loaded

    # the picture left out is of no later message
    green = upload(db, thread_id, "green")
    settled()
    ask(db, thread_id, "and this?", [green])
    assert ahead.reads[-1].new == after_the_pictures(ahead)
    assert len(ahead.chats[-1].json["messages"][-1]["images"]) == 1


def test_an_opened_chat_is_read_with_the_picture_uploaded_to_it(ahead, db):
    thread_id = chat_with(db, "hello")
    upload(db, thread_id, "red")
    settled()
    read = len(ahead.reads)
    reading.ready(thread_id, opened=True)
    settled()
    assert len(ahead.reads) == read  # the page asks for the chat: nothing to do


def test_a_deleted_chats_picture_leaves_the_place(ahead, db):
    thread_id = chat_with(db, "hello")
    upload(db, thread_id, "red")
    settled()
    assert gateway.has_read(thread_id)
    reading.gone(thread_id)
    settled()
    assert drawn.as_sent(drawn.picture(colour="red")) not in ahead.holds()
    assert reading._reader._uploaded == {}


def test_a_model_that_does_not_see_is_sent_no_picture_ahead(ahead, db, monkeypatch):
    monkeypatch.setattr(server, "TAKES", ())
    thread_id = chat_with(db, "hello")
    upload(db, thread_id, "red")
    settled()
    assert "image_url" not in ahead.holds()


def test_nothing_is_read_while_the_models_are_put_away(db, keeping, ran, quick):
    away = [True]
    reading.start(settings=engine.Settings, db_path=db, away=lambda: away[0])
    reading.ready()
    time.sleep(0.1)
    assert keeping.requests == []
    away[0] = False
    reading.ready()
    web.until(lambda: len(files(keeping)) == 2, "the reading once they are back")


def test_a_chat_deleted_while_it_is_read_leaves_the_place(ahead, db):
    thread_id = chat_with(db, "a secret " * 20)
    silent = Stalled()
    ahead.script_reading(silent)
    reading.ready(thread_id, opened=True)
    assert silent.stalled.wait(5)
    assert "a secret" in ahead.holds()

    reading.gone(thread_id)

    assert silent.closed.wait(5)
    settled()
    assert ahead.holds() == files(ahead)[max(files(ahead))]  # a new chat's beginning
    assert not gateway.has_read(thread_id)


def test_a_chat_deleted_while_the_place_holds_it_leaves_it(ahead, db):
    kept, deleted = chat_with(db, "one"), chat_with(db, "two")
    ahead.script(reply("Fine."), reply("Fine."))
    turn(db, deleted, "a secret")
    read = len(ahead.reads)

    reading.gone(kept)  # it is not in there: nothing to do
    time.sleep(0.1)
    assert "a secret" in ahead.holds()

    reading.gone(deleted)
    web.until(lambda: "a secret" not in ahead.holds(), "the words to go")
    settled()
    assert ahead.holds() == files(ahead)[max(files(ahead))]
    assert len(ahead.reads) == read  # loaded, not read


def test_the_words_go_also_when_the_first_try_fails(ahead, db):
    thread_id = chat_with(db, "one")
    ahead.script(reply("Fine."))
    turn(db, thread_id, "a secret")
    handle, failing = ahead.handle, [True]

    def busy(request):
        if failing and "/slots/" in str(request.url):
            failing.clear()
            raise httpx.ReadError("gone")
        return handle(request)

    ahead.handle = busy
    run = httpx.MockTransport(lambda request: ahead.handle(request))
    gateway._places["chat"]._run = run  # the same run of the server
    gateway.use_transport(run)

    reading.gone(thread_id)

    web.until(lambda: not failing, "the try that fails")
    web.until(lambda: "a secret" not in ahead.holds(), "the words to go")


def test_what_changed_for_every_chat_is_read_again_and_the_old_file_is_gone(
    ahead, db, monkeypatch
):
    old = files(ahead)
    heading = engine.top.KNOWN_HEADING
    monkeypatch.setattr(engine.top, "KNOWN_HEADING", "What you know of them now")

    reading.refresh()

    assert files(ahead).keys() == {min(old)}  # at once: the first text is the same
    settled()
    assert len(files(ahead)) == 2
    assert not any(heading in text for text in files(ahead).values())
    assert "What you know of them now" in ahead.holds()
    reading.refresh()  # nothing changed: nothing is asked
    asked = len(ahead.requests)
    time.sleep(0.05)
    assert len(ahead.requests) == asked


def test_a_file_that_is_missing_is_written_from_what_the_place_holds(ahead):
    """Something was changed while it was read, and the change was told after."""
    second = max(files(ahead))
    (ahead.folder / second).unlink()
    read = len(ahead.reads)

    reading.refresh()

    settled()
    assert second in files(ahead)
    assert sum(r.new for r in ahead.reads[read:]) == 0
    asked = len(ahead.requests)
    reading.ready()
    settled()
    assert len(ahead.requests) == asked  # nothing left to do


def test_the_chat_they_are_in_is_what_is_read_again(ahead, db, monkeypatch):
    thread_id = chat_with(db, "chat one")
    ahead.script(reply("Fine."))
    turn(db, thread_id, "we are here")
    assert reading.turn_ended(thread_id) is False  # nothing changed for every chat
    monkeypatch.setattr(engine.top, "KNOWN_HEADING", "What you know of them now")
    assert reading.turn_ended(thread_id) is True
    assert len(files(ahead)) == 1

    reading.refresh()

    settled()
    assert read_ahead(ahead)[-1] == "we are here"
    assert len(files(ahead)) == 2


def test_when_it_can_not_be_worked_out_no_file_is_kept(ahead, monkeypatch, caplog):
    def broken(*_):
        raise OSError("the record can not be read")

    monkeypatch.setattr(engine.top, "instructions", broken)
    reading.refresh()
    assert files(ahead) == {}
    assert "could not be worked out" in caplog.text


# ---------- the whole app ----------


@pytest.mark.parametrize(
    ("method", "path", "fails"),
    [
        ("POST", "/v0/owner/1", False),
        ("DELETE", "/v0/threads/1", False),
        ("PUT", "/v0/profile", True),
    ],
)
def test_the_files_fit_before_a_word_of_the_answer_goes_out(
    monkeypatch, method, path, fails
):
    order = []
    monkeypatch.setattr(reading, "refresh", lambda: order.append("refresh"))

    async def app(scope, receive, send):
        order.append("changed")
        if fails:
            raise OSError("the disk is full")
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"{}"})

    async def send(message):
        order.append(message["type"])

    scope = {"type": "http", "method": method, "path": path}
    with contextlib.suppress(OSError):
        asyncio.run(web.api.KeepsTheTop(app)(scope, None, send))

    answer = [] if fails else ["http.response.start", "http.response.body"]
    assert order == ["changed", "refresh", *answer]


@pytest.fixture
def splash(db, start, keeping, ran, quick, names, monkeypatch):
    """The personal desktop app, with the name "Sam" and one note about them."""
    monkeypatch.setattr(web.connection_settings, "CONNECTIONS_PATH", db.parent / "none")
    monkeypatch.setattr(web.mcp, "start", lambda **_: [])
    with web.serving(db, desktop=True) as client:
        client.put("/v0/profile", json={"name": "Sam"}).raise_for_status()
        keep(db, "I build a boat")
        reading.refresh()
        kept_as(keeping, "Sam", "I build a boat")
        yield client


def kept_as(fake, *words):
    """Until both files are there and the second holds `words`."""

    def there():
        found = files(fake)
        return len(found) == 2 and all(w in found[max(found)] for w in words)

    web.until(there, f"the file with {words}")
    settled()


def renamed(db):
    """They change their name by hand, while a chat is open."""
    with store.connect(db) as conn:
        conn.execute("UPDATE desktop_profile SET name='Robin' WHERE id=1")
    engine.top.went([{"kind": "name", "text": "Sam"}])


@pytest.mark.parametrize("opened", [True, False])
def test_a_chat_gets_its_name_though_a_reading_takes_the_model_from_it(
    splash, db, keeping, names, monkeypatch, opened
):
    """The reading of another chat, which they open meanwhile, or of this one again,
    after a turn that changed what every chat begins with."""
    other, thread_id = chat_with(db, "an older chat"), web.new_thread(splash)
    writing, read = Stalled(), engine.read_ahead
    names.script(writing, web.named("Boiler service"))

    def reads(*args, **kwargs):
        assert writing.stalled.wait(5)
        return read(*args, **kwargs)

    def says(seen):
        if not opened:
            renamed(db)
        return reply("On Tuesday.")

    monkeypatch.setattr(engine, "read_ahead", reads)
    keeping.script(says)
    web.whole_turn(splash, thread_id, "When is the boiler service?")
    if opened:
        splash.get(f"/v0/threads/{other}").raise_for_status()

    web.until(lambda: not web.listed(splash, thread_id)["naming"], "the name")
    assert writing.closed.is_set()
    assert web.listed(splash, thread_id)["title"] == "Boiler service"


@pytest.fixture
def at_the_answer(keeping, monkeypatch):
    """What the files hold at the moment an answer reaches the page: nothing the worker
    writes in between counts, since it reads nothing while `held` is set."""
    held = threading.Event()
    real = engine.read_ahead

    def waits(*args, **kwargs):
        while held.is_set():
            time.sleep(0.01)
        return real(*args, **kwargs)

    monkeypatch.setattr(engine, "read_ahead", waits)

    def ask(client, method, path, body=None):
        held.set()
        try:
            client.request(method, path, json=body).raise_for_status()
            return " ".join(files(keeping).values())
        finally:
            held.clear()

    return ask


def test_a_note_erased_is_in_no_file_when_the_answer_is_there(
    splash, db, keeping, at_the_answer
):
    notes = splash.get("/v0/owner").json()["notes"]
    [note] = [n for n in notes if "boat" in n["text"]]
    asked = {"revision": note["revision"], "action": "forget"}

    left = at_the_answer(splash, "POST", f"/v0/owner/{note['id']}", asked)

    assert left and "boat" not in left
    kept_as(keeping, "Sam")
    assert "boat" not in str(files(keeping)) + keeping.holds()


def test_a_name_changed_is_in_no_file_when_the_answer_is_there(
    splash, keeping, at_the_answer
):
    left = at_the_answer(splash, "PUT", "/v0/profile", {"name": "Robin"})
    assert left and "Sam" not in left
    kept_as(keeping, "Robin", "boat")


def test_the_file_says_whether_gmail_is_connected(
    connector, signing, keeping, quick, monkeypatch, at_the_answer
):
    def sign_in():
        return keychain.read("gmail").tokens and "a mark"

    monkeypatch.setattr(mail_copy, "door", lambda: SimpleNamespace(sign_in=sign_in))
    monkeypatch.setattr(signin, "MAIL", "gmail")
    connected, not_yet = engine.top.GMAIL, engine.top.NO_GMAIL
    reading.refresh()
    kept_as(keeping, connected)

    left = at_the_answer(connector, "POST", "/v0/connections/gmail/signout")
    connector.bodies.append("")

    assert left and connected not in left
    kept_as(keeping, not_yet)
    signing.go_on.set()
    connector.post("/v0/connections/gmail/signin").raise_for_status()
    kept_as(keeping, connected)


def test_a_turn_that_changes_what_is_known_leaves_no_old_file(
    splash, db, keeping, monkeypatch
):
    """The name is changed while the turn runs."""
    thread_id = web.new_thread(splash)

    def renames(seen):
        renamed(db)
        return reply("Robin it is.")

    keeping.script(renames)
    with web.send(splash, thread_id, "call me Robin") as response:
        for message in web.parse(response):
            if message.get("event") == "done":
                assert "Sam" not in str(files(keeping))
    kept_as(keeping, "Robin")
    assert "Robin it is." in keeping.holds()  # the chat they are in is read again
    before = len(keeping.files)
    web.whole_turn(splash, thread_id, "thanks", "c2")
    assert len(keeping.files) == before


def test_a_change_told_while_a_new_chat_is_answered_does_not_bring_back_the_last_one(
    splash, keeping, monkeypatch
):
    """What every chat begins with changes when a person has talked for the first time,
    so the first message of their second chat finds a file missing, and the app says so
    while that message is answered."""
    first = web.new_thread(splash)
    keeping.script(reply("One."))
    web.whole_turn(splash, first, "in the first chat", "c1")
    settled()
    second, told, real = web.new_thread(splash), threading.Event(), reading.refresh
    monkeypatch.setattr(reading, "refresh", lambda: (real(), told.set()))
    monkeypatch.setattr(engine.top, "KNOWN_HEADING", "What you know of them now")
    keeping.script(lambda seen: told.wait(5) and reply("Two."))

    web.whole_turn(splash, second, "in the second chat", "c2")

    settled()
    assert "in the second chat" in keeping.holds()
    assert "in the first chat" not in keeping.holds()


def test_a_private_chat_is_in_no_file_and_leaves_the_place_when_it_ends(
    splash, keeping
):
    before, asked = files(keeping), len(keeping.files)
    begun = splash.post("/v0/private").json()
    header = {private_chat.HEADER: begun["token"]}
    for n, words in enumerate(("a private marker", "and more")):
        sent = splash.post(
            f"/v0/threads/{begun['thread_id']}/messages",
            json={"text": words, "client_id": str(n)},
            headers=header,
        )
        assert sent.status_code == 200
    assert files(keeping) == before
    assert keeping.files[asked:] == []
    assert "a private marker" in keeping.holds()

    splash.delete("/v0/private", headers=header).raise_for_status()

    web.until(lambda: keeping.holds() == before[max(before)], "a new chat's beginning")
    assert files(keeping) == before


def test_an_opened_private_chat_is_read_in_its_own_context(splash, keeping):
    begun = splash.post("/v0/private").json()
    header = {private_chat.HEADER: begun["token"]}
    path = f"/v0/threads/{begun['thread_id']}"
    before = files(keeping)

    splash.get(path, headers=header).raise_for_status()

    web.until(lambda: "This is a private chat" in keeping.holds(), "the private chat")
    settled()
    assert "Sam" not in keeping.holds() and "boat" not in keeping.holds()
    assert files(keeping) == before
    assert volatile.current.get() is None


def test_a_lively_long_chat_is_answered_without_a_summary_in_between(
    splash, db, keeping, monkeypatch
):
    thread_id = web.new_thread(splash)
    turns.seed(db, [("and?", "So it went. " * 270)] * 10, thread=thread_id)
    keeping.script(*[answers] * 20)
    begun = len(keeping.chats)
    for text in ("and now?", "and then?"):
        web.whole_turn(splash, thread_id, text)
        web.idle(splash, thread_id)
    assert "summary" not in purposes(keeping)[begun:]

    monkeypatch.setattr(reading, "QUIET_SECONDS", 0.05)
    web.whole_turn(splash, thread_id, "that is all")

    web.until(lambda: "summary" in purposes(keeping)[begun:], "the room")


def test_an_uploaded_picture_is_read_unless_something_runs_in_the_chat(splash, keeping):
    thread_id = web.new_thread(splash)
    running = Stalled(after=reply("Hello."))
    keeping.script(running)
    talking = threading.Thread(target=web.whole_turn, args=(splash, thread_id, "hi"))
    talking.start()
    assert running.stalled.wait(5)
    before = len(read_ahead(keeping))
    web.uploaded(splash, thread_id, web.PNG)
    time.sleep(0.1)
    assert not running.closed.is_set() and len(read_ahead(keeping)) == before
    running.finish()
    talking.join(5)
    web.idle(splash, thread_id)

    web.uploaded(splash, thread_id, web.JPEG, "image/jpeg")

    # both are of the message to come
    both = [drawn.as_sent(web.PNG), drawn.as_sent(web.JPEG)]
    web.until(lambda: keeping.holds().endswith(both[1]), "the pictures")
    assert keeping.chats[-1].json["messages"][-1]["images"] == both


def test_a_deleted_chat_leaves_the_place(splash, keeping):
    thread_id = web.new_thread(splash)
    keeping.script(reply("Noted."))
    web.whole_turn(splash, thread_id, "a secret")
    web.idle(splash, thread_id)
    assert "a secret" in keeping.holds()

    assert web.delete(splash, thread_id, "discard").status_code == 204

    web.until(lambda: "a secret" not in keeping.holds(), "the words to go")


@pytest.mark.parametrize("private", [False, True])
def test_the_side_place_forgets_with_the_chat(splash, db, keeping, private):
    """There its name is written, or a summary of it."""
    began = splash.post("/v0/private").json() if private else {}
    thread_id = began.get("thread_id") or web.new_thread(splash)
    gateway.chat([{"role": "user", "content": "a secret"}], purpose="summary")
    assert "a secret" in keeping.holds(1)

    if private:
        header = {private_chat.HEADER: began["token"]}
        splash.delete("/v0/private", headers=header).raise_for_status()
    else:
        assert web.delete(splash, thread_id, "discard").status_code == 204

    web.until(lambda: keeping.holds(1) == "", "the words to go")


def test_a_side_place_that_can_not_be_emptied_fails_nothing(ahead, caplog):
    ahead.folder = None  # it refuses everything about a place
    reading.gone("a chat")
    web.until(lambda: "not forgotten" in caplog.text, "the line in the log")


def test_no_server_is_started_to_forget(ahead, monkeypatch):
    monkeypatch.setattr(gateway, "_run", lambda: None)
    asked = len(ahead.requests)
    gateway.clear_side()
    assert len(ahead.requests) == asked


def test_the_app_reads_nothing_after_it_stopped(db, start, keeping, ran, monkeypatch):
    silent = Stalled()
    keeping.script_reading(silent)
    app = web.api.create_app(db_path=db, web_dist=db.parent / "no-dist")
    with TestClient(app, base_url=web.HERE):
        assert silent.stalled.wait(5)
    assert silent.closed.is_set()
    asked = len(keeping.requests)
    reading.ready()
    time.sleep(0.05)
    assert len(keeping.requests) == asked
