"""The Inbox's reading of job threads (`jobs.inbox.items`) and the user's decision on
a write one waits on (`jobs.inbox.decide`), from the record alone.

Scripted model server, stubbed tools, a scratch database per test.
"""

import time
from types import SimpleNamespace

import httpx
import pytest
from fake_model_server import final, reply, tool_call

from assistant.agent import between_turns, engine
from assistant.conversations import people_harvest, record
from assistant.conversations import store as convstore
from assistant.jobs import inbox, run_job
from assistant.jobs.briefs import morning_brief_job
from assistant.people import store as people
from assistant.tools import registry, store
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


@pytest.fixture
def mark():
    """Mark's id, a curated person in a scratch People store: the write an ask waits on
    is checked against him, and its card names him."""
    with store.temporary_database():
        yield people.create_person("Mark")


@pytest.fixture(autouse=True)
def _no_traces(monkeypatch):
    monkeypatch.setattr("assistant.jobs.runner.write_trace", lambda record: None)
    monkeypatch.setattr("assistant.jobs.runner.notify", lambda title, body: None)


NOTE = "Mark is leading the hike"
EVIDENCE = "Mark is leading the hike on Saturday"


def ask(db, person_id) -> str:
    """A People harvest ask's job thread, opened the way the harvest opens one, waiting
    on its update_person."""
    return people_harvest._open_ask_thread(
        "src-1",
        "Mark",
        NOTE,
        person_id,
        evidence=EVIDENCE,
        tainted=False,
        db_path=db,
    )


def read_then_write(db) -> str:
    """A job thread whose first step reads an email (a stranger's text), then waits on
    the add_reminder it proposes."""
    thread_id = convstore.create_thread(
        title="Reminder: Hiking with Mark", job_id="a-job", db_path=db
    )
    for _ in engine.run_turn(
        thread_id,
        "Read the email, then propose a reminder.",
        surface="job:a-job",
        settings=engine.Settings(tools=(), lane="background"),
        requests=[
            {"name": "read_email", "arguments": {"number": 1}},
            {
                "name": "add_reminder",
                "arguments": {"text": "Hiking with Mark", "date": "2024-05-18"},
            },
        ],
        db_path=db,
    ):
        pass
    return thread_id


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


def test_an_ask_waiting_for_a_decision(db, ran, mark):
    thread_id = ask(db, mark)

    item = only(db)

    assert (item.thread_id, item.job_id) == (thread_id, people_harvest.HARVEST_JOB_ID)
    assert item.title == "A note about Mark"
    assert item.created_at and item.last_at
    assert item.waiting["name"] == "update_person"
    assert item.waiting["tainted"] is False  # nothing was read before the write
    assert item.decisions == []
    assert (item.answer, item.stopped) == ("", None)
    assert item.about == {
        "source_thread": "src-1",
        "subject": "Mark",
        "note": NOTE,
        "evidence": EVIDENCE,
        "tainted": False,
    }
    assert ran.calls == []


def test_a_job_that_read_a_strangers_text_before_its_write(db, ran):
    thread_id = read_then_write(db)

    item = only(db)

    assert (item.thread_id, item.job_id) == (thread_id, "a-job")
    assert item.waiting["name"] == "add_reminder"
    assert item.waiting["tainted"] is True
    assert item.about == {}  # the thread holds no origin note
    assert [name for name, _ in ran.calls] == ["read_email"]


def test_decide_runs_the_write_once_and_the_turn_ends_without_the_caller(
    model_server, db, ran, mark
):
    thread_id = ask(db, mark)
    request_id = waiting_id(db, thread_id)

    outcome = inbox.decide(thread_id, request_id, True, db_path=db)

    assert outcome == {
        "name": "update_person",
        "approved": True,
        "result": "update_person ok",
        "ok": True,
    }
    ended(db, thread_id)
    assert ran.calls == [("update_person", {"person_id": mark, "note": NOTE})]
    assert model_server.chats == []  # the card was the confirmation: no model call
    with pytest.raises(engine.ApprovalError):
        inbox.decide(thread_id, request_id, True, db_path=db)
    assert [name for name, _ in ran.calls].count("update_person") == 1

    item = only(db)
    assert item.waiting is None
    assert item.decisions == [
        {
            "request_id": request_id,
            "name": "update_person",
            "args": {"person_id": mark, "note": NOTE},
            "approved": True,
            "result": "update_person ok",
            "ok": True,
        }
    ]
    # the receipt alone: the turn showed no text after the card
    assert (item.answer, item.stopped) == ("", None)


def test_a_decision_on_a_busy_thread_decides_nothing(db, ran, mark):
    thread_id = ask(db, mark)
    request_id = waiting_id(db, thread_id)
    held = between_turns.thread_lock(thread_id)  # another turn is running in the thread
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
    assert ran.calls == []  # the write did not run
    assert waiting_id(db, thread_id) == request_id  # and still waits


def test_a_write_that_failed_is_not_ok_and_the_jobs_scope_holds_after_it(
    model_server, db, ran, mark
):
    ran.results["update_person"] = ToolResult(
        "Error: the people store is locked", failed=True
    )
    thread_id = ask(db, mark)
    model_server.script(
        final(tool_calls=[tool_call("list_reminders", {})]), reply("It failed.")
    )

    outcome = inbox.decide(thread_id, waiting_id(db, thread_id), True, db_path=db)

    assert outcome["ok"] is False
    ended(db, thread_id)
    assert only(db).decisions[0]["ok"] is False
    # the job's empty scope holds after the decision: the model asked, nothing ran
    assert [name for name, _ in ran.calls] == ["update_person"]
    assert only(db).answer == "It failed."


def test_a_declined_ask(model_server, db, ran, mark):
    thread_id = ask(db, mark)
    request_id = waiting_id(db, thread_id)
    model_server.script(reply("I left it."))

    outcome = inbox.decide(thread_id, request_id, False, db_path=db)

    assert outcome["approved"] is False
    assert outcome["result"] == engine.DECLINED.format(name="update_person")
    ended(db, thread_id)
    assert "update_person" not in [name for name, _ in ran.calls]
    [decision] = only(db).decisions
    assert decision["approved"] is False
    assert decision["result"] == engine.DECLINED.format(name="update_person")


def test_an_approved_write_with_no_result_recorded(db, ran, mark):
    thread_id = ask(db, mark)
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


def test_items_lists_job_threads_only_newest_first(model_server, db, ran, mark):
    model_server.script(reply("Brief."))
    first = ask(db, mark)
    second = run_job(morning_brief_job(), db_path=db)
    list(engine.run_turn("a-chat", "hello", surface="gui", db_path=db))

    assert [i.thread_id for i in inbox.items(db_path=db)] == [second, first]
    assert [i.thread_id for i in inbox.items(limit=1, db_path=db)] == [second]
