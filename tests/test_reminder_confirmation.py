"""End-to-end reminder checks with scripted proposals and the real approval record."""

import pytest
from fake_model_server import final, reply, tool_call

from assistant import clock
from assistant.agent import engine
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
        "add_reminder", {"text": "Thaw the pie", "date": day, "time": "9 AM"}
    )


def test_the_day_on_the_card_is_the_day_saved_however_late_the_yes(db, model_server):
    log, conn = db
    events = propose(
        log,
        model_server,
        "Two days before Christmas this year, remind me at 9am to thaw the pie.",
        add("2026-12-23"),
    )
    ask = events[-1]
    assert ask.kind == "approval_request"
    assert ask.data["args"]["date"] == "2026-12-23"
    assert (
        ask.data["decision"]["rows"][1]["value"] == "Wednesday, December 23 at 9:00 AM"
    )
    assert conn.execute("SELECT count(*) FROM reminders").fetchone()[0] == 0
    with clock.pinned("2026-12-22"):
        pending = engine.pending_approval("test", db_path=log)
        assert pending["args"] == ask.data["args"]
        list(engine.resolve_approval("test", ask.data["request_id"], True, db_path=log))
    [saved] = conn.execute("SELECT text, date, time FROM reminders")
    assert tuple(saved) == ("Thaw the pie", "2026-12-23", "09:00")


def test_a_yes_after_the_time_on_the_card_has_passed_saves_nothing_and_says_so(
    db, model_server
):
    log, conn = db
    ask = propose(log, model_server, "Remind me to thaw the pie.", add("2026-12-15"))[
        -1
    ]
    model_server.script(reply("Nine has passed. When shall I say it instead?"))
    with clock.pinned("2026-12-15", "10:30"):
        events = list(
            engine.resolve_approval("test", ask.data["request_id"], True, db_path=log)
        )
    [result] = [e.data for e in events if e.kind == "tool_result"]
    assert not result["ok"]
    assert result["result"] == (
        "Tuesday, December 15 at 9:00 AM has passed: "
        "it is Tuesday, December 15 at 10:30 AM now."
    )
    assert conn.execute("SELECT count(*) FROM reminders").fetchone()[0] == 0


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
