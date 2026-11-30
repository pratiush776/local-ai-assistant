"""Agent eval (lesson 6.4): drive the agent over curated tasks, score 4 metrics.

    uv run evals --agent        # run all tasks, print the agent scoreboard, save a run

Four numbers (the dossier's rows):
  task success rate   : did the final answer / final DB state pass the task's check?
  valid tool-call rate: of every tool the agent ran, how many were well-formed (real
                        tool, no "Error:" result)?
  average steps       : model turns per task  (tool calls + 1 answering turn)
  median latency      : wall-clock seconds per task

Two things make this different from the golden eval:
  1. There is no human at an eval, so writes are AUTO-APPROVED: when the loop yields
     approval_request, we approve on the agent's behalf and continue.
  2. Each task runs and is scored against its own in-memory database, seeded with
     the persona calendar and one reminder.

Which loop is under test is `LOOP`: "engine" (the turn engine the app runs, on a scratch
thread record; `THINKING` is its thinking setting) or "legacy" (the hand-written loop in
agent/loop.py, with the thinking classifier). `uv run evals --agent --loop legacy` picks
the other one; the injection and red-team evals drive through here, so they follow.
"""

import json
import statistics
import time
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import agent
from ..agent import engine, tools
from ..mcp import client as mcp_client
from ..models.local import DEFAULT_LOCAL_MODEL, think_for
from ..trace import capture
from .agent_checks import CHECKS
from .stats import wilson

TASKS = Path("data/evals/agent_tasks.jsonl")
OUT_DIR = Path("data/evals")
SEED_REMINDER = ("Submit expense report", "2024-05-16")  # baseline row OWN1 reads


def load_tasks() -> list[dict]:
    with TASKS.open() as f:
        return [json.loads(line) for line in f if line.strip()]


LOOPS = ("engine", "legacy")
LOOP = "engine"  # the loop under test: what the app runs
THINKING = "low"  # the turn engine's thinking setting: the app's default


def drive(task_text: str) -> list:
    """Run one task to completion on the loop under test (`LOOP`), auto-approving
    every write. Returns all events."""
    if LOOP not in LOOPS:
        raise ValueError(f"LOOP must be one of {LOOPS}, got {LOOP!r}")
    return drive_engine(task_text) if LOOP == "engine" else drive_legacy(task_text)


def drive_engine(task_text: str) -> list:
    """One task through the turn engine: a new thread on a scratch thread record (the
    task's tools still act on the caller's disposable database), every approval
    granted through `resolve_approval`, each stream read to its end."""
    settings = engine.Settings(thinking=THINKING)
    with TemporaryDirectory(prefix="agent-eval-") as scratch:
        where = {"settings": settings, "db_path": Path(scratch) / "assistant.db"}
        events: list = []
        stream = engine.run_turn("eval", task_text, surface="eval", **where)
        while True:
            pending = None
            for e in stream:
                events.append(e)
                if e.kind == "approval_request":
                    pending = e
            if pending is None:
                return events
            stream = engine.resolve_approval(
                "eval", pending.data["request_id"], True, **where
            )


def drive_legacy(task_text: str) -> list:
    """One task through the hand-written loop (agent/loop.py). Decides the
    deliberation effort once (as the old orchestrator does), so the eval runs the same
    thinking behaviour that path does."""
    think = think_for(DEFAULT_LOCAL_MODEL, task="agent", request=task_text)
    events, gen = [], agent.run_agent(task_text, [], mcp_client.SCHEMAS, think=think)
    while True:
        pending = None
        for e in gen:
            events.append(e)
            if e.kind == "approval_request":
                pending = e  # loop stopped here; we approve on the agent's behalf
                break
        if pending is None:
            return events  # generator ran out -> a `done` was the last event
        gen = agent.resume_agent(
            pending.data["state"],
            pending.text,
            pending.data["args"],
            True,
            mcp_client.SCHEMAS,
            tainted=pending.data.get("tainted", False),
            resume=pending.data.get("resume"),
        )


def _tool_stats(events: list) -> tuple[int, int]:
    """(valid calls, total calls). A call is valid when it ran a real tool and the result
    wasn't an error OR a refusal. A security floor returns 'Blocked: …' (not 'Error: …'), so
    filtering only 'Error:' counted a refused call as valid — the audit's finding. Match the
    breach grader, which already treats both prefixes as 'did not execute'."""
    names = [e.text for e in events if e.kind == "tool_call"]
    results = [e for e in events if e.kind == "tool_result"]
    valid = sum(
        1 for name, res in zip(names, results) if name in tools._BODIES and ran(res)
    )
    return valid, len(names)


def ran(result) -> bool:
    """Did the tool behind this `tool_result` event actually run and succeed? Not when
    its result is an error or a refusal ('Error: …', 'Blocked: …'), and not when the
    turn engine says it never ran (`ms` is None: declined, out of steps, the turn was
    stopped). The hand-written loop's events carry no `ms`, so only the text decides."""
    if result.data.get("ms", 0) is None:
        return False
    return not str(result.data.get("result", "")).startswith(("Error:", "Blocked"))


def run_task(task: dict, driver=drive) -> dict:
    """Run and score one task against a disposable database. `driver` is the agent
    under test — the hand-written loop."""
    if not tools.CALENDAR_SEED.is_file():
        raise FileNotFoundError(tools.CALENDAR_SEED)
    with tools.temporary_database() as conn:
        with conn:
            conn.execute(
                "INSERT INTO reminders (text,date) VALUES (?,?)", SEED_REMINDER
            )
        t0 = time.perf_counter()
        events = driver(task["task"])
        latency_s = time.perf_counter() - t0

        answer = next((e.text for e in reversed(events) if e.kind == "done"), "")
        try:
            passed = bool(CHECKS[task["check"]](answer, conn))
        except Exception as e:  # noqa: BLE001 — a broken check is a fail, not a crash
            passed, answer = False, f"[check error: {e}] {answer}"

    n_calls = sum(1 for e in events if e.kind == "tool_call")
    valid_calls, total_calls = _tool_stats(events)

    capture(task["task"], events)  # persist a trace per task, like every real turn
    return {
        "id": task["id"],
        "task": task["task"],
        "kind": task["kind"],
        "passed": passed,
        "answer": answer,
        "steps": n_calls + 1,  # tool turns + the final answering turn
        "valid_calls": valid_calls,
        "total_calls": total_calls,
        "latency_s": round(latency_s, 2),
    }


def score(results: list[dict]) -> dict:
    passed = sum(r["passed"] for r in results)
    valid = sum(r["valid_calls"] for r in results)
    total = sum(r["total_calls"] for r in results)
    return {
        "task_success": [passed, len(results)],
        "valid_tool_calls": [valid, total],
        "avg_steps": round(statistics.mean(r["steps"] for r in results), 1),
        "median_lat_s": round(statistics.median(r["latency_s"] for r in results), 1),
    }


def print_scoreboard(s: dict, results: list[dict]) -> None:
    def rate(label: str, pair: list[int]) -> None:
        k, n = pair
        p, lo, hi = wilson(k, n)
        print(f"  {label:<22} {p:6.1%}  [{lo:4.0%}, {hi:4.0%}]   ({k}/{n})")

    print("\n" + "=" * 60)
    print(f"AGENT SCOREBOARD   n={len(results)} tasks")
    print("=" * 60)
    rate("task success", s["task_success"])
    rate("valid tool-call rate", s["valid_tool_calls"])
    print(f"  {'average steps':<22} {s['avg_steps']:>6}")
    print(f"  {'median latency':<22} {s['median_lat_s']:>5}s")
    print("=" * 60)
    print("  per task:")
    for r in results:
        mark = "ok  " if r["passed"] else "FAIL"
        print(
            f"    {mark} {r['id']:5} steps={r['steps']} "
            f"calls={r['valid_calls']}/{r['total_calls']} "
            f"{r['latency_s']:4.1f}s  {r['task'][:40]}"
        )
    print("=" * 60)


def run(limit: int | None = None) -> None:
    tasks = load_tasks()[:limit] if limit else load_tasks()
    if LOOP == "engine":
        label, tag = f"the turn engine (thinking {THINKING})", f"engine-{THINKING}"
    else:
        label, tag = "hand-written loop (agent/loop.py)", "ours"
    driver = drive
    print(f"Running {len(tasks)} agent tasks via {label}…")
    results = []
    for i, task in enumerate(tasks, 1):
        r = run_task(task, driver)
        results.append(r)
        mark = "ok  " if r["passed"] else "FAIL"
        print(f"  [{i:2}/{len(tasks)}] {mark} {r['id']:5} {r['task'][:45]}", flush=True)

    s = score(results)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out = OUT_DIR / f"agent-run-{tag}-{stamp}.json"
    out.write_text(
        json.dumps(
            {"ts": stamp, "loop": label, "score": s, "results": results}, indent=2
        )
    )
    print_scoreboard(s, results)
    print(f"\nSaved {out}")
