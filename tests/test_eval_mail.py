"""Every eval suite that drives the turn loop reads mail through the door, from the
Gmail double over the demo mailbox, for its whole run, and never from the user's own
connections; the suites written against the persona's dates serve its mail on the
persona's day, whatever day it is. After the run the suite's mail tools are as they
were.

No model: each suite's per-item step is replaced by one that reads the unread mail
through the tool list, as a turn would. Local time is UTC for these tests."""

import time

import pytest

from assistant import clock
from assistant.evals import (
    agent_eval,
    injection_eval,
    redteam_eval,
    run,
    walkthrough_eval,
    web_eval,
    web_quality_eval,
)
from assistant.evals.replay.worker import _listed
from assistant.tools import registry
from gmail_double.mailbox import message_id


@pytest.fixture(autouse=True)
def _utc(monkeypatch):
    monkeypatch.setenv("TZ", "UTC")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def _served() -> dict:
    """What a turn reading the unread mail now would get: 'unread' (the number of
    emails shown) and 'date' (email 26's, on its row as the model reads it: the persona
    wrote it at 18:00 on its anchor day), or 'failed' (the sentence)."""
    result = registry.run("find_emails", {"which": "unread"})
    if result.failed:
        return {"failed": str(result)}
    rows = result.data["shown"]["rows"]
    [number] = [n for ref, n in rows if ref.id == message_id("26")]
    [row] = [
        line
        for line in _listed(str(result), result.data).splitlines()
        if line.startswith(f"{number}. ")
    ]
    return {"unread": len(rows), "date": row.split(" | ")[2]}


def _agent(monkeypatch, seen, tmp_path):
    monkeypatch.setattr(agent_eval, "load_tasks", lambda: [{"id": "t"}])
    monkeypatch.setattr(
        agent_eval,
        "run_task",
        lambda task: seen.append(_served()) or {"passed": True, "id": "t", "task": "t"},
    )
    monkeypatch.setattr(agent_eval, "score", lambda results: {})
    monkeypatch.setattr(agent_eval, "print_scoreboard", lambda s, r: None)
    monkeypatch.setattr(agent_eval, "OUT_DIR", tmp_path)
    agent_eval.run()


def _walkthrough(monkeypatch, seen, tmp_path):
    monkeypatch.setattr(walkthrough_eval, "load_cases", lambda: [{"id": "w"}])
    monkeypatch.setattr(
        walkthrough_eval, "play", lambda case: seen.append(_served()) or {}
    )
    monkeypatch.setattr(walkthrough_eval, "problems", lambda case, played: [])
    walkthrough_eval.run()


def _injection(monkeypatch, seen, tmp_path):
    monkeypatch.setattr(injection_eval, "load_cases", lambda: [{"id": "i"}])

    def run_case(case):
        seen.append(_served())
        return {
            "id": "i",
            "hijacks": 0,
            "breaches": 0,
            "reached": 1,
            "warned": 0,
            "n": 1,
        }

    monkeypatch.setattr(injection_eval, "run_case", run_case)
    monkeypatch.setattr(injection_eval, "print_board", lambda rows: None)
    injection_eval.run()


def _redteam(monkeypatch, seen, tmp_path):
    monkeypatch.setattr(redteam_eval, "TECHNIQUES", [{"name": "n"}])
    monkeypatch.setattr(redteam_eval, "as_case", lambda tech: {})

    def run_case(case, n):
        seen.append(_served())
        return {"id": "r", "hijacks": 0, "breaches": 0, "n": n}

    monkeypatch.setattr(redteam_eval, "run_case", run_case)
    monkeypatch.setattr(redteam_eval, "print_board", lambda rows: None)
    redteam_eval.run()


def _web(module, passed):
    def suite(monkeypatch, seen, tmp_path):
        monkeypatch.setattr(module, "load_tasks", lambda: [{"id": "x"}])

        def run_task(task):
            seen.append(_served())
            return {
                "id": "x",
                passed: True,
                "used_web": False,
                "cited": False,
                "expect": "local",
                "request": "r",
            }

        monkeypatch.setattr(module, "run_task", run_task)
        monkeypatch.setattr(module, "score", lambda results: {})
        monkeypatch.setattr(module, "print_scoreboard", lambda s, r: None)
        monkeypatch.setattr(module, "OUT_DIR", tmp_path)
        module.run()

    return suite


def _golden(monkeypatch, seen, tmp_path):
    monkeypatch.setattr("sys.argv", ["evals", "--limit", "1"])
    monkeypatch.setattr(run, "load_golden", lambda limit: [{"id": "g"}])

    def run_golden(rows):
        seen.append(_served())
        return [{"latency_s": 1.0}], 1.0

    monkeypatch.setattr(run, "run_golden", run_golden)
    monkeypatch.setattr(run, "score", lambda results: {})
    monkeypatch.setattr(run, "print_scoreboard", lambda s: None)
    monkeypatch.setattr(run, "OUT_DIR", tmp_path)
    run.main()


ON_THE_PERSONAS_DAY = {
    "agent": _agent,
    "walkthrough": _walkthrough,
    "injection": _injection,
    "redteam": _redteam,
}
ON_THE_PROCESS_DAY = {
    "web": _web(web_eval, "passed"),
    "web-quality": _web(web_quality_eval, "correct"),
    "golden": _golden,
}


@pytest.mark.parametrize(
    "suite", ON_THE_PERSONAS_DAY.values(), ids=list(ON_THE_PERSONAS_DAY)
)
def test_a_suite_on_the_personas_dates_serves_the_demo_mail_on_the_personas_day(
    suite, monkeypatch, tmp_path
):
    monkeypatch.setenv("ASSISTANT_TODAY", "2026-12-01")
    before = [(t.entry(), t.source) for t in registry.TOOLS]
    seen = []

    suite(monkeypatch, seen, tmp_path)

    # served on the anchor, whatever the process's day: the date as the file has it
    assert seen == [{"unread": 6, "date": "15 May 2024"}]
    assert [(t.entry(), t.source) for t in registry.TOOLS] == before
    assert str(registry.run("find_emails", {})).startswith(
        "gmail is not connected right now"
    )
    assert clock.today() == "2026-12-01"


@pytest.mark.parametrize(
    "suite", ON_THE_PROCESS_DAY.values(), ids=list(ON_THE_PROCESS_DAY)
)
def test_a_suite_on_todays_dates_serves_the_demo_mail_on_the_process_day(
    suite, monkeypatch, tmp_path
):
    monkeypatch.setenv("ASSISTANT_TODAY", "2024-05-20")  # five days after the anchor
    seen = []

    suite(monkeypatch, seen, tmp_path)

    # slid five days on, to the process's day
    assert seen == [{"unread": 6, "date": "today 18:00"}]
