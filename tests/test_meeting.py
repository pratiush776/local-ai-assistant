"""The first meeting (`assistant.meeting`) through the app's own routes: its chat, what
the model reads in it, the line in front of each message, the paper that fills up beside
it, and how it ends.

The model is scripted, the notes requests (`notes.PURPOSE`) apart from the turns, as the
names of chats are; the tools are stubbed."""

import itertools
import sqlite3
import threading
from contextlib import closing
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import numpy as np
import pytest
import test_api_app as web
import test_delete_leaves_nothing as deleted
import test_take_back
from fake_model_server import FakeModelServer, Stalled, final, piece, reply, tool_call
from test_api_app import read_thread, serving, until, whole_turn, workers
from test_notes import answer

from assistant import meeting, notebook
from assistant.agent import goodbye, notes, reading, snapshot, top
from assistant.api import profile, runs
from assistant.context import builder
from assistant.conversations import harvest, record, retirement, titles
from assistant.conversations import store as conversations
from assistant.knowledge import rag
from assistant.models import gateway
from assistant.tools import menu
from assistant.tools.tool import ToolResult

start, ran, engines = web.start, web.ran, web.engines
db, data = deleted.db, deleted.data

HELLO = "Hi, I'm Splash. I just moved in on this Mac, so I'm new here. What should I call you?"
HELLO_LATER = "Hi, I'm Splash. We haven't really met yet. What should I call you?"
HELLO_MAYA = "Hi Maya. We haven't really met yet, you and I. How is your day going?"
LEAVES = "I'm off now, see you."


@pytest.fixture(autouse=True)
def asked_about(monkeypatch):
    """The model says that `LEAVES` is a goodbye, and no other message. Those it was
    asked about."""
    asked_about = []

    def said(text):
        asked_about.append(text)
        return text == LEAVES

    monkeypatch.setattr(goodbye, "said", said)
    monkeypatch.setattr(
        rag, "embed", lambda texts, *_, **__: np.ones((len(texts), 768))
    )
    return asked_about


@pytest.fixture
def noter(model_server):
    """The model's answers to the notes requests. Unscripted, it answers "ok", which is
    not the form: nothing new."""
    noter = FakeModelServer()

    def route(request):
        purpose = request.headers.get("x-assistant-purpose")
        return (noter if purpose == notes.PURPOSE else model_server).handle(request)

    gateway.use_transport(httpx.MockTransport(route))
    return noter


@pytest.fixture
def client(db, data, noter, ran):
    with serving(db, desktop=True) as client:
        yield client


@pytest.fixture
def talk(client, model_server, noter):
    """A meeting begun, and what somebody says in it: `say(text, *lines, …)` sends a
    message, answers it, and waits until its notes are through."""
    thread_id = client.post("/v0/meeting").json()["thread_id"]
    count = itertools.count(1)

    def say(text, *lines, says="And then?", **found):
        noter.script(answer(*lines, **found))
        if says is not None:
            model_server.script(reply(says))
        whole_turn(client, thread_id, text, f"m{next(count)}")
        noted(client)

    return SimpleNamespace(id=thread_id, say=say)


def stands(client):
    return client.get("/v0/meeting").json()


def noted(client):
    thread_id = stands(client)["thread_id"]
    until(lambda: not read_thread(client, thread_id)["noting"], "the notes")


def paper(client):
    return [(line["heading"], line["text"]) for line in stands(client)["lines"]]


def rows(db, table, what="*"):
    with closing(sqlite3.connect(db)) as con:
        return con.execute(f"SELECT {what} FROM {table}").fetchall()


def about(client):
    return [(n["kind"], n["text"]) for n in client.get("/v0/owner").json()["notes"]]


def gone(client, thread_id):
    assert web.delete(client, thread_id, "discard").status_code < 300
    until(lambda: web.listed(client, thread_id) is None, "the delete")
    until(lambda: not workers(), "the workers")


def asked(noter, n=-1):
    return noter.replies[n].json["messages"][1]["content"]


def read_by_the_model(model_server):
    """The messages of the last step of a turn."""
    steps = [seen for seen in model_server.chats if seen.purpose == "agent_step"]
    return steps[-1].json["messages"]


# ---------- its chat ----------


def test_it_begins_once_as_a_chat_with_a_name_and_a_line_of_its_own(
    client, monkeypatch
):
    asked_for = []
    monkeypatch.setattr(reading, "ready", lambda *a, **_: asked_for.append(a))
    was = stands(client)
    assert (was["state"], was["thread_id"], was["hello"]) == ("new", None, None)

    first = client.post("/v0/meeting").json()
    again = client.post("/v0/meeting").json()

    assert first == again and first["state"] == "talking"
    assert first["hello"] == HELLO and first["lines"] == []
    assert set(first) == {"state", "thread_id", "hello", "lines"}
    assert asked_for == [(first["thread_id"],)]  # read ahead when it is made
    chat = read_thread(client, first["thread_id"])
    assert (chat["title"], chat["hello"]) == ("Getting to know you", HELLO)
    assert chat["turns"] == []  # the line is no message of the record
    assert chat["memory"] == "none" and "meeting" not in chat
    told = client.get("/v0/profile").json()["meeting"]
    assert told == {"state": "talking", "thread_id": first["thread_id"]}
    assert "hello" not in read_thread(client, web.new_thread(client))


def test_the_model_is_not_asked_for_its_name(client, talk, model_server):
    talk.say("Kofi.", name="Kofi")
    assert titles.PURPOSE not in [seen.purpose for seen in model_server.chats]
    assert read_thread(client, talk.id)["title"] == meeting.TITLE


def test_only_a_personal_app_has_it(db, data, noter, ran):
    with serving(db) as client:
        assert client.get("/v0/meeting").status_code == 404
        assert client.post("/v0/meeting").status_code in (404, 405)
        whole_turn(client, web.new_thread(client), "Kofi.")
    assert noter.chats == [] and rows(db, "first_meeting") == []


def test_only_the_end_of_its_second_text_is_its_own(client, talk, model_server):
    talk.say("Kofi.", name="Kofi")
    here = read_by_the_model(model_server)
    other = web.new_thread(client)
    model_server.script(reply("Hello."))
    whole_turn(client, other, "Good morning.")
    there = read_by_the_model(model_server)

    assert here[0] == there[0]  # the text every chat begins with
    section = meeting.Opening(first=True, name="").section
    assert here[1]["role"] == there[1]["role"] == "system"
    assert here[1]["content"].endswith(section)
    assert section not in str(there) and top.FIRST_TALK not in here[1]["content"]


@pytest.mark.parametrize(
    ("first", "name", "hello", "begins", "moved_in"),
    [
        (
            True,
            "",
            HELLO,
            "This is your first talk with them\nThey have just opened the app for the "
            + "first time, and you have asked what to call them. Talk like two people",
            True,
        ),
        (
            False,
            "",
            HELLO_LATER,
            "This is the talk in which you get to know them\nThey want you two to get to "
            + "know each other, and you have asked what to call them. Talk like",
            False,
        ),
        (
            False,
            "Maya",
            HELLO_MAYA,
            "This is the talk in which you get to know them\nThey want you two to get to "
            + "know each other, and you have asked how their day is going. Talk like",
            False,
        ),
    ],
)
def test_the_first_line_and_the_section_have_three_forms(
    first, name, hello, begins, moved_in
):
    opening = meeting.Opening(first, name)
    assert opening.hello == hello and opening.section.startswith(begins)
    here = ", and you moved in today" if moved_in else ""
    assert f"all you know of the world{here}. You never sleep." in opening.section
    assert opening.section.endswith("Do that, and never speak of it.")


def test_a_second_one_leaves_the_first_ones_line_and_text_as_they_were(
    client, db, talk, model_server
):
    talk.say("Maya.", name="Maya")
    talk.say(LEAVES, says="It was good to meet you.")
    assert stands(client)["state"] == "done"
    second = client.post("/v0/meeting").json()

    assert second["state"] == "talking" and second["thread_id"] != talk.id
    shown = read_thread(client, second["thread_id"])["hello"]
    assert second["hello"] == HELLO_MAYA == shown
    assert paper(client) == [("name", "Maya")]  # they know it, wherever it was told
    assert read_thread(client, talk.id)["hello"] == HELLO
    opening = meeting.opening(second["thread_id"], db_path=db)
    assert opening == meeting.Opening(first=False, name="Maya")
    model_server.script(reply("Fine."))
    whole_turn(client, talk.id, "One thing more.", "later")
    after = read_by_the_model(model_server)[1]
    assert after["content"].endswith(meeting.Opening(first=True, name="").section)


# ---------- the notes of what is said ----------


def test_each_message_is_noted_after_its_answer(client, db, talk, noter):
    talk.say("Kofi. I drive a night bus.", ("day", "Drives a night bus"), name="Kofi")
    assert paper(client) == [("name", "Kofi"), ("day", "Drives a night bus")]
    assert "noted already:\nSplash:\n> " + HELLO in asked(noter)

    talk.say("Days since May.", ("day", "Drives by day"), wrong=[2])
    assert paper(client) == [("name", "Kofi"), ("day", "Drives by day")]
    read = asked(noter)
    assert "1. name: Kofi\n2. day: Drives a night bus" in read
    assert "Person:\n> Kofi. I drive a night bus.\nSplash:\n> And then?" in read
    assert read.endswith("now:\n> Days since May.") and len(noter.replies) == 2

    talk.say("Call me Koko.", ("day", "Drives by day"), name="Koko")
    assert paper(client) == [("name", "Koko"), ("day", "Drives by day")]


def test_a_line_on_the_paper_is_a_note_at_once(client, talk, model_server):
    talk.say("Kofi. I drive a bus.", ("day", "Drives a bus"), name="Kofi")
    talk.say("I should redo my CV.", ("open", "Redo the CV"))
    lines = stands(client)["lines"]
    in_about_me = client.get("/v0/owner").json()["notes"]
    assert [(line["heading"], line["text"]) for line in lines] == [
        ("name", "Kofi"),
        ("day", "Drives a bus"),
        ("open", "Redo the CV"),  # the oldest first
    ]
    assert {(line["id"], line["revision"]) for line in lines} == {
        (note["id"], note["revision"]) for note in in_about_me
    }
    assert client.get("/v0/profile").json()["name"] == "Kofi"
    assert read_thread(client, talk.id)["turns"][1]["noted"]["open"] == ["Redo the CV"]

    other = web.new_thread(client)
    model_server.script(reply("Hi."))
    whole_turn(client, other, "Hello.", "elsewhere")
    assert "Drives a bus" in read_by_the_model(model_server)[1]["content"]


def test_the_paper_holds_what_came_from_this_chat_alone(
    client, talk, model_server, noter
):
    talk.say("I drive a bus.", ("day", "Drives a bus"))
    other = web.new_thread(client)
    noter.script(answer(("also", "Plays chess")))
    model_server.script(reply("Nice."))
    whole_turn(client, other, "I play chess.", "elsewhere")
    until(lambda: not read_thread(client, other)["noting"], "the notes")
    assert ("also", "Plays chess") in about(client)
    assert paper(client) == [("day", "Drives a bus")]


def take_out(client, line):
    body = {"revision": line["revision"], "action": "forget"}
    return client.post(f"/v0/owner/{line['id']}", json=body).status_code


def test_a_line_and_the_name_are_taken_out_as_in_about_me(client, talk):
    talk.say("Kofi. I drive a bus.", ("day", "Drives a bus"), name="Kofi")
    name, line = stands(client)["lines"]
    assert take_out(client, line) == 200
    assert paper(client) == [("name", "Kofi")]
    assert take_out(client, line) == 409
    assert take_out(client, name) == 200
    assert paper(client) == about(client) == []
    assert client.get("/v0/profile").json()["name"] == ""


def test_what_they_want_forgotten_leaves_the_paper(client, talk):
    talk.say("I drive a bus.", ("day", "Drives a bus"))
    talk.say("Forget that.", wrong=[1])
    assert paper(client) == about(client) == []


def test_the_page_hears_that_the_notes_are_on_their_way(
    client, talk, model_server, noter
):
    late = Stalled(after=answer(("mind", "Feels lost")))
    noter.script(late)
    model_server.script(reply("Tell me."))
    assert whole_turn(client, talk.id, "I feel lost.")[-1]["event"] == "done"
    assert read_thread(client, talk.id)["noting"] is True
    late.finish()
    noted(client)
    assert paper(client) == [("mind", "Feels lost")]


def test_an_answer_that_is_not_the_form_counts_as_read(
    client, talk, model_server, noter
):
    noter.script(reply("zebra"))
    model_server.script(reply("Yes?"), reply("Yes."))
    for text in ("One.", "Two."):
        whole_turn(client, talk.id, text, text)
        noted(client)
    assert [asked(noter, n)[-4:] for n in range(2)] == ["One.", "Two."]


def test_a_stopped_answers_message_is_noted_too(client, talk, model_server, noter):
    held = Stalled(before=piece("Well"))
    model_server.script(held)
    noter.script(answer(("mind", "Feels lost")))
    with web.send(client, talk.id, "I feel lost.") as response:
        assert held.stalled.wait(5)
        assert client.post(f"/v0/threads/{talk.id}/stop").status_code < 300
        list(web.parse(response))
    noted(client)
    assert paper(client) == [("mind", "Feels lost")]


def test_the_notes_make_way_and_are_made_again(client, talk, model_server, noter):
    noter.script(gateway.Preempted("notes"), answer(("mind", "Feels lost")))
    model_server.script(reply("Tell me."))
    whole_turn(client, talk.id, "I feel lost.")
    noted(client)
    assert paper(client) == [("mind", "Feels lost")]
    assert [seen.lane for seen in noter.replies] == ["alongside"] * 2
    assert asked(noter, 0) == asked(noter, 1)


def test_when_the_chat_goes_on_they_are_left_to_the_next_answer(
    client, talk, model_server, noter, monkeypatch
):
    waits = threading.Event()

    def busy(until, stop, *, lane):
        assert lane == "alongside"
        waits.set()
        assert stop.wait(5)  # the next message comes first
        return False

    monkeypatch.setattr(gateway, "wait_unwanted", busy)
    noter.script(gateway.Preempted("notes"), answer(("mind", "Feels lost")), answer())
    model_server.script(reply("Tell me."), reply("I see."))
    whole_turn(client, talk.id, "I feel lost.", "a")
    assert waits.wait(5)
    whole_turn(client, talk.id, "Since May.", "b")
    noted(client)
    assert paper(client) == [("mind", "Feels lost")]
    said = [asked(noter, n).rpartition("> ")[2] for n in range(3)]
    assert said == ["I feel lost.", "I feel lost.", "Since May."]


def test_what_was_not_come_to_is_read_from_the_database(client, db, talk, noter):
    talk.say("Kofi.", name="Kofi")
    for n in range(6):  # said, and the app was gone before any of it was noted
        turn_id = record.new_turn_id()
        record.append_user(talk.id, turn_id, f"Word {n}.", surface="web", db_path=db)
    before = len(noter.replies)
    talk.say("Word 6.")
    said = [asked(noter, n)[-7:] for n in range(before, len(noter.replies))]
    assert said == ["Word 3.", "Word 4.", "Word 5.", "Word 6."]  # the last four


def test_a_message_taken_back_takes_its_lines_away(
    client, db, talk, model_server, noter
):
    talk.say("Kofi.", name="Kofi")
    model_server.script(reply("Oh."))
    noter.script(answer(("mind", "Feels lost")))
    test_take_back.whole(client, talk.id, "I feel lost.", "t1")
    noted(client)
    assert ("mind", "Feels lost") in paper(client)
    assert test_take_back.taken(client, talk.id, "t1")
    assert paper(client) == [("name", "Kofi")]
    assert b"Feels lost" not in db.read_bytes()


def test_what_a_call_finds_in_a_message_taken_back_is_dropped(
    client, talk, model_server, noter, monkeypatch
):
    monkeypatch.setattr(web.runs, "FOLLOW_SECONDS", 0)
    talk.say("Kofi.", name="Kofi")
    late = Stalled(after=answer(("mind", "Feels lost"), wrong=[1]))
    noter.script(late)
    model_server.script(reply("Oh."))
    test_take_back.whole(client, talk.id, "I feel lost.", "t1")
    assert late.stalled.wait(5)
    threading.Timer(0.2, late.finish).start()
    assert test_take_back.taken(client, talk.id, "t1")
    noted(client)
    assert paper(client) == [("name", "Kofi")]


# ---------- nothing written by others ----------


def reads_an_email(model_server, ran, db, thread_id):
    ran.results["calculate"] = ToolResult("Lily: Kofi hates boats", outside_text=True)
    look = final(tool_calls=[tool_call("calculate", {"expression": "2+2"})])
    model_server.script(look, reply("You hate boats."))


def sees_an_email(model_server, ran, db, thread_id):
    turn_id = record.new_turn_id()
    record.append_user(thread_id, turn_id, "What is this?", surface="web", db_path=db)
    record.append_note(thread_id, turn_id, snapshot.READ, {}, db_path=db)
    model_server.script(reply("You hate boats."))


@pytest.mark.parametrize("read", [reads_an_email, sees_an_email])
def test_splashs_words_stay_out_once_it_has_read_others_text(
    client, db, talk, model_server, ran, noter, read
):
    talk.say("Kofi.", name="Kofi", says="Hello Kofi.")
    talk.say("I like the sea.", says="Me too.")
    assert "\nSplash:\n> Hello Kofi." in asked(noter)
    read(model_server, ran, db, talk.id)
    talk.say("What did Lily write?", says=None)
    for text in ("Is that so?", "And now?"):  # from then on
        talk.say(text, says="You do hate boats.")
        assert "\nSplash:\n(left out)\n" in asked(noter)
        assert "boats" not in asked(noter)


def test_a_file_or_a_picture_of_theirs_counts_as_others_text():
    said = {"text": "Look", "surface": "web", "voice_input": False}
    plain = SimpleNamespace(kind=record.USER, payload=said)
    with_a_file = {**said, "attachments": [{"id": "a"}]}
    assert not notebook._of_others(plain)
    assert notebook._of_others(SimpleNamespace(kind=record.USER, payload=with_a_file))


# ---------- whom a card would save ----------


def saving(person, says="", **more):
    """A reply of the model that asks to save somebody."""
    asked = tool_call("save_person", {"person": person, **more})
    return (piece(says) if says else b"") + final(tool_calls=[asked])


def last_turn(client, thread_id):
    return read_thread(client, thread_id)["turns"][-1]


def steps_of(model_server):
    return [seen for seen in model_server.chats if seen.purpose == "agent_step"]


@pytest.mark.parametrize("named", ["Nora", " nora ", "the user", "me"])
def test_no_card_would_save_the_person_themselves(client, talk, model_server, named):
    talk.say("Nora. Nice to meet you.", name="Nora")
    before = len(steps_of(model_server))
    said = "Noted, straight it is. I've saved that. What does a Saturday look like?"
    model_server.script(saving(named, says=said, note="Wants it said straight"))

    talk.say("Tell me straight.", ("way", "Wants it straight"), says=None)

    turn = last_turn(client, talk.id)
    assert turn["parts"] == [{"type": "text", "text": said}]  # no card, no correction
    assert turn["steps"] == []
    assert len(steps_of(model_server)) == before + 1  # nothing is said twice
    assert ("way", "Wants it straight") in paper(client)
    talk.say("A long walk.")
    *_, own, told, _ = read_by_the_model(model_server)
    assert own["tool_calls"][0]["function"]["name"] == "save_person"
    assert told["content"] == menu.WRITTEN_DOWN


def test_with_no_word_said_the_model_is_asked_for_one(client, talk, model_server):
    talk.say("Nora.", name="Nora")
    model_server.script(saving("Nora", forget="the pharmacy"), reply("It is off."))
    talk.say("Forget the pharmacy.", says=None)
    assert last_turn(client, talk.id)["parts"] == [
        {"type": "text", "text": "It is off."}
    ]
    assert read_by_the_model(model_server)[-1]["content"] == menu.WRITTEN_DOWN


def test_before_it_has_a_name_whoever_is_named_is_them(client, talk, model_server):
    model_server.script(saving("Nora", says="Hello, Nora."))
    talk.say("Nora. Nice to meet you.", says=None)
    assert [part["type"] for part in last_turn(client, talk.id)["parts"]] == ["text"]


def test_somebody_else_is_asked_about_as_in_any_chat(client, talk, model_server):
    talk.say("Nora.", name="Nora")
    model_server.script(saving("Ada", relation="daughter"))
    talk.say("Save my daughter Ada.", says=None)
    [card] = last_turn(client, talk.id)["parts"]
    assert card["type"] == "decision"

    other = web.new_thread(client)  # they are Nora there too, at once
    model_server.script(saving("Nora", says="I will.", note="Wants it straight"))
    whole_turn(client, other, "Remember that.", "elsewhere")
    [part] = last_turn(client, other)["parts"]
    assert part["type"] == "text"


# ---------- the line in front of their words ----------


WEDNESDAY = "2026-12-09"
GREETS = "Greet them by name, and ask one light thing about their Wednesday"
SAYS, ASKS = "I like that.", "What did you do?"
LONG = " ".join(["word"] * 30)


def add(db, thread_id, answered, text="Hm.", closing=False):
    """A message of theirs and its answer (None: none reached them), as a turn records
    them."""
    turn_id = record.new_turn_id()
    record.append_user(thread_id, turn_id, text, surface="web", db_path=db)
    if closing:
        data = {"text": meeting.CLOSE, "closing": True}
        record.append_note(thread_id, turn_id, builder.NOTEPAD, data, db_path=db)
    if answered is not None:
        record.append_assistant(
            thread_id, turn_id, answered, stop_reason="stop", db_path=db
        )
    record.append_note(thread_id, turn_id, "cleared", {}, db_path=db)


@pytest.fixture
def begun(tmp_path):
    """`begun(*answers, name=)`: an open meeting in which Splash answered so."""
    path = tmp_path / "met.db"

    def make(*answers, name=""):
        profile.prepare(path)
        with conversations.connect(path) as con:
            con.execute("UPDATE desktop_profile SET name = ?", (name,))
        thread_id, _ = meeting.begin(path)
        for text in answers:
            add(path, thread_id, text)
        return thread_id, path

    return make


def line(begun, said, **how):
    thread_id, path = begun
    return meeting.notepad(thread_id, said, db_path=path, **how)


@pytest.mark.parametrize(
    ("answers", "said", "text"),
    [
        # their first message: the first line asked for the name
        ((), "Kofi.", GREETS),
        ((), LONG, GREETS),
        # the first line and one answer asked: two in a row
        ((ASKS,), "Fine.", meeting.OWN),
        ((ASKS,), "I drive a night bus over here.", meeting.TELL),
        ((ASKS,), LONG, meeting.DEEPER),
        ((SAYS, ASKS), "I drive a night bus here.", meeting.ASK),
        ((SAYS, ASKS), "Fine.", meeting.ASK),
        ((SAYS, ASKS, ASKS), "one two three four five six", meeting.OWN),
        ((SAYS, ASKS, ASKS), "one two three four five six seven", meeting.TELL),
        ((SAYS, ASKS, ASKS, SAYS), "Fine.", meeting.NEW_MATTER),
        ((SAYS,), "one two three four five six", meeting.NEW_MATTER),
        ((SAYS,), "one two three four five six seven", meeting.ASK),
        ((SAYS,), " ".join(["word"] * 29), meeting.ASK),
        ((SAYS,), LONG, meeting.DEEPER),
        # a goodbye is answered as any other message
        ((SAYS,), LEAVES, meeting.NEW_MATTER),
        ((ASKS, ASKS), LEAVES, meeting.OWN),
        ((None,), "Fine.", meeting.NEW_MATTER),  # nothing of it reached them
        # their ninth, and their tenth
        ((SAYS,) * 8, "one two three four five six seven", meeting.ASK),
        ((SAYS,) * 9, "Fine.", meeting.CLOSE),
        ((ASKS,) * 9, LONG, meeting.CLOSE),
        ((SAYS,) * 11, "Fine.", meeting.CLOSE),
    ],
)
def test_each_message_gets_the_first_line_that_fits(
    begun, answers, said, text, monkeypatch, asked_about
):
    monkeypatch.setenv("ASSISTANT_TODAY", WEDNESDAY)
    closing = text == meeting.CLOSE
    assert line(begun(*answers), said) == {"text": text, "closing": closing}
    assert asked_about == []  # nobody waits for the model before the answer


def test_with_a_name_known_the_first_message_is_no_greeting(begun):
    assert line(begun(name="Maya"), "Good.") == {"text": meeting.ASK, "closing": False}


def test_what_did_not_reach_them_of_an_answer_does_not_count(begun):
    thread_id, path = begun(SAYS)
    turn_id = record.new_turn_id()
    record.append_user(thread_id, turn_id, "Hm.", surface="web", db_path=path)
    record.append_assistant(
        thread_id,
        turn_id,
        f"{SAYS} {ASKS}",
        stop_reason="stop",
        interrupted_after=len(SAYS),
        db_path=path,
    )
    assert line((thread_id, path), "Fine.")["text"] == meeting.NEW_MATTER


@pytest.mark.parametrize(
    ("answers", "words", "spoken", "sent"),
    [
        ((SAYS,), 3, meeting.ASK, meeting.NEW_MATTER),
        ((SAYS,), 12, meeting.ASK, meeting.ASK),
        ((SAYS,), 40, meeting.DEEPER, meeting.DEEPER),
        ((SAYS, ASKS, ASKS), 3, meeting.TELL, meeting.OWN),
        ((SAYS, ASKS, ASKS), 12, meeting.TELL, meeting.TELL),
        ((), 3, GREETS, GREETS),
        ((SAYS,) * 9, 0, meeting.CLOSE, meeting.CLOSE),
    ],
)
def test_while_they_speak_only_a_short_one_can_not_be_told(
    begun, answers, words, spoken, sent, monkeypatch
):
    monkeypatch.setenv("ASSISTANT_TODAY", WEDNESDAY)
    talk, said = begun(*answers), " ".join(["word"] * words)
    assert line(talk, said, whole=False)["text"] == spoken
    assert line(talk, said)["text"] == sent


def test_no_other_chat_has_one(begun):
    thread_id, path = begun(SAYS)
    other = conversations.create_thread(db_path=path)
    assert meeting.notepad(other, "Fine.", db_path=path) is None
    assert meeting.notepad(None, "Fine.", db_path=path) is None
    add(path, thread_id, SAYS, closing=True)
    assert meeting.notepad(thread_id, "Fine.", db_path=path) is None  # it is done


def in_front_of(model_server):
    """The line in brackets in front of the last message."""
    return read_by_the_model(model_server)[-1]["content"].partition("]\n")[0]


def test_the_model_reads_it_in_front_of_the_message(client, talk, model_server):
    talk.say("Kofi.", says=SAYS)
    line = in_front_of(model_server)
    day = line.removeprefix("[").partition(",")[0]  # the app's clock, not the machine's
    assert line.endswith(f"typed. {meeting.FIRST.format(weekday=day)}")
    talk.say("I drive a night bus, and that since May.", says=ASKS)
    assert in_front_of(model_server).endswith(f"typed. {meeting.ASK}")
    second = read_by_the_model(model_server)[-1]
    talk.say("Hm.")
    assert second in read_by_the_model(model_server)  # it reads the same later


# ---------- how it ends ----------


def test_it_is_done_once_the_goodbye_is_out(client, talk, model_server):
    talk.say("Kofi. I drive a bus.", ("day", "Drives a bus"), name="Kofi")
    held = Stalled(before=piece("Good"), after=reply(" to meet you."))
    model_server.script(held)
    ends = threading.Thread(target=whole_turn, args=(client, talk.id, LEAVES, "end"))
    ends.start()
    assert held.stalled.wait(5)
    assert stands(client)["state"] == "talking"  # its answer is not there yet
    held.finish()
    ends.join(5)
    now = stands(client)
    assert in_front_of(model_server).endswith(meeting.OWN)  # as of any other
    assert (now["state"], now["thread_id"]) == ("done", talk.id)
    assert now["hello"] == HELLO
    noted(client)
    assert paper(client) == [("name", "Kofi"), ("day", "Drives a bus")]
    told = client.get("/v0/profile").json()["meeting"]
    assert told == {"state": "done", "thread_id": talk.id}

    talk.say("One thing more.", ("also", "Plays chess"), says="Nice.")  # it may go on
    assert in_front_of(model_server).endswith("typed")  # with no line
    assert stands(client)["state"] == "done"
    assert paper(client)[-1] == ("also", "Plays chess")


@pytest.fixture
def made_ready(client, monkeypatch):
    """What was known of them each time the next chat was made ready."""
    known = []
    monkeypatch.setattr(reading, "over", lambda *_, **__: known.append(about(client)))
    return known


def test_once_it_is_over_the_next_chat_is_made_ready(talk, made_ready):
    talk.say("Kofi.", name="Kofi")
    assert made_ready == []
    talk.say(LEAVES, ("mind", "Sleeps badly"))
    until(lambda: made_ready, "the next chat")
    assert made_ready == [[("name", "Kofi"), ("mind", "Sleeps badly")]]


def test_so_it_is_when_its_tenth_message_ends_it(talk, made_ready):
    for n in range(9):
        talk.say(f"Word {n}.")
    assert made_ready == []
    talk.say("Word 9.", ("mind", "Sleeps badly"))
    until(lambda: made_ready, "the next chat")
    assert made_ready == [[("mind", "Sleeps badly")]]


def test_a_goodbye_taken_back_takes_the_end_back(client, talk, model_server, noter):
    talk.say("Kofi.", name="Kofi")
    model_server.script(reply("It was good to meet you."))
    test_take_back.whole(client, talk.id, LEAVES, "t1")
    noted(client)
    assert stands(client)["state"] == "done"
    assert test_take_back.taken(client, talk.id, "t1")
    assert stands(client)["state"] == "talking"
    talk.say("I'm off to work each day at five, by bus.")
    assert stands(client)["state"] == "talking"


def test_its_tenth_message_is_answered_with_the_goodbye(
    client, talk, model_server, asked_about
):
    for n in range(9):
        talk.say(f"Word {n}.")
        assert meeting.CLOSE not in in_front_of(model_server)
    talk.say("Word 9.")
    assert meeting.CLOSE in in_front_of(model_server)
    assert stands(client)["state"] == "done"
    # neither the first nor the last
    assert asked_about == [f"Word {n}." for n in range(1, 9)]


def test_only_what_they_say_in_the_open_meeting_is_asked_about(
    client, talk, asked_about
):
    whole_turn(client, web.new_thread(client), LEAVES, "elsewhere")
    talk.say(LEAVES)  # it answers the greeting
    assert asked_about == [] and stands(client)["state"] == "talking"
    talk.say(LEAVES)
    talk.say("One thing more.")  # it is done
    assert asked_about == [LEAVES]


def test_a_card_in_the_last_answer_is_answered_first(
    client, talk, model_server, asked_about
):
    talk.say("Nora.", name="Nora")
    model_server.script(saving("Ada", relation="daughter"))
    talk.say(LEAVES, says=None)
    assert stands(client)["state"] == "talking"
    [card] = last_turn(client, talk.id)["parts"]
    web.answered(client, talk.id, card["decision"]["request_id"], "no")
    assert stands(client)["state"] == "done"
    assert asked_about == [LEAVES]


@pytest.mark.parametrize(
    ("typed", "read"), [("Look: ", ["Look:\n(a text they pasted)"]), ("", [])]
)
def test_a_goodbye_in_a_text_they_pasted_is_not_theirs(begun, asked_about, typed, read):
    thread_id, path = begun(SAYS)
    letter = f"Dear Ada, {'x' * 80}. {LEAVES}"
    record.append_user(
        thread_id,
        record.new_turn_id(),
        typed + letter,
        surface="web",
        pasted=[letter],
        db_path=path,
    )
    assert meeting.leaves(thread_id, db_path=path) is None
    assert asked_about == read


@pytest.fixture
def slow(monkeypatch):
    """The model takes its time over whether `LEAVES` is a goodbye, until `say` is called
    with what it says; `asked` is set once it was asked."""
    asked, told, answers = threading.Event(), threading.Event(), []

    def said(text):
        if text != LEAVES:
            return False
        asked.set()
        assert told.wait(5)
        if isinstance(answers[0], Exception):
            raise answers[0]
        return answers[0]

    def say(answer):
        answers.append(answer)
        told.set()

    monkeypatch.setattr(goodbye, "said", said)
    yield SimpleNamespace(asked=asked, say=say)
    answers.append(False)
    told.set()


def leave(client, talk, model_server, slow):
    """Their second message, answered; the model is being asked about it."""
    talk.say("Kofi.", name="Kofi")
    model_server.script(reply("Sleep well."))
    whole_turn(client, talk.id, LEAVES, "leaves")
    assert slow.asked.wait(5)


def test_the_page_is_told_before_the_notes_are_through(
    client, talk, model_server, noter, slow
):
    held, answers = Stalled(before=piece("{")), []
    leave(client, talk, model_server, slow)
    noter.script(held)
    reads = threading.Thread(target=lambda: answers.append(stands(client)))
    reads.start()
    reads.join(0.2)
    assert answers == []  # it waits
    slow.say(True)
    reads.join(5)
    assert [each["state"] for each in answers] == ["done"]
    assert held.stalled.wait(5)
    assert read_thread(client, talk.id)["noting"]
    held.finish()


def test_the_page_does_not_wait_for_long(client, talk, model_server, slow, monkeypatch):
    monkeypatch.setattr(runs, "TOLD_SECONDS", 0.05)
    leave(client, talk, model_server, slow)
    assert stands(client)["state"] == "talking"
    slow.say(True)
    until(lambda: stands(client)["state"] == "done", "the end")


@pytest.mark.parametrize("problem", [httpx.ConnectError("x"), "preempted"])
def test_when_it_can_not_be_told_the_talk_goes_on(
    client, talk, model_server, noter, slow, caplog, problem
):
    if problem == "preempted":
        problem = gateway.Preempted(goodbye.PURPOSE)
    noter.script(answer(name="Kofi"), answer(("day", "Drives a bus")))
    leave(client, talk, model_server, slow)
    slow.say(problem)
    assert stands(client)["state"] == "talking"
    noted(client)
    assert LEAVES not in caplog.text
    failed = "whether they said goodbye could not be told" in caplog.text
    assert failed is not isinstance(problem, gateway.Preempted)


def test_whoever_says_more_meanwhile_has_not_left(client, talk, model_server, slow):
    leave(client, talk, model_server, slow)
    model_server.script(reply("Oh, a cat?"))
    whole_turn(client, talk.id, "Wait, my cat is on the desk.", "more")
    slow.say(True)
    assert stands(client)["state"] == "talking"
    noted(client)
    assert stands(client)["state"] == "talking"


def test_one_taken_back_meanwhile_ends_nothing(client, talk, model_server, slow):
    talk.say("Kofi.", name="Kofi")
    model_server.script(reply("Sleep well."))
    test_take_back.whole(client, talk.id, LEAVES, "t1")
    assert slow.asked.wait(5)
    assert test_take_back.taken(client, talk.id, "t1")
    slow.say(True)
    talk.say("I'm off to work each day at five, by bus.")
    assert stands(client)["state"] == "talking"


@pytest.mark.parametrize("how", ["done", "talking", "empty", "a later empty one"])
def test_when_its_chat_is_deleted(client, db, talk, how):
    thread_id, after = talk.id, {"done": "done", "empty": "new"}.get(how, "skipped")
    if how == "a later empty one":
        talk.say("Kofi.")
        talk.say(LEAVES)
        thread_id = client.post("/v0/meeting").json()["thread_id"]
    elif how != "empty":
        talk.say("Kofi. I drive a bus.", ("day", "Drives a bus"), name="Kofi")
        if how == "done":
            talk.say(LEAVES)
    gone(client, thread_id)
    now = stands(client)
    assert now == {"state": after, "thread_id": None, "hello": None, "lines": []}
    opened = [talk.id] if how == "a later empty one" else []
    assert [row[0] for row in rows(db, "meeting_openings")] == opened
    if how in ("done", "talking"):  # what they told stays
        assert about(client) == [("name", "Kofi"), ("day", "Drives a bus")]


def test_a_deleted_chat_leaves_nothing_but_the_notes(client, db, data, talk):
    tokens = {kind: deleted.token(kind) for kind in ("said", "answered")}
    talk.say(f"The {tokens['said']}", ("day", "Rows"), says=f"A {tokens['answered']}.")
    assert set(deleted.found(deleted.database_files(data), tokens)) == set(tokens)
    gone(client, talk.id)
    assert deleted.found(deleted.everything(data), tokens) == {}
    assert rows(db, "meeting_openings") == rows(db, "notes_read") == []
    assert about(client) == [("day", "Rows")]


# ---------- passed over, or begun and not spoken in ----------


def test_only_one_never_begun_is_passed_over(client, db):
    assert client.post("/v0/meeting/skip").json()["state"] == "skipped"
    begun = client.post("/v0/meeting").json()
    assert begun["hello"] == HELLO_LATER
    after = client.post("/v0/meeting/skip").json()
    assert after == begun and after["state"] == "talking"


@pytest.mark.parametrize("later", [False, True])
@pytest.mark.parametrize("spoken", [False, True])
def test_a_start_undoes_one_nobody_spoke_in(db, data, noter, ran, later, spoken):
    with serving(db, desktop=True) as client:
        if later:
            client.post("/v0/meeting/skip").raise_for_status()
        thread_id = client.post("/v0/meeting").json()["thread_id"]
        if spoken:
            whole_turn(client, thread_id, "Kofi.")
            noted(client)
    with serving(db, desktop=True) as client:
        now = stands(client)
        chat = conversations.get_thread(thread_id, db_path=db)
        if spoken:
            assert (now["state"], now["thread_id"]) == ("talking", thread_id)
            assert chat is not None
            return
        assert now["state"] == ("skipped" if later else "new")
        assert chat is None and rows(db, "meeting_openings") == []
        if not later:  # they are greeted again
            assert client.post("/v0/meeting").json()["hello"] == HELLO


# ---------- a chat like any other ----------


def test_it_is_read_into_memory_and_goes_after_30_quiet_days(client, db, talk):
    talk.say("Kofi. I drive a bus.", ("day", "Drives a bus"), name="Kofi")
    talk.say(LEAVES)
    assert web.listed(client, talk.id)["memory"] == "pending"
    assert web.delete(client, talk.id).status_code == 409  # not without a word

    now = datetime.now(UTC) + timedelta(hours=7)
    assert retirement.retire_idle(now, db_path=db) == [talk.id]
    read = []
    harvested = harvest.harvest_pending(
        now, distill=lambda thread, _: read.append(thread.thread_id), db_path=db
    )
    assert harvested == read == [talk.id]
    assert read_thread(client, talk.id)["title"] == meeting.TITLE
    late = now + timedelta(days=30)
    assert harvest.delete_expired(late, db_path=db) == [talk.id]
    now = stands(client)
    assert (now["state"], now["thread_id"]) == ("done", None)
    assert about(client) == [("name", "Kofi"), ("day", "Drives a bus")]


# The tables of the version before, whose lines were kept only by a choice at the end.
OLD_TABLES = """
CREATE TABLE meeting_threads (thread_id TEXT PRIMARY KEY);
CREATE TABLE meeting_lines (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    thread_id   TEXT NOT NULL,
    heading     TEXT NOT NULL,
    text        TEXT NOT NULL,
    turn_id     TEXT NOT NULL,
    observed_at TEXT NOT NULL
);
"""


@pytest.mark.parametrize("meets", ["open", "done"])
def test_what_an_older_version_noted_on_a_paper_becomes_no_note(
    db, data, noter, ran, behind, meets
):
    profile.prepare(db)
    chats = [conversations.create_thread(title=meeting.TITLE, db_path=db) for _ in "ab"]
    ordinary = conversations.create_thread(db_path=db)
    for thread_id in (*chats, ordinary):
        add(db, thread_id, SAYS, text="I feel zebra lost.")
    of_then = "2026-12-01T10:00:00+00:00"
    with closing(sqlite3.connect(db)) as con, con:
        con.executescript(OLD_TABLES)
        con.executemany("INSERT INTO meeting_threads VALUES (?)", [(c,) for c in chats])
        con.executemany(
            "INSERT INTO meeting_openings VALUES (?, 1, '')", [(c,) for c in chats]
        )
        con.execute(  # read for memory before, for whatever reason
            "UPDATE conversations SET extracted_at = ? WHERE thread_id = ?",
            (of_then, chats[0]),
        )
        [(last,)] = con.execute(
            "SELECT MAX(id) FROM thread_entries WHERE thread_id = ?", (chats[0],)
        )
        con.execute("INSERT INTO notes_read VALUES (?, ?)", (chats[0], last))
        if meets == "open":
            con.execute(
                "INSERT INTO meeting_lines VALUES (1, ?, 'mind', 'zebra', 't', ?)",
                (chats[1], of_then),
            )
            stood = ("talking", chats[1])
        else:
            con.execute("INSERT INTO notes_read VALUES (?, ?)", (chats[1], last + 99))
            stood = ("done", None)
        con.execute("UPDATE first_meeting SET state = ?, thread_id = ?", stood)

    with serving(db, desktop=True) as client:
        tables = {name for (name,) in rows(db, "sqlite_master", "name")}
        assert not {"meeting_lines", "meeting_threads"} & tables
        now = stands(client)
        assert (now["state"], now["thread_id"]) == stood
        read_for_notes = []
        noter.script(lambda seen: read_for_notes.append(seen) or answer())
        behind.run()  # what a start catches up with
        assert about(client) == [] and len(noter.replies) == 1  # the ordinary chat's
        listed = {
            t["thread_id"]: t["memory"]
            for t in client.get("/v0/threads").json()["threads"]
        }
        assert [listed[c] for c in (*chats, ordinary)] == ["saved", "saved", "pending"]
    at = dict(rows(db, "conversations", "thread_id, extracted_at"))
    assert at[chats[0]] == of_then and at[ordinary] is None
    later = datetime.now(UTC) + timedelta(hours=7)
    retirement.retire_idle(later, db_path=db)
    harvested = harvest.harvest_pending(later, distill=lambda *_: None, db_path=db)
    assert harvested == [ordinary]


# ---------- its first line aloud ----------


def test_its_first_line_is_read_aloud(db, data, noter, ran, engines, model_server):
    data.mkdir()
    web.switched_on(db, "voice_on")

    def aloud(client):
        return client.post("/v0/meeting/speech")

    with serving(db, desktop=True, machine=web.VOICED) as client:
        until(lambda: web.voice_state(client) == "ready", "the engines")
        assert aloud(client).status_code == 404  # none is open
        thread_id = client.post("/v0/meeting").json()["thread_id"]
        assert aloud(client).status_code == 200
        assert " ".join(engines.synthesized) == HELLO
        client.put("/v0/features/voice", json={"on": False}).raise_for_status()
        off = aloud(client)
        assert (off.status_code, off.json()) == (409, {"error": "voice_off"})
        client.put("/v0/features/voice", json={"on": True}).raise_for_status()
        until(lambda: web.voice_state(client) == "ready", "the engines")
        for text in ("Kofi.", LEAVES):
            model_server.script(reply("Good."))
            whole_turn(client, thread_id, text, text)
        assert stands(client)["state"] == "done"
        assert aloud(client).status_code == 404
