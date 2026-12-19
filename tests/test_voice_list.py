"""Exact voice requests against real local list tools and synthetic rows."""

import pytest
import test_calendar_view
from fake_model_server import reply
from test_calendar_view import TODAY, TOMORROW, add, results, said, shows, turn

from assistant import voice, volatile
from assistant.agent import engine, voice_list
from assistant.conversations import record
from assistant.conversations import store as conversations
from assistant.today.chat_context import Selection
from assistant.tools import registry, store
from assistant.tools.tool import ToolResult

calendar = test_calendar_view.calendar
db = test_calendar_view.db
thread = test_calendar_view.thread
VOICE = engine.Settings(reply_hint=voice.speech_instruction())


def reminder(text, day=TODAY, at=None, done=False):
    with store.connect() as conn:
        conn.execute(
            "INSERT INTO reminders(text,date,time,done,note) VALUES(?,?,?,?,?)",
            (text, day, at, done, "Private note"),
        )


def direct(thread, db, question, name, day, monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("A direct answer must skip list classification")

    monkeypatch.setattr(engine, "show_or_question", unexpected)
    events = turn(thread, db, question, settings=VOICE)
    assert [e.kind for e in events] == [
        "tool_call",
        "tool_result",
        "show",
        "delta",
        "done",
    ]
    assert events[0].text == name and events[0].data["args"] == {"date": day}
    assert results(events)[0].data["ok"]
    assert shows(events)[0]["app"] == (
        "calendar" if name == "list_events" else "reminders"
    )
    assert (
        said(events)
        == events[-1].text
        == record.messages(thread, db_path=db)[-1].content
    )
    assert "Private note" not in said(events)
    return said(events)


@pytest.mark.parametrize(
    "question,tool,day,expected",
    [
        (
            "What is on my calendar tomorrow?",
            "list_events",
            TOMORROW,
            "No calendar events start tomorrow.",
        ),
        (
            "WHAT’S on my CALENDAR today.",
            "list_events",
            TODAY,
            "No calendar events start today.",
        ),
        (
            "What reminders do I have today?",
            "list_reminders",
            TODAY,
            "No pending reminders are due today.",
        ),
        (
            "What reminders do I have for tomorrow?",
            "list_reminders",
            TOMORROW,
            "No pending reminders are due tomorrow.",
        ),
    ],
)
def test_empty_lists_stay_visible_and_only_report_their_source(
    thread, db, question, tool, day, expected, monkeypatch
):
    assert direct(thread, db, question, tool, day, monkeypatch) == expected


@pytest.mark.parametrize(
    "question,tool,day",
    [
        ("Do I have any calendar events today?", "list_events", TODAY),
        ("Do I have any calendar events for tomorrow?", "list_events", TOMORROW),
        ("Do I have any reminders for today?", "list_reminders", TODAY),
        ("Do I have any reminders tomorrow?", "list_reminders", TOMORROW),
        ("What’s on my calendar for tomorrow?", "list_events", TOMORROW),
        ("Show me my reminders for tomorrow.", "list_reminders", TOMORROW),
        ("What are my reminders for today?", "list_reminders", TODAY),
        ("Please show me my calendar today.", "list_events", TODAY),
    ],
)
def test_precise_phrasings_read_one_list(thread, db, monkeypatch, question, tool, day):
    reminder("Laundry", day)
    add("1", "Practice", f"{day}T09:00", f"{day}T09:30")
    line = direct(thread, db, question, tool, day, monkeypatch)
    if tool == "list_events":
        assert "Practice" in line and "Laundry" not in line
    else:
        assert "Laundry" in line and "Practice" not in line


def test_calendar_keeps_both_occurrences_in_order(thread, db, monkeypatch):
    add("2", "Practice", f"{TOMORROW}T14:00", f"{TOMORROW}T15:00")
    add("1", "Practice", f"{TOMORROW}T09:00", f"{TOMORROW}T09:30")
    add("3", "Earlier", f"{TODAY}T09:00", f"{TODAY}T09:30")
    line = direct(
        thread,
        db,
        "What's on my calendar tomorrow?",
        "list_events",
        TOMORROW,
        monkeypatch,
    )
    assert (
        line
        == "Tomorrow, you have “Practice” from 9:00–9:30 AM and “Practice” from 2:00–3:00 PM."
    )


def test_due_today_is_distinct_from_overdue_and_done(thread, db, monkeypatch):
    reminder("Overnight", "2026-12-02", "09:20")
    reminder("Complete", done=True)
    reminder("Undated", day=None)
    reminder("Call Sam", at="17:15")
    reminder("Buy milk")
    reminder("Later", TOMORROW)
    line = direct(
        thread,
        db,
        "What reminders do I have today?",
        "list_reminders",
        TODAY,
        monkeypatch,
    )
    assert "“Overnight” is overdue." in line
    assert "“Buy milk” with no set time" in line and "“Call Sam” at 5:15 PM" in line
    assert all(item not in line for item in ("Complete", "Later", "Undated"))


def test_overdue_is_not_counted_as_due_today(thread, db, monkeypatch):
    reminder("Read", "2026-12-03")
    line = direct(
        thread,
        db,
        "What reminders do I have today?",
        "list_reminders",
        TODAY,
        monkeypatch,
    )
    assert line == "No pending reminders are due today. “Read” is overdue."


@pytest.mark.parametrize(
    "question",
    [
        "What's on my calendar tomorrow morning?",
        "What's on my calendar today and tomorrow?",
        "What’s on my calendar today? Then cancel it.",
        "What reminders do I have today? No tools.",
        "What do I have tomorrow?",
        "What reminders do I have?",
        "What is on my agenda today?",
        "What's on my schedule today?",
        "Show me my reminders for tomorrow and my calendar.",
        "Do I have any reminders for Friday?",
        "What reminders are overdue?",
        "Do I have any calendar events today after lunch?",
        "Repeat: What's on my calendar today?",
        "What did I say about my calendar today?",
    ],
)
def test_other_messages_keep_normal_routing(question):
    assert voice_list.plan(question, None) is None


@pytest.mark.parametrize(
    "mode", ["typed", "restricted", "private", "onboarding", "selection"]
)
def test_normal_routing_is_preserved(thread, db, model_server, mode):
    settings = VOICE
    selected = None
    if mode == "selection":
        selected = Selection(app="today", view="0" * 64, kind="opening", indices=[])
    if mode == "typed":
        settings = engine.Settings()
    if mode == "restricted":
        settings = engine.Settings(
            reply_hint=voice.speech_instruction(), tools=("list_events",)
        )
    if mode == "onboarding":
        thread = conversations.create_thread(db_path=db, meeting=True)
        settings = engine.Settings(reply_hint=voice.speech_instruction(), personal=True)
    token = volatile.current.set(
        volatile.Privacy(db.parent) if mode == "private" else None
    )
    try:
        model_server.script(reply("Normal route."))
        events = turn(
            thread,
            db,
            "What reminders do I have tomorrow?",
            settings=settings,
            screen=selected,
        )
        assert said(events) == "Normal route."
        assert not results(events)
    finally:
        volatile.current.reset(token)


@pytest.mark.parametrize(
    "case", ["invitation", "quoted", "markup", "busy", "overnight", "stale"]
)
def test_complex_or_untrusted_lists_go_back_to_the_model(
    thread, db, monkeypatch, model_server, case
):
    title = "Practice <laugh>" if case == "markup" else "Practice"
    for i in range(5 if case == "busy" else 1):
        end = TOMORROW if case == "overnight" else TODAY
        add(str(i), title, f"{TODAY}T09:00", f"{end}T10:00")
    with store.connect() as conn:
        if case == "invitation":
            conn.execute("UPDATE events SET organizer='guest@example.com'")
        if case == "quoted":
            conn.execute("UPDATE events SET quotes=1")
    if case == "stale":
        run = registry.run

        def changed(name, args):
            result = run(name, args)
            with store.connect() as conn:
                conn.execute("UPDATE events SET title='Rescheduled'")
            return result

        monkeypatch.setattr(registry, "run", changed)
    monkeypatch.setattr(engine, "show_or_question", lambda *args, **kwargs: "question")
    model_server.script(reply("Model summary."))
    events = turn(thread, db, "What's on my calendar today?", settings=VOICE)
    assert said(events) == "Model summary."
    assert len(shows(events)) == 1
    assert results(events)[0].data["untrusted"] == (case in {"invitation", "quoted"})
    assert len(model_server.chats) == 1


def test_failed_tool_never_reads_empty(thread, db, monkeypatch):
    monkeypatch.setattr(
        registry, "run", lambda *args: ToolResult("Unavailable", failed=True)
    )
    events = turn(thread, db, "What reminders do I have tomorrow?", settings=VOICE)
    assert said(events) == voice_list.FAILED
    assert not shows(events) and not results(events)[0].data["ok"]
