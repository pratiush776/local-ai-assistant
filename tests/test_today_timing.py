"""Ordinary web chat uses the live Today reader, never a model's arithmetic."""

import pytest
import test_conversation_plan as ren
from fake_model_server import reply
from test_today_chat_context import advance

from assistant.agent import engine
from assistant.conversations import record
from assistant.conversations import store as conversations
from assistant.today import chat_context
from assistant.tools import registry, store

owner = ren.owner


@pytest.fixture
def chat(owner, model_server):
    ren.prepare(owner)
    thread = conversations.create_thread(db_path=owner)
    registry.install("today", [chat_context.tool(owner)])

    def ask(text, *, coded=True, **kwargs):
        events = list(
            engine.run_turn(thread, text, surface="web", db_path=owner, **kwargs)
        )
        answer = "".join(e.text for e in events if e.kind == "delta")
        assert (
            answer
            == events[-1].text
            == record.messages(thread, db_path=owner)[-1].content
        )
        if coded:
            assert [e.text for e in events if e.kind == "tool_call"] == ["read_today"]
            assert not any(
                e.kind in ("model_call", "approval_request", "changed") for e in events
            )
            tool = next(
                e
                for e in reversed(record.entries(thread, db_path=owner))
                if e.kind == "tool"
            )
            assert not tool.payload["trusted"]
            assert not model_server.chats
        return answer

    try:
        yield ask
    finally:
        registry.remove("today")


def test_opening_followup_and_interruption(chat, owner):
    line = chat("What can I squeeze in before my next commitment?")
    for fact in (
        "97 minutes",
        "10:25 AM",
        "felt stars",
        "24 minutes",
        "9:12 AM",
        "73 minutes",
    ):
        assert fact in line
    assert "9:12 AM" in chat(
        "If I start now, when would I finish and how much time would that leave?"
    )
    advance(owner)
    changed = chat("Would that still fit?")
    assert "14 minutes" in changed and "no longer current" in changed
    assert "felt stars" not in changed and "cables" not in changed
    line = chat(
        "What's changed this morning, and what can I actually do before my next event?"
    )
    for fact in (
        "moved from 10:25 AM to 9:32 AM",
        "14 minutes",
        "lantern cables",
        "9:25 AM",
        "7 minutes to spare",
    ):
        assert fact in line
    assert "done" not in line and "booked" not in line
    assert "7 minutes before" in chat("How much time will I have left after that?")
    assert "9:25 AM" in chat("How much buffer would it leave me before the delivery?")
    assert "9:25 AM" in chat("So when would I finish?")


def test_just_time_never_pitches_an_activity_and_rechecks_edits(chat, owner):
    assert (
        chat("How much free time do I have?")
        == "You have 97 minutes before your next event at 10:25 AM."
    )
    with store.connect() as db:
        db.execute(
            "INSERT INTO reminders(text,date,time,done) VALUES('Pack','2026-12-16','08:55',0)"
        )
    assert (
        chat("How long am I free?")
        == "You have 7 minutes until your reminder at 8:55 AM."
    )
    assert "felt stars" not in chat("What fits right now?")


def test_failed_refresh_cannot_resurrect_the_previous_suggestion(chat, monkeypatch):
    assert "9:12 AM" in chat("What can I get done now?")
    monkeypatch.setattr(chat_context, "snapshot", lambda _: None)
    assert "couldn’t verify" in chat("What time would I be done if I start now?")


def test_new_reminder_changes_the_boundary_of_a_named_followup(chat, owner):
    assert "9:12 AM" in chat("Can I do something before my next commitment?")
    with store.connect() as db:
        db.execute(
            "INSERT INTO reminders(text,date,time,done) VALUES('Call','2026-12-16','09:30',0)"
        )
    line = chat("How much breathing room would that give me before the delivery?")
    assert "reminder at 9:30 AM" in line and "changed" in line
    assert "73 minutes" not in line and "10:25 AM" not in line


def test_no_calendar_boundary_is_not_a_free_evening(chat, owner):
    with store.connect() as db:
        db.execute("DELETE FROM events")
        db.execute("UPDATE reminders SET done=1")
    assert "can’t verify" in chat("How much time do I have?")


def test_a_busy_day_does_not_offer_work(chat, owner):
    with store.connect() as db:
        db.execute(
            "UPDATE events SET start='2026-12-16T08:20:00' WHERE title='Dress form delivery'"
        )
    assert "commitment right now" in chat("What fits now?")


def test_verified_time_is_distinct_from_suggestion_permission(chat, owner):
    with store.connect() as db:
        db.execute("UPDATE week_sources SET allowed=0 WHERE kind='personal'")
    line = chat("What could I do before my next event?")
    assert "97 minutes" in line and "don’t have a suggestion" in line
    assert "felt stars" not in line


@pytest.mark.parametrize(
    "message",
    [
        "How long until my next event and remind me ten minutes before it?",
        "Could you write a story about ‘What fits now?’",
        "What can I do before my next event tomorrow?",
        "If I start now, when would I finish?",
        "No tools. How much free time do I have?",
    ],
)
def test_other_requests_stay_in_normal_chat(chat, model_server, message):
    model_server.script(reply("Normal route."))
    assert chat(message, coded=False) == "Normal route."
    assert model_server.chats[-1].json["messages"][-1]["role"] == "user"
