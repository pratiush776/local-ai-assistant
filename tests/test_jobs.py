"""9.1: run_job runs headless, queues the FIRST proposed write, always traces.

Scripted model + spies, so these are deterministic and never touch Ollama or the
real app DB. The store round-trip uses an isolated tmp_path DB.
"""

from datetime import UTC, datetime, timedelta

from assistant import agent
from assistant.jobs import Job, run_job, runner
from assistant.jobs.briefs import BRIEF_PROMPT, BRIEF_TOOLS
from assistant.jobs.pending import (
    claim_pending,
    get_pending,
    list_orphaned,
    list_pending,
    queue_pending,
    recover_pending_actions,
    resolve_pending,
)

# A scripted assistant turn asking to run the write tool `add_reminder`.
WRITE_CALL = {
    "role": "assistant",
    "content": "",
    "tool_calls": [
        {
            "function": {
                "name": "add_reminder",
                "arguments": {"text": "x", "date": "2024-05-16"},
            }
        }
    ],
}
# A scripted final turn (no tool_calls) -> the job ends with no write.
FINAL = {"role": "assistant", "content": "Here is your brief.", "tool_calls": None}

# A scripted read-tool call (counts as "gathered").
READ_CALL = {
    "role": "assistant",
    "content": "",
    "tool_calls": [{"function": {"name": "list_reminders", "arguments": {}}}],
}


def _scripted_chat(script):
    responses = list(script)

    def fake_chat(messages, tool_schemas, think=False, **_):
        msg = responses.pop(0)
        yield from ()  # streaming _chat contract: a scripted reply streams no deltas
        return msg

    return fake_chat


def _spy_queue(calls):
    def fake(job_id, title, prompt, name, args, state, tainted, trace_id):
        calls.append(
            {
                "job_id": job_id,
                "title": title,
                "prompt": prompt,
                "name": name,
                "args": args,
                "state": state,
                "tainted": tainted,
                "trace_id": trace_id,
            }
        )
        return 42

    return fake


def test_run_job_queues_the_first_write(monkeypatch):
    monkeypatch.setattr(agent.loop, "_chat", _scripted_chat([WRITE_CALL]))
    monkeypatch.setattr(
        runner, "record_turn", lambda prompt, events: {"turn_id": "t-test"}
    )
    monkeypatch.setattr(runner, "write_trace", lambda record: None)
    calls = []
    monkeypatch.setattr(runner, "queue_pending", _spy_queue(calls))

    pid = run_job(Job(id="brief", title="Morning brief", prompt="remind me to do x"))

    assert pid == 42  # returned the queued row's id
    assert len(calls) == 1
    c = calls[0]
    assert (c["job_id"], c["title"], c["prompt"]) == (
        "brief",
        "Morning brief",
        "remind me to do x",
    )
    assert c["name"] == "add_reminder"
    assert c["args"] == {"text": "x", "date": "2024-05-16"}
    assert c["tainted"] is False
    assert c["trace_id"] == "t-test"
    assert c["state"]  # the resumable messages were carried through


def test_run_job_returns_none_when_no_write(monkeypatch):
    monkeypatch.setattr(agent.loop, "_chat", _scripted_chat([FINAL]))
    monkeypatch.setattr(
        runner, "record_turn", lambda prompt, events: {"turn_id": "t-test"}
    )
    monkeypatch.setattr(runner, "write_trace", lambda record: None)
    calls = []
    monkeypatch.setattr(runner, "queue_pending", _spy_queue(calls))

    pid = run_job(Job(id="brief", title="Morning brief", prompt="just chat"))

    assert pid is None  # nothing proposed -> nothing queued
    assert calls == []


def test_pending_store_roundtrip(tmp_path):
    db = tmp_path / "assistant.db"
    row_id = queue_pending(
        "brief",
        "Morning brief",
        "remind me",
        "add_reminder",
        {"text": "x", "date": "2024-05-16"},
        [{"role": "user", "content": "hi"}],
        False,
        "trace-abc",
        path=db,
    )
    pending = list_pending(path=db)
    assert len(pending) == 1
    assert pending[0].title == "Morning brief"
    assert pending[0].args == {"text": "x", "date": "2024-05-16"}
    assert pending[0].status == "pending"
    assert get_pending(row_id, path=db).trace_id == "trace-abc"

    assert resolve_pending(row_id, True, path=db) is True
    assert list_pending(path=db) == []  # resolved items leave the queue
    assert resolve_pending(row_id, True, path=db) is False  # can't resolve twice


def _queue_one(db):
    """Queue a single pending write and return its row id."""
    return queue_pending(
        "brief",
        "Morning brief",
        "remind me",
        "add_reminder",
        {"text": "x", "date": "2024-05-16"},
        [{"role": "user", "content": "hi"}],
        False,
        "trace-abc",
        path=db,
    )


def test_claim_pending_wins_once_then_blocks(tmp_path):
    # The claim is the execute gate: exactly one approve may run the write.
    db = tmp_path / "assistant.db"
    row_id = _queue_one(db)

    assert claim_pending(row_id, path=db) is True  # first approve wins the claim
    assert claim_pending(row_id, path=db) is False  # second sees 'executing' -> blocked
    assert get_pending(row_id, path=db).status == "executing"
    # A claimed-but-not-finalised row is NOT offered for approval again -> a crash
    # after the write can't be re-approved into a second (double) write.
    assert list_pending(path=db) == []


def test_claimed_row_is_finalised_by_resolve(tmp_path):
    # The normal path: claim (pending->executing), run the write, resolve->approved.
    db = tmp_path / "assistant.db"
    row_id = _queue_one(db)
    assert claim_pending(row_id, path=db) is True
    assert resolve_pending(row_id, True, path=db) is True  # executing -> approved
    assert get_pending(row_id, path=db).status == "approved"
    assert resolve_pending(row_id, True, path=db) is False  # can't finalise twice


def test_deny_drops_a_pending_row_without_claiming(tmp_path):
    # Deny finalises straight from 'pending' (nothing ran), no claim needed.
    db = tmp_path / "assistant.db"
    row_id = _queue_one(db)
    assert resolve_pending(row_id, False, path=db) is True  # pending -> denied
    assert get_pending(row_id, path=db).status == "denied"
    assert list_pending(path=db) == []


# ---- C10: recover approval-writes orphaned by a crash (stuck 'executing') ----


def test_recovery_flags_a_stale_executing_row_for_review(tmp_path):
    # A crash after claim (status='executing') but before resolve leaves the row stuck
    # and INVISIBLE (list_pending shows only 'pending'). The recovery sweep must surface
    # it — as terminal 'orphaned', NOT back to 'pending' (the un-undoable write may have
    # run; a retry would double-write).
    db = tmp_path / "assistant.db"
    row_id = _queue_one(db)
    assert (
        claim_pending(row_id, path=db) is True
    )  # -> executing, invisible to the Inbox
    assert list_pending(path=db) == []

    # Look from far enough in the future that the lease has expired.
    later = datetime.now(UTC) + timedelta(hours=1)
    recovered = recover_pending_actions(now=later, path=db)

    assert recovered == [row_id]
    assert get_pending(row_id, path=db).status == "orphaned"
    assert [p.id for p in list_orphaned(path=db)] == [row_id]
    assert list_pending(path=db) == []  # still not re-offered as a fresh approval


def test_recovery_leaves_a_fresh_executing_row_alone(tmp_path):
    # A write legitimately mid-execution (claimed just now) is within its lease and must
    # NOT be orphaned.
    db = tmp_path / "assistant.db"
    row_id = _queue_one(db)
    assert claim_pending(row_id, path=db) is True

    assert recover_pending_actions(path=db) == []  # now - lease < claimed_at
    assert get_pending(row_id, path=db).status == "executing"


def test_an_orphaned_row_is_terminal(tmp_path):
    # Once flagged, an orphan can't be re-claimed or resolved by a late click.
    db = tmp_path / "assistant.db"
    row_id = _queue_one(db)
    claim_pending(row_id, path=db)
    recover_pending_actions(now=datetime.now(UTC) + timedelta(hours=1), path=db)

    assert claim_pending(row_id, path=db) is False
    assert resolve_pending(row_id, True, path=db) is False
    assert get_pending(row_id, path=db).status == "orphaned"


def test_brief_grants_exactly_the_tools_its_prompt_drives():
    # Least-privilege honesty: every granted tool is actually named in the prompt,
    # and no granted tool is idle (a budget-capped unwatched run must not wander).
    for name in BRIEF_TOOLS:
        assert name in BRIEF_PROMPT, f"{name} granted but never used in the prompt"
    assert BRIEF_TOOLS == ["list_events", "list_reminders", "get_unread_emails"]


def _spy_deliver(calls):
    def fake(job_id, title, body, trace_id):
        calls.append({"job_id": job_id, "title": title, "body": body})
        return 1

    return fake


def test_brief_delivered_when_tools_were_called(monkeypatch):
    # A tool call happened -> the brief is trustworthy -> deliver it.
    monkeypatch.setattr(agent.loop, "_chat", _scripted_chat([READ_CALL, FINAL]))
    monkeypatch.setattr(runner, "record_turn", lambda p, e: {"turn_id": "t"})
    monkeypatch.setattr(runner, "write_trace", lambda r: None)
    delivered = []
    monkeypatch.setattr(runner.deliveries, "deliver", _spy_deliver(delivered))

    job = Job(
        id="brief",
        title="Brief",
        prompt="brief me",
        deliver=True,
        require_tool_use=True,
    )
    assert run_job(job) is None  # a delivery, not a queued write
    assert len(delivered) == 1
    assert delivered[0]["body"] == "Here is your brief."


def test_brief_not_delivered_when_no_tool_was_called(monkeypatch):
    # No tool call -> likely hallucinated -> the guard refuses to deliver.
    monkeypatch.setattr(agent.loop, "_chat", _scripted_chat([FINAL]))
    monkeypatch.setattr(runner, "record_turn", lambda p, e: {"turn_id": "t"})
    monkeypatch.setattr(runner, "write_trace", lambda r: None)
    delivered = []
    monkeypatch.setattr(runner.deliveries, "deliver", _spy_deliver(delivered))

    job = Job(
        id="brief",
        title="Brief",
        prompt="brief me",
        deliver=True,
        require_tool_use=True,
    )
    assert run_job(job) is None
    assert delivered == []  # nothing delivered: absence beats a fabricated brief


def test_job_budget_is_passed_to_the_loop(monkeypatch):
    # The Job's per-job budget reaches run_agent, not the module default — and a job runs
    # in the background lane: nobody is waiting on it, so a chat turn's calls go first.
    seen = {}

    def fake_run_agent(prompt, history, schemas, *, max_steps, max_seconds, lane):
        seen["max_steps"] = max_steps
        seen["max_seconds"] = max_seconds
        seen["lane"] = lane
        return iter([])  # no events -> run_job just traces and returns None

    monkeypatch.setattr(runner.loop, "run_agent", fake_run_agent)
    monkeypatch.setattr(runner, "record_turn", lambda p, e: {"turn_id": "t"})
    monkeypatch.setattr(runner, "write_trace", lambda r: None)

    run_job(Job(id="j", title="J", prompt="p", max_steps=3, max_seconds=30))
    assert seen == {"max_steps": 3, "max_seconds": 30, "lane": "background"}


def test_kill_switch_skips_scheduled_jobs(monkeypatch):
    from assistant.jobs import control, scheduler

    ran = []
    monkeypatch.setattr(scheduler, "run_job", lambda job: ran.append(job.id))

    control.set_jobs_enabled(False)
    try:
        scheduler._run_safely(Job(id="paused", title="x", prompt="p"))
        assert ran == []  # kill switch on -> job did not run
        control.set_jobs_enabled(True)
        scheduler._run_safely(Job(id="live", title="x", prompt="p"))
        assert ran == ["live"]  # switch off -> job runs
    finally:
        control.set_jobs_enabled(True)  # don't leak state into other tests
