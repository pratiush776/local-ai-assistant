"""A real turn against a scratch database and a scripted provider."""

from datetime import UTC, datetime, timedelta

import test_knowledge_view
from fake_model_server import reply, tool_call
from test_snapshot import THREAD, turn

from assistant import clock
from assistant.agent import engine
from assistant.conversations import record
from assistant.spaces import store

db = test_knowledge_view.db
embedded = test_knowledge_view.embedded
knowledge = test_knowledge_view.knowledge


def displayed(events):
    return "".join(e.text for e in events if e.kind == "delta")


def guessed(name):
    return reply(
        "I'm opening the other one.",
        tool_calls=[tool_call("open_space", {"name": name})],
    )


def test_explicit_reference_before_display_or_record(db, knowledge, model_server):
    store.make("Radio", "", path=db)
    store.make("Radio plays", "", path=db)
    model_server.script(guessed("Radio"), reply("No files here."))
    events = turn(db, "What's in my Radio plays space?")
    assert displayed(events) == "No files here."
    [shown] = [e.data for e in events if e.kind == "show"]
    assert shown["open"]["title"] == "Radio plays"
    [read] = [e.data for e in events if e.kind == "tool_call"]
    assert read["args"] == {"name": "Radio plays"}
    [proposal] = [
        m for m in model_server.chats[1].json["messages"] if m.get("tool_calls")
    ]
    assert proposal["tool_calls"][0]["function"]["arguments"] == read["args"]


def test_ambiguity_ends_before_a_second_guess(db, knowledge, model_server):
    store.make("Radio drama", "", path=db)
    store.make("Radio plays", "", path=db)
    model_server.script(guessed("Radio plays"))
    events = turn(db, "Open my Radio space.")
    assert displayed(events) == "What’s the full name of the space you mean?"
    assert not any(e.kind in {"show", "approval_request"} for e in events)
    assert len(model_server.chats) == 1
    assert sum(e.kind == "tool_result" for e in events) == 1


def test_date_key_only_goes_to_the_model(db, model_server, monkeypatch):
    monkeypatch.setattr(clock, "today", lambda: "2032-03-01")
    stamp = (datetime.now() - timedelta(days=1)).replace(hour=12).astimezone(UTC)
    previous = record.new_turn_id()
    text = "I will work on the poster tomorrow."
    record.append_user(
        THREAD, previous, text, surface="web", now=stamp.isoformat(), db_path=db
    )
    record.append_assistant(
        THREAD, previous, "OK", stop_reason="stop", now=stamp.isoformat(), db_path=db
    )
    model_server.script(reply("March 1"))
    turn(db, "When did I say I would work on that poster?")
    [past, present] = [
        m["content"]
        for m in model_server.chats[0].json["messages"]
        if m["role"] == "user"
    ]
    assert "2032-02-29" in past and "2032-03-01" in past
    assert "[Sent " not in present
    assert record.entries(THREAD, db_path=db)[0].payload["text"] == text
    assert "[Sent " not in str(engine.history(THREAD, db_path=db))


def test_distinct_requested_space_after_an_exclusion(db, knowledge, model_server):
    store.make("Lab designs", "", path=db)
    store.make("Lab receipts", "", path=db)
    model_server.script(guessed("Lab designs"), reply("Empty."))
    events = turn(
        db, "Do not open Lab designs. Is there anything in the Lab receipts space?"
    )
    assert displayed(events) == "Empty."
    assert [e.data["open"]["title"] for e in events if e.kind == "show"] == [
        "Lab receipts"
    ]
