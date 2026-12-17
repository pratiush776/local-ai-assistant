"""Reminder deletion needs the correct operation and a verified target."""

import pytest
import test_reminder_confirmation
from fake_model_server import final, piece, reply, tool_call

from assistant.agent import engine

db = test_reminder_confirmation.db
DELETE = "Delete the Friday reminder to renew the locker."


@pytest.fixture
def listed(db):
    log, conn = db
    # List positions are determined by date, intentionally different from ids.
    conn.executemany(
        "INSERT INTO reminders (text, date) VALUES ('Renew the locker', ?)",
        [("2026-12-18",), ("2026-12-16",)],
    )
    return log, conn


def mistaken_completion(log, server, text, args, *, scope=None, extra=()):
    server.script(
        final(tool_calls=[tool_call("list_reminders", {})]),
        piece("I marked it as done.")
        + final(tool_calls=[tool_call("update_reminder", args), *extra]),
        reply("Done."),
    )
    return list(
        engine.run_turn(
            "test",
            text,
            surface="gui",
            db_path=log,
            settings=engine.Settings(tools=scope),
        )
    )


def rows(conn):
    return [
        tuple(r)
        for r in conn.execute("SELECT id, date, done FROM reminders ORDER BY id")
    ]


BOTH = [(1, "2026-12-18", 0), (2, "2026-12-16", 0)]


@pytest.mark.parametrize(
    "text,selector,approved",
    [
        (DELETE, {"number": 2}, True),
        (
            "Could you please remove Friday’s reminder to renew the locker?",
            {"reminder_id": 1},
            False,
        ),
    ],
)
def test_corrected_deletion_still_waits_for_the_user(
    listed, model_server, text, selector, approved
):
    log, conn = listed
    events = mistaken_completion(log, model_server, text, {**selector, "done": True})
    ask = events[-1]
    assert (ask.kind, ask.text) == ("approval_request", "delete_reminder")
    assert ask.data["args"] == selector
    assert ask.data["decision"]["refs"] == [{"kind": "reminder", "id": "1"}]
    assert "Friday" in ask.data["decision"]["rows"][1]["value"]
    assert "marked" not in "".join(e.text for e in events if e.kind == "delta")
    assert rows(conn) == BOTH
    list(engine.resolve_approval("test", ask.data["request_id"], approved, db_path=log))
    assert rows(conn) == (BOTH[1:] if approved else BOTH)


def test_newer_version_cannot_be_deleted_by_an_old_corrected_card(listed, model_server):
    log, conn = listed
    events = mistaken_completion(log, model_server, DELETE, {"number": 2, "done": True})
    ask = events[-1]
    assert ask.kind == "approval_request"
    conn.execute("UPDATE reminders SET text = 'A different task' WHERE id = 1")
    list(engine.resolve_approval("test", ask.data["request_id"], True, db_path=log))
    assert rows(conn) == BOTH


@pytest.mark.parametrize(
    "message,args",
    [
        (DELETE, {"number": 1}),
        (DELETE, {"number": 2, "reminder_id": 2}),
        (DELETE, {"number": 2, "note": "A different note"}),
        ("Don't delete the Friday reminder to renew the locker.", {"number": 2}),
        ("Delete the Friday reminder to renew the pass.", {"number": 2}),
        ("Delete the reminder to renew the locker.", {"number": 2}),
        ("Delete the Friday reminder to renew the locker. Just check.", {"number": 2}),
    ],
)
def test_conflict_still_asks_one_question(listed, model_server, message, args):
    log, conn = listed
    events = mistaken_completion(log, model_server, message, {**args, "done": True})
    assert events[-1].kind == "done" and events[-1].text.count("?") == 1
    assert not engine.pending_approval("test", db_path=log)
    assert rows(conn) == BOTH


def test_another_matching_friday_even_outside_the_list_blocks_the_proposal(
    listed, model_server
):
    log, conn = listed
    conn.execute(
        "INSERT INTO reminders (text, date, done) VALUES ('Renew the locker', '2026-12-25', 1)"
    )
    events = mistaken_completion(log, model_server, DELETE, {"number": 2, "done": True})
    assert events[-1].kind == "done" and events[-1].text.count("?") == 1
    assert "Which reminder" in events[-1].text
    assert rows(conn) == BOTH + [(3, "2026-12-25", 1)]


@pytest.mark.parametrize(
    "scope,extra",
    [
        (("list_reminders", "update_reminder"), ()),
        (None, (tool_call("delete_reminder", {"number": 1}),)),
    ],
)
def test_cannot_change_a_bundled_or_out_of_scope_request(
    listed, model_server, scope, extra
):
    log, conn = listed
    events = mistaken_completion(
        log, model_server, DELETE, {"number": 2, "done": True}, scope=scope, extra=extra
    )
    assert events[-1].kind == "done" and events[-1].text.count("?") == 1
    assert not engine.pending_approval("test", db_path=log)
    assert rows(conn) == BOTH


@pytest.fixture
def afternoon(db):
    log, conn = db
    conn.executemany(
        "INSERT INTO reminders (text, date, time) VALUES (?, '2026-12-15', ?)",
        [("Call Lee", "13:00"), ("Collect books", "15:00")],
    )
    return log, conn


@pytest.mark.parametrize(
    "message",
    [
        "Can you remove my afternoon reminder tomorrow?",
        "Delete my reminder tomorrow afternoon.",
        "Cancel tomorrow's afternoon reminder.",
        "Please delete this afternoon's reminder.",
        "Remove tomorrow’s reminder to call Lee.",
        "Delete the morning reminder.",
        "Delete the reminder in the morning.",
        "Remove the reminder for tomorrow.",
    ],
)
def test_unverified_relative_time_needs_a_target_before_approval(
    afternoon, model_server, message
):
    log, conn = afternoon
    events = test_reminder_confirmation.propose(
        log, model_server, message, tool_call("delete_reminder", {"reminder_id": 1})
    )
    assert events[-1].kind == "done"
    assert "Which reminder" in events[-1].text and events[-1].text.count("?") == 1
    assert not any(e.kind in ("approval_request", "changed") for e in events)
    assert not engine.pending_approval("test", db_path=log)
    assert rows(conn) == [(1, "2026-12-15", 0), (2, "2026-12-15", 0)]


@pytest.mark.parametrize(
    "message,title,tool,args",
    [
        (
            "Remove my reminder's note about tomorrow afternoon.",
            "Pick up coffee",
            "update_reminder",
            {"note": ""},
        ),
        (
            "Delete the reminder to pick up coffee.",
            "Pick up coffee",
            "delete_reminder",
            {},
        ),
        (
            "Delete the reminder to check tomorrow's forecast.",
            "Check tomorrow's forecast",
            "delete_reminder",
            {},
        ),
        (
            "Delete the Tuesday reminder called Afternoon walk.",
            "Afternoon walk",
            "delete_reminder",
            {},
        ),
    ],
)
def test_relative_words_in_titles_or_note_edits_are_not_time_constraints(
    db, model_server, message, title, tool, args
):
    log, conn = db
    conn.execute(
        "INSERT INTO reminders (text, date, note) VALUES (?, '2026-12-15', 'A note')",
        (title,),
    )
    events = test_reminder_confirmation.propose(
        log, model_server, message, tool_call(tool, {"reminder_id": 1, **args})
    )
    assert (events[-1].kind, events[-1].text) == ("approval_request", tool)


def test_unsupported_suggestion_after_listing_asks_once_instead(
    afternoon, model_server
):
    log, conn = afternoon
    model_server.script(
        final(tool_calls=[tool_call("list_reminders", {})]),
        reply("Would you like me to delete Call Lee?"),
    )
    events = list(
        engine.run_turn(
            "test",
            "Can you remove my afternoon reminder tomorrow?",
            surface="gui",
            db_path=log,
        )
    )
    heard = "".join(e.text for e in events if e.kind == "delta")
    assert "Which reminder" in heard and heard.count("?") == 1
    assert len(model_server.chats) == 1
    assert "Call Lee" not in heard
    assert not engine.pending_approval("test", db_path=log)
    assert rows(conn) == [(1, "2026-12-15", 0), (2, "2026-12-15", 0)]


@pytest.mark.parametrize("args", [{"date": "unknown day"}, {"date": "2027-02-01"}])
def test_no_suggestion_override_for_failed_or_empty_list(listed, model_server, args):
    log, _ = listed
    model_server.script(
        final(tool_calls=[tool_call("list_reminders", args)]),
        reply("I couldn't find those reminders. Is the date correct?"),
    )
    events = list(
        engine.run_turn(
            "test", "Delete tomorrow's reminder.", surface="gui", db_path=log
        )
    )
    assert "Which reminder" not in events[-1].text
    assert len(model_server.chats) == 2
