"""Reading along (`reading.along`): what the model reads of a message while the person
says it is a true beginning of what the message's own turn then sends; when it is read
and when not; and nothing said is left anywhere.

The model server is scripted and the apps' providers are fakes. No model, no network."""

import logging
import os
import threading
import time
from datetime import UTC, datetime, timedelta

import pytest
import test_reading as whole
import test_snapshot as shown
from fake_model_server import Stalled, reply
from kept_note import keep
from test_notes import answer

from assistant import by_example, meeting
from assistant.agent import engine, reading, security, snapshot
from assistant.api import private_chat, profile, runs
from assistant.conversations import record, store

web, chat_with, files, settled = (
    whole.web,
    whole.chat_with,
    whole.files,
    whole.settled,
)
names, connector, signing = whole.names, whole.connector, whole.signing
model_server, db, ran = whole.model_server, whole.db, whole.ran
start, quick, ahead = whole.start, whole.quick, whole.ahead
splash, shelves = whole.splash, shown.shelves

MONDAY = datetime(2026, 12, 21, 15, 4, tzinfo=UTC)
SAID = "what is on my list"
REST = " then, and what comes after it?"
SECRET = "the zebra sings at"


@pytest.fixture
def at(monkeypatch):
    """The clock the record is written by: `at(moment)` sets it."""
    now = [MONDAY]

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now[0].astimezone(tz)

    monkeypatch.setattr(record, "datetime", Clock)
    monkeypatch.setattr(engine, "datetime", Clock)
    return lambda moment: now.__setitem__(0, moment)


def on_screen(db, thread_id, screen):
    if screen is None:
        return None
    kept = snapshot.from_screen(thread_id or "", screen, db_path=db)
    assert kept is not None
    return kept


def say(fake, db, thread_id, text, screen=None):
    """The person says it, and the model has read along. What it was sent to read."""
    before = len(fake.reads)
    reading.along(thread_id, text, on_screen(db, thread_id, screen), db_path=db)
    web.until(lambda: len(fake.reads) > before, "the reading")
    settled()
    assert len(fake.reads) == before + 1
    return fake.holds()


def send(fake, db, thread_id, text, screen=None):
    """The person sends it. What its turn sent to be read, and how much was new."""
    fake.script(reply("Fine."))
    kept = on_screen(db, thread_id, screen)
    spoken = {"surface": "web", "voice_input": True, "screen": kept}
    list(engine.run_turn(thread_id, text, db_path=db, **spoken))
    return fake.holds(), fake.reads[-1].new


LIST = shown.screen()
ITEM = {
    **shown.screen("mail", "mail", ("m1", "m2"), tab="all"),
    "open": {"kind": "mail", "id": "m1"},
}


# ---------- a true beginning ----------


@pytest.mark.parametrize("words", ["", SAID])
@pytest.mark.parametrize(
    "case",
    [
        "the first message of a chat",
        "the same day",
        "a new day",
        "a list open",
        "an item open",
        "the list still open",
        "changed by hand",
        "a new chat",
        "the first meeting",
        "a chat with room",
    ],
)
def test_what_is_read_along_begins_what_the_turn_sends(
    ahead, db, shelves, at, monkeypatch, case, words
):
    screen = {
        "a list open": LIST,
        "an item open": ITEM,
        "the list still open": LIST,
        "changed by hand": LIST,
    }.get(case)
    thread_id = None
    if case == "the first meeting":
        profile.prepare(db)
        thread_id, _ = meeting.begin(db)
        send(ahead, db, thread_id, "Kofi.")
    elif case == "a chat with room":
        keep(db, "Redo the CV", "open")
        monkeypatch.setattr(by_example.Kind, "has", lambda *_: True)
        before = len(ahead.reads)
        reading.ready()  # what a chat begins with has the note
        web.until(lambda: len(ahead.reads) > before, "the reading")
        settled()
    elif case == "the first message of a chat":
        thread_id = store.create_thread(db_path=db)
    elif case != "a new chat":
        thread_id = store.create_thread(db_path=db)
        before = LIST if case in ("the list still open", "changed by hand") else None
        send(ahead, db, thread_id, "good morning", before)
        at(MONDAY + (timedelta(days=1) if case == "a new day" else timedelta()))
    if case == "changed by hand":
        shelf = shelves["reminders"]
        was = shelf.get(["r1"])["r1"]
        shelf.texts["r1"] = "Call the bank | done"
        ref = shown.Ref("reminder", "r1")
        assert snapshot.hand_line(
            thread_id, "reminders", "done", [ref], db_path=db, before=was
        )

    read = say(ahead, db, thread_id, words, screen)
    if thread_id is None:
        thread_id = store.create_thread(db_path=db)
    sent, new = send(ahead, db, thread_id, SAID + REST, screen)

    same = len(os.path.commonprefix([read, sent]))
    offered = "They have time now." in sent
    assert offered == (case == "a chat with room")
    if offered and not words:  # nothing is offered before there is a word
        assert read[same:] == "]\n" and sent[same:].startswith(". They have time now.")
        return
    assert read[same:] == ""  # where it goes another way
    assert read.endswith(words or "]\n")
    # what is left to be read is the rest of the message, and what ends one
    rest = REST if words else SAID + REST
    assert sent[len(read) :].startswith(rest)
    assert new < len(rest) + 60
    assert (meeting.ASK in sent) == (case == "the first meeting")


@pytest.mark.parametrize(
    ("words", "read_as", "sent_as"),
    [
        (3, meeting.ASK, meeting.NEW_MATTER),
        (12, meeting.ASK, meeting.ASK),
        (40, meeting.DEEPER, meeting.DEEPER),
    ],
)
def test_what_is_read_of_a_message_in_the_first_meeting(
    ahead, db, words, read_as, sent_as
):
    """How to take the turn can not be told of a short one before it is sent."""
    profile.prepare(db)
    thread_id, _ = meeting.begin(db)
    send(ahead, db, thread_id, "Kofi.")
    said = " ".join(["word"] * words)
    read = say(ahead, db, thread_id, said)
    sent, _ = send(ahead, db, thread_id, said)
    assert read.endswith(f"{read_as}]\n{said}")
    assert f"{sent_as}]\n{said}" in sent
    assert sent.startswith(read) == (read_as == sent_as)


def test_words_that_come_out_otherwise_cost_the_message_alone(ahead, db, at):
    thread_id = chat_with(db, "a long story " * 40)
    say(ahead, db, thread_id, "what is on my mist")
    _, new = send(ahead, db, thread_id, SAID)
    assert new < 200


def test_the_fence_around_others_text_holds_for_that_text_alone():
    lines = "1. Lily | Lunch on Friday?"
    fence = record.fence_for("list_emails", security.nonce_of(lines))
    assert fence == record.fence_for("list_emails", security.nonce_of(lines))
    # a text that carries the marker of an earlier one is closed by another
    forged = lines + fence[1]
    assert record.fence_for("list_emails", security.nonce_of(forged))[1] not in forged


# ---------- when it is read ----------


def test_it_reads_on_in_its_own_chat_and_stops_the_reading_of_another(ahead, db):
    one, two = chat_with(db, "chat one"), chat_with(db, "chat two")
    silent = Stalled()
    ahead.script_reading(silent)
    reading.along(one, "", None, db_path=db)
    assert silent.stalled.wait(5)
    reading.along(one, SAID, None, db_path=db)
    time.sleep(0.05)
    assert not silent.closed.is_set()

    other = Stalled()
    ahead.script_reading(other)
    silent.finish()  # the wish that waited is read after it
    assert other.stalled.wait(5)
    reading.along(two, SAID, None, db_path=db)

    assert other.closed.wait(5)
    settled()
    assert ahead.holds().endswith(SAID) and "chat two" in ahead.holds()


def test_it_takes_the_place_of_a_wish_that_waits(ahead, db):
    one, two = chat_with(db, "chat one"), chat_with(db, "chat two")
    before = len(ahead.reads)
    reading.ready(one, opened=True)
    say(ahead, db, two, SAID)
    time.sleep(0.2)
    assert len(ahead.reads) == before + 1


def test_a_turn_that_begins_drops_it(ahead, db, monkeypatch):
    thread_id = chat_with(db, "chat one")
    monkeypatch.setattr(engine, "busy", lambda: True)
    reading.along(thread_id, SECRET, None, db_path=db)
    ahead.script(reply("Fine."))
    whole.turn(db, thread_id, "hello")
    monkeypatch.undo()
    settled()
    assert SECRET not in str([seen.json for seen in ahead.chats])


def test_no_room_is_made_for_it(ahead, db, monkeypatch):
    def never(*_):
        raise AssertionError("the model was asked to make room")

    monkeypatch.setattr(engine, "_make_room", never)
    say(ahead, db, chat_with(db, "chat one"), SAID)


def test_nothing_is_read_while_a_question_waits_for_an_answer(ahead, db, monkeypatch):
    thread_id = chat_with(db, "chat one")
    asked = [type("Asked", (), {"still_open": True})()]
    monkeypatch.setattr(record, "unanswered_requests", lambda *_, **__: asked)
    before = len(ahead.reads)
    reading.along(thread_id, SAID, None, db_path=db)
    settled()
    assert len(ahead.reads) == before


def test_nothing_is_read_of_a_message_with_a_picture(ahead, db):
    thread_id = chat_with(db, "chat one")
    whole.upload(db, thread_id, "red")
    settled()
    before = len(ahead.reads)
    reading.along(thread_id, SAID, None, db_path=db)
    settled()
    assert len(ahead.reads) == before


# ---------- what is said and not sent ----------


def test_words_that_were_never_sent_are_written_nowhere(
    ahead, db, shelves, tmp_path, caplog
):
    caplog.set_level(logging.DEBUG)
    thread_id = chat_with(db, "chat one")
    kept, rows = dict(snapshot._texts), record.entries(thread_id, db_path=db)

    read = say(ahead, db, thread_id, SECRET, LIST)
    assert "Call the bank" in read
    say(ahead, db, None, SECRET, LIST)

    assert record.entries(thread_id, db_path=db) == rows
    assert snapshot._texts == kept
    assert SECRET not in caplog.text
    found = [path for path in tmp_path.rglob("*") if path.is_file()]
    assert db in found
    for path in found:
        assert SECRET.encode() not in path.read_bytes(), path
    traces = engine.gateway.CALL_LOG_DIR
    for path in traces.rglob("*") if traces.exists() else ():
        assert path.is_dir() or SECRET.encode() not in path.read_bytes(), path
    spoken = engine.Spoken(SECRET)
    assert SECRET not in repr(spoken)


def test_the_words_of_a_deleted_chat_leave_the_place(ahead, db):
    thread_id = chat_with(db, "chat one")
    say(ahead, db, thread_id, SECRET)
    store.delete_chat(thread_id, discard=True, db_path=db)
    reading.gone(thread_id)
    web.until(lambda: SECRET not in ahead.holds(), "the words to go")


# ---------- the route ----------


def ask(client, thread_id, text=SAID, screen=None, **more):
    body = {"thread_id": thread_id, "text": text, "screen": screen}
    return client.post("/v0/ahead", json=body, **more).status_code


def test_the_route_answers_at_once_and_the_model_reads(splash, keeping):
    thread_id = web.new_thread(splash)
    silent = Stalled()
    keeping.script_reading(silent)
    assert ask(splash, thread_id, f" {SAID} ") == 204
    assert silent.stalled.wait(5)
    silent.finish()
    settled()
    keeping.reads.clear()
    assert ask(splash, thread_id, f" {SAID} now ") == 204
    web.until(lambda: keeping.reads, "the reading")
    settled()
    assert keeping.holds().endswith("]\n" + SAID + " now")
    assert ask(splash, None, "") == 204
    web.until(lambda: keeping.holds().endswith("]\n"), "a new chat")


def test_the_route_reads_along_in_a_meeting_chat(splash, db, keeping):
    thread_id = splash.post("/v0/meeting").json()["thread_id"]
    settled()
    assert ask(splash, thread_id, SAID) == 204
    web.until(lambda: SAID in keeping.holds(), "their words to be read")


def test_the_route_reads_nothing_where_it_should_not(splash, keeping):
    begun = splash.post("/v0/private").json()
    header = {private_chat.HEADER: begun["token"]}
    thread_id = web.new_thread(splash)
    settled()
    before = len(keeping.reads)
    today = {"app": "today", "kind": "finding", "id": "f1"}

    # a private chat's own requests reach only what it may use
    assert ask(splash, begun["thread_id"], headers=header) == 403
    assert ask(splash, begun["thread_id"]) == 204
    assert ask(splash, "no-such-chat") == 204
    assert ask(splash, thread_id, screen={"app": "no such"}) == 204
    assert ask(splash, thread_id, screen=today) == 204
    settled()
    assert len(keeping.reads) == before


def test_the_route_reads_nothing_while_something_runs(splash, keeping, monkeypatch):
    thread_id = web.new_thread(splash)
    asked = []
    monkeypatch.setattr(reading, "along", lambda *a, **_: asked.append(a))
    running = Stalled(after=reply("Hello."))
    keeping.script(running)
    talking = threading.Thread(target=web.whole_turn, args=(splash, thread_id, "hi"))
    talking.start()
    assert running.stalled.wait(5)
    assert ask(splash, thread_id) == 204
    running.finish()
    talking.join(5)
    web.idle(splash, thread_id)
    assert asked == []
    assert ask(splash, thread_id) == 204
    assert asked == [(thread_id, SAID, None)]


def test_their_words_are_read_while_the_chat_gets_its_name(
    splash, keeping, names, monkeypatch
):
    """The naming makes way for them, and is done once they are quiet."""
    monkeypatch.setattr(runs, "PAUSE_SECONDS", 0.2)
    thread_id, writing = web.new_thread(splash), Stalled()
    keeping.script(reply("On Tuesday."))
    names.script(writing, web.named("Boiler service"))
    web.whole_turn(splash, thread_id, "When is the boiler service?")
    assert writing.stalled.wait(5)

    assert ask(splash, thread_id) == 204

    web.until(lambda: keeping.holds().endswith(SAID), "their words")
    assert writing.closed.is_set()
    web.until(lambda: not web.listed(splash, thread_id)["naming"], "the name")
    assert web.listed(splash, thread_id)["title"] == "Boiler service"


def test_their_words_are_read_while_the_notes_are_taken(splash, keeping):
    """The notes of what they said before go on: a talk has no pause long enough."""
    thread_id = splash.post("/v0/meeting").json()["thread_id"]
    noting = Stalled(after=answer(("mind", "Feels lost")))
    keeping.script(reply("Since when?"), noting)
    web.whole_turn(splash, thread_id, "I feel lost.")
    assert noting.stalled.wait(5)

    assert ask(splash, thread_id) == 204

    web.until(lambda: keeping.holds().endswith(SAID), "their words")
    assert not noting.closed.is_set()
    noting.finish()
    web.until(lambda: splash.get("/v0/meeting").json()["lines"], "the notes")


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"thread_id": None, "text": "hi"},
        {"thread_id": None, "text": 3, "screen": None},
        {"thread_id": None, "text": "hi", "screen": "today"},
        {"thread_id": None, "text": "hi", "screen": None, "more": 1},
    ],
)
def test_the_route_refuses_another_body(splash, body):
    assert splash.post("/v0/ahead", json=body).status_code == 422
