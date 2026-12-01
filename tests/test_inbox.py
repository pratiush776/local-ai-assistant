"""The Inbox's reading of job threads (`jobs.inbox.items`) and the user's decision on
a write one waits on (`jobs.inbox.decide`), from the record alone.

Scripted model server, stubbed tools, a scratch database per test.
"""

import time
from types import SimpleNamespace

import httpx
import pytest
from fake_model_server import reply

from assistant.agent import engine
from assistant.conversations import record
from assistant.jobs import inbox, run_job, suggest
from assistant.jobs.briefs import morning_brief_job
from assistant.tools import registry
from assistant.tools.tool import ToolResult


@pytest.fixture
def db(tmp_path):
    return tmp_path / "app.db"


@pytest.fixture
def ran(monkeypatch):
    state = SimpleNamespace(calls=[], results={})

    def execute(name, args):
        state.calls.append((name, args))
        result = state.results.get(name, f"{name} ok")
        return result if isinstance(result, ToolResult) else ToolResult(result)

    monkeypatch.setattr(registry, "run", execute)
    return state


@pytest.fixture(autouse=True)
def _no_traces(monkeypatch):
    monkeypatch.setattr("assistant.jobs.runner.write_trace", lambda record: None)
    monkeypatch.setattr("assistant.jobs.runner.notify", lambda title, body: None)


HIKE = suggest.Proposal(what="Hiking with Mark", when="2024-05-18", evidence="Sat 18th")
EMAIL = {
    "id": "7",
    "subject": "Hike?",
    "body": "Sat 18th at 8",
    "sender": "mark@example.org",
    "read": False,
    "timestamp": "2024-05-15T08:00:00",
}


def suggestion(db) -> str:
    """A suggestion's job thread, waiting on its add_reminder."""
    return suggest._propose(EMAIL, HIKE, db)


def waiting_id(db, thread_id) -> str:
    return engine.pending_approval(thread_id, db_path=db)["request_id"]


def ended(db, thread_id, seconds=5.0) -> record.Entry:
    """The thread's latest turn's `cleared` note, once the turn has written it."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        last = record.entries(thread_id, db_path=db)[-1]
        if last.kind == "note" and last.payload["what"] == "cleared":
            return last
        time.sleep(0.02)
    raise AssertionError("the turn did not end")


def only(db) -> inbox.Item:
    [item] = inbox.items(db_path=db)
    return item


def test_a_suggestion_waiting_for_a_decision(db, ran):
    thread_id = suggestion(db)

    item = only(db)

    assert (item.thread_id, item.job_id) == (thread_id, suggest.SUGGEST_JOB_ID)
    assert item.title == "Reminder: Hiking with Mark"
    assert item.created_at and item.last_at
    assert item.waiting["name"] == "add_reminder"
    assert item.waiting["tainted"] is True
    assert item.decisions == []
    assert (item.answer, item.stopped) == ("", None)
    assert item.about == {
        "email_id": "7",
        "subject": "Hike?",
        "sender": "mark@example.org",
        "evidence": "Sat 18th",
    }


def test_decide_runs_the_write_once_and_the_turn_ends_without_the_caller(
    model_server, db, ran
):
    thread_id = suggestion(db)
    request_id = waiting_id(db, thread_id)
    model_server.script(reply("I added the reminder."))

    outcome = inbox.decide(thread_id, request_id, True, db_path=db)

    assert outcome == {
        "name": "add_reminder",
        "approved": True,
        "result": "add_reminder ok",
        "ok": True,
    }
    ended(db, thread_id)
    assert [name for name, _ in ran.calls] == ["get_email", "add_reminder"]
    [sent] = model_server.chats
    assert "tools" not in sent.json  # the job's empty scope holds after the decision
    with pytest.raises(engine.ApprovalError):
        inbox.decide(thread_id, request_id, True, db_path=db)
    assert [name for name, _ in ran.calls].count("add_reminder") == 1

    item = only(db)
    assert item.waiting is None
    assert item.decisions == [
        {
            "request_id": request_id,
            "name": "add_reminder",
            "args": {"text": "Hiking with Mark", "date": "2024-05-18"},
            "approved": True,
            "result": "add_reminder ok",
            "ok": True,
        }
    ]
    assert (item.answer, item.stopped) == ("I added the reminder.", None)


def test_a_decision_on_a_busy_thread_decides_nothing(db, ran):
    thread_id = suggestion(db)
    request_id = waiting_id(db, thread_id)
    held = engine._thread_lock(thread_id)  # another turn is running in the thread
    assert held.acquire(timeout=1)
    started = time.monotonic()
    try:
        outcome = inbox.decide(
            thread_id,
            request_id,
            True,
            settings=engine.Settings(turn_seconds=0.05),
            db_path=db,
        )
    finally:
        held.release()

    assert outcome == {"busy": True}
    assert time.monotonic() - started < 5  # it waited as long as its settings say
    assert [name for name, _ in ran.calls] == ["get_email"]  # the write did not run
    assert waiting_id(db, thread_id) == request_id  # and still waits


def test_a_write_that_failed_is_not_ok(model_server, db, ran):
    ran.results["add_reminder"] = ToolResult(
        "Error: the reminders store is locked", failed=True
    )
    thread_id = suggestion(db)
    model_server.script(reply("It failed."))

    outcome = inbox.decide(thread_id, waiting_id(db, thread_id), True, db_path=db)

    assert outcome["ok"] is False
    ended(db, thread_id)
    assert only(db).decisions[0]["ok"] is False


def test_a_declined_suggestion(model_server, db, ran):
    thread_id = suggestion(db)
    request_id = waiting_id(db, thread_id)
    model_server.script(reply("I left it."))

    outcome = inbox.decide(thread_id, request_id, False, db_path=db)

    assert outcome["approved"] is False
    assert outcome["result"] == engine.DECLINED.format(name="add_reminder")
    ended(db, thread_id)
    assert "add_reminder" not in [name for name, _ in ran.calls]
    [decision] = only(db).decisions
    assert decision["approved"] is False
    assert decision["result"] == engine.DECLINED.format(name="add_reminder")


def test_an_approved_write_with_no_result_recorded(db, ran):
    thread_id = suggestion(db)
    request_id = waiting_id(db, thread_id)
    # the decision was written, then the process stopped before the tool's result
    record.append_note(
        thread_id,
        request_id.split(":")[0],
        "approval_granted",
        {"request_id": request_id},
        db_path=db,
    )

    item = only(db)

    assert item.waiting is None
    [decision] = item.decisions
    assert decision["approved"] is True
    assert (decision["result"], decision["ok"]) == (None, None)


def test_a_job_whose_turn_stopped(model_server, db, ran):
    model_server.script(httpx.ConnectError("down"))
    run_job(morning_brief_job(), db_path=db)

    item = only(db)

    assert item.job_id == "morning-brief"
    assert item.stopped == "model_error"
    assert item.answer == engine.ENDINGS["model_error"]
    assert (item.waiting, item.decisions, item.about) == (None, [], {})


def test_items_lists_job_threads_only_newest_first(model_server, db, ran):
    model_server.script(reply("Brief."))
    first = suggestion(db)
    second = run_job(morning_brief_job(), db_path=db)
    list(engine.run_turn("a-chat", "hello", surface="gui", db_path=db))

    assert [i.thread_id for i in inbox.items(db_path=db)] == [second, first]
    assert [i.thread_id for i in inbox.items(limit=1, db_path=db)] == [second]
