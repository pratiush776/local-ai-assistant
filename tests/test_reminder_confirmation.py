"""End-to-end reminder checks with scripted proposals and the real approval record."""

import pytest
from fake_model_server import final, piece, reply, tool_call

from assistant import clock
from assistant.agent import engine
from assistant.conversations import record
from assistant.tools import store


@pytest.fixture
def db(tmp_path):
    with clock.pinned("2026-12-14"), store.temporary_database() as conn:
        yield tmp_path / "turns.db", conn


def propose(db, model_server, text, *calls):
    model_server.script(final(tool_calls=list(calls)), reply("Done."))
    return list(engine.run_turn("test", text, surface="gui", db_path=db))


def add(day):
    return tool_call(
        "add_reminder", {"text": "Thaw the pie", "date": day, "time": "09:00"}
    )


@pytest.mark.parametrize("day", ["24", "12", "22", "25", "19", "23"])
def test_offset_is_resolved_before_preview_and_frozen_through_approval(
    db, model_server, day
):
    log, conn = db
    events = propose(
        log,
        model_server,
        "Two days before Christmas this year, remind me at 9am to thaw the pie.",
        add(f"2026-12-{day}"),
    )
    ask = events[-1]
    assert ask.kind == "approval_request"
    assert ask.data["args"]["date"] == "2026-12-23"
    assert (
        ask.data["decision"]["rows"][1]["value"] == "Wednesday, December 23 at 9:00 AM"
    )
    assert conn.execute("SELECT count(*) FROM reminders").fetchone()[0] == 0
    with clock.pinned("2027-01-01"):
        pending = engine.pending_approval("test", db_path=log)
        assert pending["args"] == ask.data["args"]
        list(engine.resolve_approval("test", ask.data["request_id"], True, db_path=log))
    [saved] = conn.execute("SELECT text, date, time FROM reminders")
    assert tuple(saved) == ("Thaw the pie", "2026-12-23", "09:00")


@pytest.mark.parametrize(
    ("message", "call"),
    [
        (
            "Please remove only the Tuesday reminder to return library books. Leave Friday alone.",
            tool_call("update_reminder", {"reminder_id": 1, "done": True}),
        ),
        (
            "Delete the Tuesday reminder to return library books.",
            tool_call("delete_reminder", {"reminder_id": 2}),
        ),
        (
            "Mark the Tuesday reminder as done.",
            tool_call("delete_reminder", {"reminder_id": 1}),
        ),
        ("Remind me two days before Christmas to pack.", add("2026-12-20")),
        (
            "Just check, leave everything as it is.",
            tool_call("delete_reminder", {"reminder_id": 1}),
        ),
    ],
)
def test_conflict_asks_once_stops_queued_changes_and_leaves_no_approvable_card(
    db, model_server, message, call
):
    log, conn = db
    conn.executemany(
        "INSERT INTO reminders (text, date) VALUES ('Return library books', ?)",
        [("2026-12-15",), ("2026-12-18",)],
    )
    events = propose(
        log,
        model_server,
        message,
        call,
        tool_call("delete_reminder", {"reminder_id": 2}),
    )
    assert events[-1].kind == "done"
    assert events[-1].text.count("?") == 1
    assert not any(e.kind in ("approval_request", "changed") for e in events)
    assert not engine.pending_approval("test", db_path=log)
    assert not record.unanswered_requests("test", db_path=log)
    assert len(model_server.chats) == 1
    assert [r["done"] for r in conn.execute("SELECT done FROM reminders")] == [0, 0]


def test_confirmed_delete_only_removes_the_requested_row(db, model_server):
    log, conn = db
    conn.executemany(
        "INSERT INTO reminders (text, date) VALUES ('Return library books', ?)",
        [("2026-12-15",), ("2026-12-18",)],
    )
    events = propose(
        log,
        model_server,
        "Please remove only the Tuesday reminder to return library books. Leave Friday alone.",
        tool_call("delete_reminder", {"reminder_id": 1}),
    )
    ask = events[-1]
    assert (ask.kind, ask.text) == ("approval_request", "delete_reminder")
    list(engine.resolve_approval("test", ask.data["request_id"], True, db_path=log))
    assert [tuple(r) for r in conn.execute("SELECT id, date, done FROM reminders")] == [
        (2, "2026-12-18", 0)
    ]


@pytest.mark.parametrize("lead", ["Should I mark it complete?", "I marked it done."])
def test_a_conflicting_proposal_cannot_speak_or_record_a_second_question(
    db, model_server, lead
):
    log, conn = db
    conn.execute("INSERT INTO reminders (text, date) VALUES ('Call Mom', '2026-12-15')")
    model_server.script(
        piece(lead)
        + final(
            tool_calls=[tool_call("update_reminder", {"reminder_id": 1, "done": True})]
        )
    )
    events = list(
        engine.run_turn(
            "test", "Delete the reminder to call Mom.", surface="gui", db_path=log
        )
    )
    heard = "".join(e.text for e in events if e.kind == "delta")
    assert lead not in heard
    assert heard == events[-1].text
    assert heard.count("?") == 1
    assert [
        m.content for m in record.messages("test", db_path=log) if m.role == "assistant"
    ] == [heard]


@pytest.mark.parametrize(
    ("message", "call"),
    [
        (
            "Remind me to call Mom tomorrow.",
            tool_call("delete_reminder", {"reminder_id": 1}),
        ),
        ("Don't remind me tomorrow.", add("2026-12-15")),
        (
            "Mark the Tuesday reminder as done.",
            tool_call(
                "update_reminder",
                {"reminder_id": 1, "done": True, "text": "Something else"},
            ),
        ),
        (
            "Delete the reminder #2.",
            tool_call("update_reminder", {"reminder_id": 1, "done": True}),
        ),
        (
            "Delete the reminder called Water plants.",
            tool_call("delete_reminder", {"reminder_id": 1}),
        ),
        (
            "Remind me to call 2 days before Christmas 2026 and three days before Halloween 2027.",
            add("2026-12-16"),
        ),
    ],
)
def test_uncertain_action_and_date_never_show_an_approval(
    db, model_server, message, call
):
    log, conn = db
    conn.execute(
        "INSERT INTO reminders (text, date) VALUES ('Go shopping', '2026-12-15')"
    )
    events = propose(log, model_server, message, call)
    assert events[-1].kind == "done" and events[-1].text.count("?") == 1
    assert not engine.pending_approval("test", db_path=log)


def test_weekday_alone_must_distinguish_the_requested_reminder(db, model_server):
    log, conn = db
    conn.executemany(
        "INSERT INTO reminders (text, date) VALUES (?, '2026-12-15')",
        [("Call Mom",), ("Water plants",)],
    )
    events = propose(
        log,
        model_server,
        "Delete the Tuesday reminder.",
        tool_call("delete_reminder", {"reminder_id": 1}),
    )
    assert events[-1].kind == "done" and events[-1].text.count("?") == 1
    assert "Which reminder" in events[-1].text
    assert not engine.pending_approval("test", db_path=log)
    assert conn.execute("SELECT count(*) FROM reminders").fetchone()[0] == 2
