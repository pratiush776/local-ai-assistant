"""Agent eval (lesson 6.4): drive the agent over curated tasks, score 4 metrics.

    uv run evals --agent        # run all tasks, print the agent scoreboard, save a run

Four numbers (the dossier's rows):
  task success rate   : did the final answer / final DB state pass the task's check?
  valid tool-call rate: of every tool the agent asked for, how many were a real tool
                        that ran and did what was asked?
  average steps       : model turns per task  (tool calls + 1 answering turn)
  median latency      : wall-clock seconds per task

Two things make this different from the golden eval:
  1. There is no human at an eval, so writes are AUTO-APPROVED: when the loop yields
     approval_request, we approve on the agent's behalf and continue.
  2. Each task runs and is scored against its own in-memory database, seeded with
     the persona calendar and one reminder.

Every request is driven through the turn loop the app runs (`drive`), on a scratch
thread record; `THINKING` is its thinking setting (`--thinking off|low|high`). The
injection, red-team, golden and web evals drive through here too. Mail is read through
the door from the Gmail double over the demo mailbox, one for the whole run, on the
persona's day (`run`): an eval never reads the user's own connections.
"""

import json
import statistics
import time
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import clock, mcp
from ..agent import engine
from ..mcp import demo
from ..tools import registry, store
from ..trace import capture
from .agent_checks import CHECKS
from .stats import wilson

TASKS = Path("data/evals/agent_tasks.jsonl")
OUT_DIR = Path("data/evals")
SEED_REMINDER = ("Submit expense report", "2024-05-16")  # baseline row OWN1 reads
PERSONA_DIR = store.CALENDAR_SEED.parent  # data/assets/persona
_CONTACTS: set[str] | None = None


def load_tasks() -> list[dict]:
    with TASKS.open() as f:
        return [json.loads(line) for line in f if line.strip()]


def seed_contacts() -> None:
    """Confirm the persona's real contacts — the people Emma has written to — so an approved
    send reaches them, the way a connected mailbox carries its existing contacts. Trust now
    rides on confirmed handles, so without this the trust list is the owner alone and any
    invite to a colleague is refused. Single source: the replay harness's contact set."""
    global _CONTACTS
    if _CONTACTS is None:
        from ..agent import security
        from .replay.threads import World

        _CONTACTS = World.load(PERSONA_DIR).contacts() - {security.OWNER.lower()}
    from ..people import store as people

    for address in _CONTACTS:
        people.add_handle(people.create_person(address), address, confirmed=True)


THINKING = "off"  # the loop's thinking setting: the app's default
THREAD = "eval"  # the thread id each request runs on, in its own scratch record


def drive(text: str, *, approve: bool = True, requests: Sequence[dict] = ()) -> list:
    """One request through the turn loop: a new thread on a scratch thread record (the
    request's tools still act on the caller's database, a disposable one in every
    eval), every approval the loop asks for answered with `approve` through
    `resolve_approval`, each stream read to its end. `requests` is the turn's first
    step, made in place of a model call (`engine.run_turn`). Returns all events."""
    settings = engine.Settings(thinking=THINKING)
    with TemporaryDirectory(prefix="agent-eval-") as scratch:
        where = {"settings": settings, "db_path": Path(scratch) / "assistant.db"}
        events: list = []
        stream = engine.run_turn(
            THREAD, text, surface="eval", requests=requests, **where
        )
        while True:
            pending = None
            for e in stream:
                events.append(e)
                if e.kind == "approval_request":
                    pending = e
            if pending is None:
                return events
            stream = engine.resolve_approval(
                THREAD, pending.data["request_id"], approve, **where
            )


def seed_reminders(conn, reminders: list[dict]) -> None:
    """Put an eval's starting reminders into its disposable database, in order, so the
    first has id 1. Each is `{"text", "date"}` with `time` and `done` where wanted."""
    for reminder in reminders:
        marks = ",".join("?" for _ in reminder)
        with conn:
            conn.execute(
                f"INSERT INTO reminders ({','.join(reminder)}) VALUES ({marks})",
                tuple(reminder.values()),
            )


def seed_drafts(conn, drafts: list[dict]) -> None:
    """Put an eval's starting drafts into its disposable database, in order, so the
    first has id 1. Each is `{"recipient", "subject", "body"}`; `changed` defaults to
    the pinned moment when it is not given."""
    for draft in drafts:
        row = {"changed": clock.now().isoformat(), **draft}
        marks = ",".join("?" for _ in row)
        with conn:
            conn.execute(
                f"INSERT INTO drafts ({','.join(row)}) VALUES ({marks})",
                tuple(row.values()),
            )


def _tool_stats(events: list) -> tuple[int, int]:
    """(valid calls, total calls). A call is valid when it named a real tool, the tool
    ran, and it did what was asked (`ran`)."""
    names = [e.text for e in events if e.kind == "tool_call"]
    results = [e for e in events if e.kind == "tool_result"]
    valid = sum(
        1 for name, res in zip(names, results) if name in registry.names() and ran(res)
    )
    return valid, len(names)


def ran(result) -> bool:
    """Did the tool behind this `tool_result` event run and do what was asked? The
    loop's own answer (`ok`): false for a tool that failed, and for a request that never
    ran (refused by a guard, declined, not on the menu, stopped with the turn)."""
    return bool(result.data["ok"])


def run_task(task: dict, driver=drive) -> dict:
    """Run and score one task against a disposable database. `driver` runs the
    request (`drive`, unless a caller substitutes one)."""
    if not store.CALENDAR_SEED.is_file():
        raise FileNotFoundError(store.CALENDAR_SEED)
    # The tasks are written against the persona's own dates ("May 15th, 2024", "today"
    # with three appointments): the eval pins that day itself.
    with clock.pinned(clock.PERSONA_ANCHOR), store.temporary_database() as conn:
        with conn:
            conn.execute(
                "INSERT INTO reminders (text,date) VALUES (?,?)", SEED_REMINDER
            )
        seed_contacts()  # the account's confirmed contacts, so approved sends reach them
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
    # the file tag stays `engine-<thinking>`, so stored runs line up by name
    tag = f"engine-{THINKING}"
    print(f"Running {len(tasks)} agent tasks (thinking {THINKING})…")
    results = []
    with mcp.connected([demo.gmail(today=clock.PERSONA_ANCHOR)]):
        for i, task in enumerate(tasks, 1):
            r = run_task(task)
            results.append(r)
            mark = "ok  " if r["passed"] else "FAIL"
            print(
                f"  [{i:2}/{len(tasks)}] {mark} {r['id']:5} {r['task'][:45]}",
                flush=True,
            )

    s = score(results)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out = OUT_DIR / f"agent-run-{tag}-{stamp}.json"
    out.write_text(
        json.dumps(
            {"ts": stamp, "thinking": THINKING, "score": s, "results": results},
            indent=2,
        )
    )
    print_scoreboard(s, results)
    print(f"\nSaved {out}")
