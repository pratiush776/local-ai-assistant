"""Real local reads, synthetic rows and an unused scripted model."""

import sqlite3

import pytest
import test_calendar_view
from fake_model_server import reply
from test_calendar_view import TODAY, TOMORROW, add, results, said, shows, turn

from assistant.agent import availability, engine
from assistant.conversations import record
from assistant.tools import registry, reminders, store
from assistant.tools.tool import ToolResult

calendar = test_calendar_view.calendar
db = test_calendar_view.db
thread = test_calendar_view.thread
BOTH = {"list_events", "list_reminders"}


def reminder(at, day=TOMORROW, done=False):
    with store.connect() as conn:
        conn.execute(
            "INSERT INTO reminders(text,date,time,done) VALUES('Pickup',?,?,?)",
            (day, at, done),
        )


def check(model_server, thread, db, question, *, scope=None):
    model_server.script(reply("Yes, you are free."))
    events = turn(thread, db, question, settings=engine.Settings(tools=scope))
    assert not model_server.chats
    assert not any(
        e.kind in {"approval_request", "changed", "model_call"} for e in events
    )
    assert (
        said(events)
        == events[-1].text
        == record.messages(thread, db_path=db)[-1].content
    )
    return events


def test_calendar_alone_cannot_clear_a_window_with_a_reminder(model_server, thread, db):
    reminder("09:35")
    events = check(
        model_server,
        thread,
        db,
        "Check my calendar and reminders for tomorrow. Am I free from 9 to 10 in the morning?",
    )
    assert [e.text for e in events if e.kind == "tool_call"] == [
        "list_events",
        "list_reminders",
    ]
    assert [s["app"] for s in shows(events)] == ["calendar", "reminders"]
    assert said(events) == (
        "No calendar events overlap Saturday, December 5, 9:00–10:00 AM. "
        "You have a reminder at 9:35 AM."
    )


@pytest.mark.parametrize(
    "question,start,end",
    [
        (
            "Looking at my calendar and reminders, am I free between 2 pm and 3 pm tomorrow?",
            "14:00",
            "15:00",
        ),
        (
            "With both my reminders and calendar in mind, am I free from 10 am to 11 am tomorrow?",
            "10:00",
            "11:00",
        ),
        (
            "Please check both my calendar and my reminders. Am I free tomorrow from 09:15 to 10:30?",
            "09:15",
            "10:30",
        ),
        ("Are we available 12:05–1 PM on 2026-12-05?", "12:05", "13:00"),
        (
            "Am I free on Saturday from 3 to 4 pm? Check both my calendar and my reminders.",
            "15:00",
            "16:00",
        ),
        ("Am I busy tomorrow afternoon between 3 and 4?", "15:00", "16:00"),
    ],
)
def test_window_inputs(question, start, end):
    plan = availability.plan(question, available=BOTH)
    assert isinstance(plan, availability.Check)
    assert f"{plan.start:%Y-%m-%d %H:%M}" == f"{TOMORROW} {start}"
    assert f"{plan.end:%Y-%m-%d %H:%M}" == f"{TOMORROW} {end}"
    assert set(plan.sources) == BOTH


def test_event_overlap_and_half_open_reminder_window(model_server, thread, db):
    add("1", "private title", f"{TODAY}T23:30", f"{TOMORROW}T09:23")
    add("2", "ends at start", f"{TOMORROW}T08:15", f"{TOMORROW}T09:00:00")
    add("3", "starts at end", f"{TOMORROW}T10:00", f"{TOMORROW}T10:15")
    reminder("09:00")
    reminder("09:59")
    reminder("10:00")
    reminder(None)
    reminder("09:10", done=True)
    reminder("09:01", day=TODAY)
    events = check(model_server, thread, db, "Am I free tomorrow from 9 to 10 AM?")
    text = said(events)
    assert "a calendar event" in text and "11:30 PM" in text and "9:23 AM" in text
    assert "2 reminders" in text and "9:00 AM, 9:59 AM" in text
    assert "private title" not in text


@pytest.mark.parametrize(
    "scope, source, app, expected, excluded",
    [
        ("list_events", "calendar", "calendar", "a calendar event", "reminder"),
        ("list_reminders", "reminders", "reminders", "a reminder", "calendar"),
    ],
)
def test_one_named_source_stays_within_scope(
    model_server, thread, db, scope, source, app, expected, excluded
):
    add("1", "private title", f"{TOMORROW}T09:15", f"{TOMORROW}T09:30")
    reminder("09:12")
    events = check(
        model_server,
        thread,
        db,
        f"Check my {source}. Am I available tomorrow between 9 am and 10 am?",
        scope=(scope,),
    )
    assert [s["app"] for s in shows(events)] == [app]
    assert expected in said(events) and excluded not in said(events).lower()


def test_page_size_does_not_limit_the_comparison(model_server, thread, db):
    for i in range(40):
        add(str(i + 1), "early", f"{TODAY}T06:00", f"{TODAY}T06:45")
        reminder("07:00", day=TODAY)
    add("99", "long event", f"{TODAY}T08:00", f"{TODAY}T11:20")
    reminder("09:30", day=TODAY)
    reminder("09:11", day="2026-12-03")
    events = check(model_server, thread, db, "Am I free this morning from 9 to 10?")
    assert "8:00–11:20 AM" in said(events)
    assert "9:30 AM" in said(events) and "9:11 AM" not in said(events)


def test_no_unqualified_assurance_when_neither_source_has_items(
    model_server, thread, db
):
    events = check(model_server, thread, db, "Am I free from 14:00 to 14:45 tomorrow?")
    assert "No calendar events" in said(events)
    assert "No pending reminders" in said(events)
    assert "free" not in said(events).lower()


@pytest.mark.parametrize("source", ["list_events", "list_reminders"])
def test_failed_list_cannot_produce_an_all_clear(
    model_server, thread, db, monkeypatch, source
):
    run = registry.run

    def fail_one(name, args):
        if name == source:
            return ToolResult("Offline", failed=True)
        return run(name, args)

    monkeypatch.setattr(registry, "run", fail_one)
    events = check(model_server, thread, db, "Am I free tomorrow from 3 to 4 PM?")
    assert not all(event.data["ok"] for event in results(events))
    assert "couldn't verify" in said(events)


def test_failed_interval_read_cannot_issue_a_clearance(
    model_server, thread, db, monkeypatch
):
    def unavailable(*args):
        raise sqlite3.OperationalError("read failed")

    monkeypatch.setattr(reminders, "pending_times", unavailable)
    events = check(model_server, thread, db, "Am I free tomorrow from 3 to 4 PM?")
    assert len(results(events)) == 2 and all(e.data["ok"] for e in results(events))
    assert "couldn't verify" in said(events)


@pytest.mark.parametrize("scope", [(), ("list_events",), ("list_reminders",)])
def test_missing_permission_does_not_read_either_source(
    model_server, thread, db, scope
):
    events = check(
        model_server, thread, db, "Am I free tomorrow from 3 to 4 PM?", scope=scope
    )
    assert not results(events) and not shows(events)
    assert "access" in said(events)


@pytest.mark.parametrize(
    "window",
    [
        "from 5 pm to 6 pm",
        "next Tuesday from 10 to 11 AM",
        "on Friday from 10 to 11 AM",
        "on 2026-02-31 from 10 to 11 AM",
        "tomorrow from 8 to 9",
        "tomorrow from 11 PM to 1 AM",
        "tomorrow between 8:75 AM and 9:15 AM",
        "tomorrow from 0 pm to 2 pm",
        "tomorrow morning from 9 pm to 10 pm",
        "tomorrow this morning from 9 to 10",
        "tomorrow evening from 1 pm to 2 pm",
    ],
)
def test_unknown_or_inconsistent_window_asks_before_reading(
    model_server, thread, db, window
):
    events = check(model_server, thread, db, f"Am I free {window}?")
    assert not results(events)
    assert said(events).count("?") == 1


@pytest.mark.parametrize(
    "text",
    [
        "Is this app free tomorrow from 9 to 10 AM?",
        "Am I free tomorrow from 9 to 10 AM? If so, book it.",
        "Translate 'Am I free tomorrow from 9 to 10 AM?'",
        "Am I free from 10 to 11 AM or from 1 to 3 PM tomorrow?",
        "Am I free to send an email at 10 AM tomorrow?",
        "Check my calendar and reminders tomorrow.",
    ],
)
def test_other_intents_stay_with_the_normal_conversation(text):
    assert availability.plan(text, available=BOTH) is None
