"""The first meeting (`assistant.meeting`) through the app's own routes: its chat, what
the model reads in it, the paper that fills up beside it, and what the person keeps.

The model is scripted, the notes requests (`notes.PURPOSE`) apart from the turns, as the
names of chats are; the tools are stubbed."""

import itertools
import sqlite3
import threading
from contextlib import closing
from types import SimpleNamespace

import httpx
import pytest
import test_api_app as web
import test_delete_leaves_nothing as deleted
import test_take_back
from fake_model_server import FakeModelServer, Stalled, final, piece, reply, tool_call
from test_api_app import read_thread, serving, until, whole_turn, workers
from test_notes import answer

from assistant import meeting, notebook
from assistant.agent import notes, reading, snapshot, top
from assistant.conversations import record, titles
from assistant.conversations import store as conversations
from assistant.models import gateway
from assistant.owner import store as owner
from assistant.tools import menu
from assistant.tools.tool import ToolResult

start, ran, engines = web.start, web.ran, web.engines
db, data = deleted.db, deleted.data

HELLO = "Hi, I'm Splash. What should I call you?"
ALL_WANTED = [("mind", "Feels lost"), ("day", "Up at six"), ("way", "Straight out")]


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
    until(lambda: not stands(client)["writing"], "the notes")


def paper(client):
    return [(line["heading"], line["text"]) for line in stands(client)["lines"]]


def keep(client, *ids):
    return client.post("/v0/meeting/keep", json={"lines": list(ids)})


def keep_all(client):
    kept = keep(client, *(line["id"] for line in stands(client)["lines"]))
    assert kept.status_code == 200
    return kept.json()


def rows(db, table, what="*"):
    with closing(sqlite3.connect(db)) as con:
        return con.execute(f"SELECT {what} FROM {table}").fetchall()


def about(client):
    return {(n["kind"], n["text"]) for n in client.get("/v0/owner").json()["notes"]}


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
    assert first["missing"] == ["name", "mind", "day", "way"]
    assert not first["closing"] and not first["writing"] and first["question"] is None
    assert asked_for == [(first["thread_id"],)]  # read ahead when it is made
    chat = read_thread(client, first["thread_id"])
    assert (chat["title"], chat["hello"]) == ("Getting to know you", HELLO)
    assert chat["turns"] == []  # the line is no message of the record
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
    ("first", "name", "heading", "begins", "asks_name"),
    [
        (
            True,
            "",
            "This is your first talk with them",
            "They have just opened the app for the first time, and you have asked what "
            + "to call them. You lead",
            True,
        ),
        (
            False,
            "Maya",
            "This is the talk in which you get to know them",
            "They want you two to get to know each other, and you have asked what is "
            + "on their mind these days. You lead",
            False,
        ),
    ],
)
def test_the_section_is_put_together_from_two_facts(
    first, name, heading, begins, asks_name
):
    section = meeting.Opening(first, name).section
    assert section.startswith(f"{heading}\n{begins}")
    assert ("- what to call them\n" in section) == asks_name
    assert section.endswith("keep the notes: you do not ask that.")


def test_a_second_one_leaves_the_first_ones_line_and_text_as_they_were(
    client, db, talk, model_server
):
    talk.say("Maya.", name="Maya")
    keep_all(client)
    second = client.post("/v0/meeting").json()

    assert second["thread_id"] != talk.id
    line = "Hi Maya. Let's get to know each other. What's on your mind these days?"
    assert second["hello"] == line == read_thread(client, second["thread_id"])["hello"]
    assert second["missing"] == ["mind", "day", "way"]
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
    assert stands(client)["missing"] == ["mind", "way"]
    assert "noted already:\nSplash:\n> " + HELLO in asked(noter)

    talk.say("Days since May.", ("day", "Drives by day"), wrong=[2])
    assert paper(client) == [("name", "Kofi"), ("day", "Drives by day")]
    read = asked(noter)
    assert "1. name: Kofi\n2. day: Drives a night bus" in read
    assert "Person:\n> Kofi. I drive a night bus.\nSplash:\n> And then?" in read
    assert read.endswith("now:\n> Days since May.") and len(noter.replies) == 2

    talk.say("Call me Koko.", ("day", "Drives by day"), name="Koko")
    assert paper(client) == [("day", "Drives by day"), ("name", "Koko")]
    [line] = [row for row in rows(db, "meeting_lines") if "Koko" in row]
    said = [e for e in record.entries(talk.id, db_path=db) if e.kind == record.USER][-1]
    assert line[4:] == (said.turn_id, said.created_at)


def test_what_is_still_open_goes_on_the_paper_and_becomes_a_note(client, talk):
    talk.say("I should redo my CV.", ("open", "Redo the CV"))
    assert paper(client) == [("open", "Redo the CV")]
    assert "open" not in stands(client)["missing"]
    keep_all(client)
    assert ("open", "Redo the CV") in about(client)


def test_the_page_hears_that_the_notes_are_on_their_way(
    client, talk, model_server, noter
):
    late = Stalled(after=answer(("mind", "Feels lost")))
    noter.script(late)
    model_server.script(reply("Tell me."))
    assert whole_turn(client, talk.id, "I feel lost.")[-1]["event"] == "done"
    assert stands(client)["writing"] is True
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


# ---------- what is still missing, and the end ----------


def in_front_of(model_server):
    """The line in brackets in front of the last message."""
    return read_by_the_model(model_server)[-1]["content"].partition("]\n")[0]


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
    assert told["content"] == menu.ON_THE_NOTEPAD


def test_with_no_word_said_the_model_is_asked_for_one(client, talk, model_server):
    talk.say("Nora.", name="Nora")
    model_server.script(saving("Nora", forget="the pharmacy"), reply("It is off."))
    talk.say("Forget the pharmacy.", says=None)
    assert last_turn(client, talk.id)["parts"] == [
        {"type": "text", "text": "It is off."}
    ]
    assert read_by_the_model(model_server)[-1]["content"] == menu.ON_THE_NOTEPAD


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

    other = web.new_thread(client)
    model_server.script(saving("Nora", note="Wants it straight"))
    whole_turn(client, other, "Remember that.", "elsewhere")
    [card] = last_turn(client, other)["parts"]
    assert card["type"] == "decision"


def test_what_is_missing_stands_in_front_of_their_words(client, talk, model_server):
    talk.say("Kofi.", name="Kofi")
    assert "notepad" not in in_front_of(model_server)
    talk.say("I feel lost.", ("mind", "Feels lost"))
    wants = [meeting.WANTS[h] for h in ("mind", "day", "way")]
    assert meeting.MISSING.format(wants="; ".join(wants)) in in_front_of(model_server)
    second = read_by_the_model(model_server)[-1]
    talk.say("Hm.")
    assert second in read_by_the_model(model_server)  # it reads the same later
    assert meeting.WANTS["mind"] not in in_front_of(model_server)


def test_with_every_heading_filled_the_talk_comes_to_its_end(
    client, talk, model_server
):
    talk.say("Kofi. All of it.", *ALL_WANTED, name="Kofi")
    now = stands(client)
    assert now["missing"] == [] and not now["closing"] and now["question"] is None

    held = Stalled(before=piece("Good"), after=reply(" talk."))
    model_server.script(held)
    ends = threading.Thread(
        target=whole_turn, args=(client, talk.id, "That is me.", "end")
    )
    ends.start()
    assert held.stalled.wait(5)
    assert not stands(client)["closing"]  # its answer is not there yet
    held.finish()
    ends.join(5)
    noted(client)
    assert meeting.CLOSE in in_front_of(model_server)
    now = stands(client)
    assert now["closing"] and now["question"] == "Should I keep these?"

    talk.say("One thing more.", ("also", "Plays chess"), says="Nice.")  # it may go on
    assert ("also", "Plays chess") in paper(client)
    assert stands(client)["question"] == "Should I keep these?"
    for line in stands(client)["lines"]:
        client.delete(f"/v0/meeting/lines/{line['id']}").raise_for_status()
    now = stands(client)
    assert now["closing"] and now["question"] is None and now["lines"] == []


def test_a_question_of_splashs_own_comes_before_the_one_about_the_notes(
    client, talk, model_server
):
    talk.say("Kofi. All of it.", *ALL_WANTED, name="Kofi")
    talk.say("I run.", says="Want me to put a run in your calendar? Talk any time.")
    now = stands(client)
    assert now["closing"] and now["question"] is None

    model_server.script(final(tool_calls=[tool_call("add_reminder", web.REMINDER)]))
    talk.say("Yes, please.", says=None)
    now = stands(client)
    assert now["closing"] and now["question"] is None  # a card waits
    [*_, card] = read_thread(client, talk.id)["turns"][-1]["parts"]
    model_server.script(reply("Added it."))
    web.answered(client, talk.id, card["decision"]["request_id"], "yes")
    until(lambda: stands(client)["question"] == meeting.QUESTION, "the question")


def test_it_does_not_ask_after_an_answer_that_was_stopped(client, talk, model_server):
    talk.say("Kofi. All of it.", *ALL_WANTED, name="Kofi")
    held = Stalled(before=piece("It was good to meet you."))
    model_server.script(held)
    ends = threading.Thread(target=whole_turn, args=(client, talk.id, "Bye.", "end"))
    ends.start()
    assert held.stalled.wait(5)
    assert client.post(f"/v0/threads/{talk.id}/stop").json() == {"stopped": True}
    ends.join(5)
    noted(client)
    now = stands(client)
    assert now["closing"] and now["question"] is None
    talk.say("Sorry, go on.", says="It was good to meet you.")
    assert stands(client)["question"] == meeting.QUESTION


def test_after_twelve_messages_it_comes_to_its_end(client, talk, model_server):
    for n in range(12):
        talk.say(f"Word {n}.")
    assert "Still missing" in in_front_of(model_server)
    assert not stands(client)["closing"]
    talk.say("Word 12.")
    assert meeting.CLOSE in in_front_of(model_server) and stands(client)["closing"]


def test_what_they_kept_before_is_not_asked_again_but_their_mind_is(client, talk):
    talk.say("Kofi.", *ALL_WANTED, name="Kofi")
    keep_all(client)
    assert client.post("/v0/meeting").json()["missing"] == ["mind"]


def test_once_it_is_over_its_chat_is_one_like_any_other(
    client, talk, model_server, noter
):
    """What was said up to then has had its choice, and is not read again."""
    talk.say("Kofi. I drive a night bus.", ("day", "Drives a night bus"), name="Kofi")
    client.post("/v0/meeting/skip").raise_for_status()
    before = len(noter.replies)
    noter.script(answer(("mind", "Feels lost")))
    model_server.script(reply("Fine."))
    whole_turn(client, talk.id, "I feel lost.", "later")
    until(lambda: not workers(), "the turn's work")
    assert "notepad" not in in_front_of(model_server)
    assert len(noter.replies) == before + 1
    assert "The notes so far:\n(nothing yet)" in asked(noter)
    assert about(client) == {("mind", "Feels lost")} and paper(client) == []


# ---------- kept, or not ----------


def test_nothing_is_known_before_they_keep_it(client, db, talk, model_server):
    talk.say("Kofi. I feel lost.", ("mind", "Feels zebra lost"), name="Kofi")
    talk.say("Yes.")

    assert about(client) == set() and client.get("/v0/profile").json()["name"] == ""
    tables = {
        name for (name,) in rows(db, "sqlite_master WHERE type = 'table'", "name")
    }
    assert {t for t in tables if "zebra" in str(rows(db, t))} == {"meeting_lines"}
    model_server.script(reply("Hi."))
    whole_turn(client, web.new_thread(client), "Hello.")
    assert "zebra" not in str([seen.json for seen in model_server.chats])


def test_what_they_keep_becomes_notes_about_them(client, db, talk, monkeypatch):
    talk.say("Kofi. All of it.", *ALL_WANTED, name="Kofi")
    ids = {line["heading"]: line["id"] for line in stands(client)["lines"]}
    refreshed = []
    monkeypatch.setattr(reading, "refresh", lambda: refreshed.append(True))

    after = keep(client, ids["name"], ids["mind"]).json()

    assert (after["state"], after["thread_id"], after["lines"]) == ("done", None, [])
    assert refreshed
    assert about(client) - {("name", "Kofi")} == {("mind", "Feels lost")}
    assert client.get("/v0/profile").json()["name"] == "Kofi"
    said = record.entries(talk.id, db_path=db)[0]
    with conversations.connect(db) as con:
        [kept] = [n for n in owner.approved(con) if n["kind"] == "mind"]
    assert (kept["approval"], kept["source"]) == ("confirmed", "")
    assert (kept["thread_id"], kept["turn_id"]) == (talk.id, said.turn_id)
    assert rows(db, "meeting_lines") == []


def test_a_line_that_is_gone_keeps_none_of_them(client, db, talk):
    talk.say("Kofi. All of it.", *ALL_WANTED, name="Kofi")
    lines = [line["id"] for line in stands(client)["lines"]]
    assert client.delete(f"/v0/meeting/lines/{lines[-1]}").status_code == 204
    assert client.delete(f"/v0/meeting/lines/{lines[-1]}").status_code == 404

    refused = keep(client, *lines)

    assert (refused.status_code, refused.json()) == (409, {"error": "changed"})
    assert stands(client)["state"] == "talking" and len(paper(client)) == 3
    assert about(client) == set() and rows(db, "memories") == []
    assert keep(client, *lines[:-1]).status_code == 200
    assert keep(client).status_code == 409  # none is open


def test_what_knowledge_holds_already_counts_as_kept(client, db, talk, model_server):
    talk.say("I feel lost.", ("mind", "Feels lost"))
    keep_all(client)
    second = client.post("/v0/meeting").json()["thread_id"]
    with conversations.connect(db) as con:
        con.execute(
            "INSERT INTO meeting_lines (thread_id, heading, text, turn_id, observed_at)"
            " VALUES (?, 'mind', 'Feels lost', 't', '2026-12-22T10:00:00+00:00')",
            (second,),
        )
    assert keep_all(client)["state"] == "done"
    assert about(client) == {("mind", "Feels lost")}
    assert len(rows(db, "memories")) == 1


@pytest.mark.parametrize("how", ["keep nothing", "delete the chat"])
def test_what_they_do_not_keep_is_nowhere(client, db, data, talk, how):
    tokens = {kind: deleted.token(kind) for kind in ("mind", "day")}
    talk.say("Kofi.", *((kind, f"The {tokens[kind]}") for kind in tokens), name="Kofi")
    assert set(deleted.found(deleted.database_files(data), tokens)) == set(tokens)
    if how == "keep nothing":
        assert keep(client).json()["state"] == "done"
        assert read_thread(client, talk.id)["turns"]
    else:
        assert web.delete(client, talk.id, "discard").status_code < 300
        until(lambda: web.listed(client, talk.id) is None, "the delete")
        assert client.get("/v0/profile").json()["meeting"]["state"] == "skipped"
        assert rows(db, "meeting_openings") == rows(db, "notes_read") == []
    until(lambda: not workers(), "the workers")
    assert deleted.found(deleted.everything(data), tokens) == {}
    assert rows(db, "meeting_lines") == []
    assert about(client) == set()


# ---------- passed over ----------


def test_a_chat_nobody_spoke_in_goes_when_they_look_around_on_their_own(client, db):
    assert client.post("/v0/meeting/skip").json()["state"] == "skipped"
    thread_id = client.post("/v0/meeting").json()["thread_id"]
    after = client.post("/v0/meeting/skip").json()
    assert (after["state"], after["thread_id"]) == ("skipped", None)
    assert conversations.get_thread(thread_id, db_path=db) is None


def test_one_with_a_message_stays_an_ordinary_chat(client, db, talk):
    talk.say("Kofi.", name="Kofi")
    after = client.post("/v0/meeting/skip").json()
    assert (after["state"], after["lines"]) == ("skipped", [])
    assert read_thread(client, talk.id)["turns"]
    assert rows(db, "meeting_lines") == []


def test_an_empty_one_deleted_by_hand_is_still_to_come(client, db):
    thread_id = client.post("/v0/meeting").json()["thread_id"]
    assert web.delete(client, thread_id, "discard").status_code < 300
    until(lambda: stands(client)["state"] == "new", "the delete")
    assert rows(db, "meeting_openings") == []


# ---------- its two lines aloud ----------


def test_its_lines_are_read_aloud(db, data, noter, ran, engines, model_server):
    data.mkdir()
    web.switched_on(db, "voice_on")

    def aloud(client, line):
        return client.post("/v0/meeting/speech", json={"line": line})

    with serving(db, desktop=True, machine=web.VOICED) as client:
        until(lambda: web.voice_state(client) == "ready", "the engines")
        assert aloud(client, "hello").status_code == 404  # none is open
        thread_id = client.post("/v0/meeting").json()["thread_id"]
        assert aloud(client, "hello").status_code == 200
        assert " ".join(engines.synthesized) == HELLO
        assert aloud(client, "question").status_code == 404  # not at its end
        noter.script(answer(*ALL_WANTED, name="Kofi"))
        model_server.script(reply("Hm."), reply("Fine."))
        for text in ("Kofi.", "That is me."):
            whole_turn(client, thread_id, text, text)
            noted(client)
        engines.synthesized.clear()
        assert aloud(client, "question").status_code == 200
        assert engines.synthesized == [meeting.QUESTION]
        client.put("/v0/features/voice", json={"on": False}).raise_for_status()
        off = aloud(client, "hello")
        assert (off.status_code, off.json()) == (409, {"error": "voice_off"})
