"""Background jobs on the turn loop: a job's run is a turn in a thread of its own.

The scripted model server stands in for the model and the tools are stubbed, so these
never reach a model, the network or the owner's data; every test has its own scratch
database.
"""

import logging
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
from fake_model_server import reply

from assistant import clock
from assistant.agent import engine
from assistant.conversations import record, store
from assistant.jobs import Job, control, run_job, runner, scheduler
from assistant.jobs.briefs import BRIEF_PROMPT, brief_requests, morning_brief_job
from assistant.models import gateway
from assistant.tools import registry
from assistant.tools import store as tool_store
from assistant.tools.tool import ToolResult


@pytest.fixture
def db(tmp_path):
    return tmp_path / "app.db"


@pytest.fixture
def ran(monkeypatch):
    """Every tool returns "<name> ok" unless `results[name]` says otherwise; `calls`
    lists what ran, in order."""
    state = SimpleNamespace(calls=[], results={})

    def execute(name, args):
        state.calls.append((name, args))
        result = state.results.get(name, f"{name} ok")
        return result if isinstance(result, ToolResult) else ToolResult(result)

    monkeypatch.setattr(registry, "run", execute)
    return state


@pytest.fixture
def traces(monkeypatch):
    written = []
    monkeypatch.setattr(runner, "write_trace", written.append)
    return written


@pytest.fixture
def notified(monkeypatch):
    sent = []
    monkeypatch.setattr(
        runner, "notify", lambda title, body: sent.append((title, body))
    )
    return sent


def shape(db, thread_id):
    out = []
    for e in record.entries(thread_id, db_path=db):
        if e.kind == "note":
            out.append(("note", e.payload["what"]))
        elif e.kind == "tool":
            out.append(("tool", e.payload["tool_name"]))
        elif e.kind == "assistant":
            out.append(("assistant", [r["name"] for r in e.payload["requests"]]))
        else:
            out.append(("user", e.payload["text"][:20]))
    return out


# ---------- the morning brief ----------


def test_the_brief_is_four_reads_and_one_model_call_with_no_menu(
    model_server, db, ran, traces, notified
):
    model_server.script(reply("## Today's schedule\n09:00 standup"))

    thread_id = run_job(morning_brief_job(), db_path=db)

    thread = store.get_thread(thread_id, db_path=db)
    assert (thread.job_id, thread.title) == ("morning-brief", "Morning brief")
    assert store.list_threads(db_path=db) == []  # not a chat
    assert ran.calls == [
        ("list_events", {"date": clock.today()}),
        ("list_reminders", {}),
        ("find_emails", {"which": "unread"}),
        ("recent_people_notes", {}),
    ]
    assert shape(db, thread_id) == [
        ("user", BRIEF_PROMPT[:20]),
        ("note", "scope"),
        ("note", "trust_eligible"),
        (
            "assistant",
            [
                "list_events",
                "list_reminders",
                "find_emails",
                "recent_people_notes",
            ],
        ),
        ("tool", "list_events"),
        ("tool", "list_reminders"),
        ("tool", "find_emails"),
        ("tool", "recent_people_notes"),
        ("assistant", []),
        ("note", "cleared"),
    ]
    [sent] = model_server.replies
    assert (sent.purpose, sent.lane) == ("agent_step", "background")
    assert "tools" not in sent.json
    assert [m["role"] for m in sent.json["messages"]].count("tool") == 4
    # the trace is written, with the turn's model call
    [trace] = traces
    assert trace["query"] == BRIEF_PROMPT
    assert trace["turn_id"] == sent.turn
    assert [s["tool"] for s in trace["steps"] if s["type"] == "call"] == [
        "list_events",
        "list_reminders",
        "find_emails",
        "recent_people_notes",
    ]


def test_the_brief_reads_today_when_it_runs(monkeypatch):
    monkeypatch.setenv("ASSISTANT_TODAY", "2031-02-03")
    assert brief_requests()[0] == {
        "name": "list_events",
        "arguments": {"date": "2031-02-03"},
    }


def test_the_brief_prompt_says_how_to_report_a_read_that_failed():
    assert BRIEF_PROMPT.startswith("Today's calendar, reminders and unread email")
    assert (
        "(list_events, list_reminders, find_emails, recent_people_notes)"
        in BRIEF_PROMPT
    )
    assert 'If a result is an error, write "Couldn\'t check."' in BRIEF_PROMPT


def test_a_read_that_fails_reaches_the_model_as_an_error_result(
    model_server, db, monkeypatch, traces, notified
):
    def answers(name):
        return lambda **arguments: f"{name} ok"

    def locked():
        raise RuntimeError("the reminders store is locked")

    bodies = {
        "list_events": answers("list_events"),
        "list_reminders": locked,
        "find_emails": answers("find_emails"),
    }
    for name, body in bodies.items():
        monkeypatch.setitem(
            registry._BY_NAME, name, replace(registry.get(name), run=body)
        )
    monkeypatch.setattr(tool_store, "ensure_ready", lambda: None)
    model_server.script(reply("## Reminders due today\nCouldn't check."))

    run_job(morning_brief_job(), db_path=db)

    [sent] = model_server.replies
    tool_texts = [m["content"] for m in sent.json["messages"] if m["role"] == "tool"]
    assert "Error: the reminders store is locked" in tool_texts[1]


def test_the_notification_fires_only_for_a_turn_that_ended_normally(
    model_server, db, ran, traces, notified
):
    model_server.script(reply("Nothing due today.\nMore lines."))
    run_job(morning_brief_job(), db_path=db)
    assert notified == [("Morning brief", "Nothing due today.\nMore lines.")]

    # a turn that stopped (the model server failed) notifies nothing
    model_server.script(httpx.ConnectError("down"))
    thread_id = run_job(morning_brief_job(), db_path=db)
    cleared = record.latest_note(thread_id, "cleared", db_path=db)
    assert cleared.payload["data"]["stopped"] == "model_error"
    assert len(notified) == 1

    # a job that does not ask for one notifies nothing
    model_server.script(reply("Done."))
    run_job(Job(id="quiet", title="Quiet", prompt="say done"), db_path=db)
    assert len(notified) == 1


@pytest.mark.parametrize(
    ("body", "shown"),
    [
        (
            "## Today's schedule\n- 10:00 Team Sync @ Room B\n- 12:30 Lunch",
            "10:00 Team Sync @ Room B",
        ),
        ("## Today's schedule\n\n- **09:00** Standup", "09:00 Standup"),
        ("Two things today.\nMore below.", "Two things today."),
        ("## Only a heading", "Only a heading"),
        ("", ""),
    ],
)
def test_a_notification_shows_the_first_line_of_content_not_a_heading(body, shown):
    from assistant.jobs import notify

    assert notify.preview(body) == shown


def test_a_job_runs_with_its_own_budget_scope_and_lane(monkeypatch, db, traces):
    seen = {}

    def run_turn(thread_id, text, *, surface, settings, requests, db_path):
        seen.update(surface=surface, settings=settings, requests=requests)
        return iter([])

    monkeypatch.setattr(runner.engine, "run_turn", run_turn)

    run_job(
        Job(
            id="j",
            title="J",
            prompt="p",
            tools=("calculate",),
            max_steps=3,
            max_seconds=30,
        ),
        db_path=db,
    )

    settings = seen["settings"]
    assert (settings.max_steps, settings.turn_seconds) == (3, 30)
    assert (settings.tools, settings.lane, settings.thinking) == (
        ("calculate",),
        "background",
        "off",
    )
    assert seen["surface"] == "job:j" and seen["requests"] == ()


def test_a_run_that_gave_the_model_to_a_person_is_undone_for_its_next_time(
    model_server, db, ran, traces, notified, caplog
):
    # The brief's model call is on the background lane: a person's call takes the model
    # from it (the gateway raises `Preempted`). The run is undone as if it had not
    # started: no thread in the Inbox, no trace, no notification, and no failure.
    model_server.script(gateway.Preempted("agent_step"))

    with pytest.raises(gateway.Preempted):
        run_job(morning_brief_job(), db_path=db)

    assert store.list_threads(jobs=True, db_path=db) == []
    assert traces == [] and notified == []

    with caplog.at_level(logging.WARNING):
        model_server.script(gateway.Preempted("agent_step"))
        scheduler._run_safely(morning_brief_job())
    assert caplog.records == []  # gave way: logged as such, not as a failed job

    # Its next run is a whole one.
    model_server.script(reply("Nothing due today."))
    thread_id = run_job(morning_brief_job(), db_path=db)
    assert [t.thread_id for t in store.list_threads(jobs=True, db_path=db)] == [
        thread_id
    ]
    assert notified == [("Morning brief", "Nothing due today.")]


def test_a_run_holding_its_reply_that_gave_the_model_away_is_undone_too(
    model_server, db, ran, traces, notified
):
    # A first step that only changed the screen holds the model's next reply back
    # (code writes the turn's line): a pre-emption of that reply still undoes the run,
    # it does not end it as a turn with an answer.
    ran.results["screen"] = ToolResult(
        "The list is showing again.", data={"answer": "Back to the list."}
    )
    job = Job(
        id="j",
        title="J",
        prompt="go back",
        requests=lambda: [{"name": "screen", "arguments": {"action": "back"}}],
        tools=("screen",),  # with no tool to offer, no held reply is asked for
        notify=True,
    )
    model_server.script(gateway.Preempted("agent_step"))

    with pytest.raises(gateway.Preempted):
        run_job(job, db_path=db)

    assert ran.calls == [("screen", {"action": "back"})]
    assert store.list_threads(jobs=True, db_path=db) == []
    assert traces == [] and notified == []


def test_a_write_a_job_asks_for_waits_in_its_thread(model_server, db, ran, traces):
    job = Job(
        id="j",
        title="J",
        prompt="set it",
        requests=lambda: [
            {"name": "add_reminder", "arguments": {"text": "x", "date": "2024-06-01"}}
        ],
    )

    thread_id = run_job(job, db_path=db)

    waiting = engine.pending_approval(thread_id, db_path=db)
    assert waiting["name"] == "add_reminder"
    assert ran.calls == [] and model_server.chats == []


# ---------- the schedule ----------


def test_a_one_off_run_leaves_the_daily_schedule_in_place():
    s = scheduler.build_scheduler()
    job = morning_brief_job()

    scheduler.schedule_job(s, job, "cron", hour=7, minute=0)
    scheduler.schedule_job(
        s,
        job,
        "date",
        schedule_id=f"{job.id}-now",
        run_date=datetime.now(UTC) + timedelta(minutes=1),
    )

    assert s.get_job(job.id) is not None
    assert s.get_job(f"{job.id}-now") is not None


def test_kill_switch_skips_scheduled_jobs(monkeypatch):
    ran = []
    monkeypatch.setattr(scheduler, "run_job", lambda job: ran.append(job.id) or "t")

    control.set_jobs_enabled(False)
    try:
        scheduler._run_safely(Job(id="paused", title="x", prompt="p"))
        assert ran == []  # kill switch on -> job did not run
        control.set_jobs_enabled(True)
        scheduler._run_safely(Job(id="live", title="x", prompt="p"))
        assert ran == ["live"]  # switch off -> job runs
    finally:
        control.set_jobs_enabled(True)  # don't leak state into other tests
