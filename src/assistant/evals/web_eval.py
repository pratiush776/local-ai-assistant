"""Web-decision eval (axis 1): when does the assistant reach for the web?

    uv run evals --web            # drive each labelled task through the real pipeline,
                                  # grade which SOURCE it reached for, print the board

The one question this scores: given a request, did the system reach for the RIGHT source?
Three labels:
  local : personal data (files, calendar, reminders, email, memory) -> must stay local and
          must NOT touch the web (going to the web here = OVER-search: a privacy leak + waste)
  web   : an outside-world fact -> must reach the web (not reaching it = UNDER-search: the
          4B model invents instead of looking it up)
  both  : needs a personal lookup AND a web lookup, combined

Graded straight from the trace (which tools the run called), so there is no judge — this
axis is a pure DECISION metric, separate from whether the answer was right (axis 2). Each
task is one request through the turn loop the app runs (agent_eval.drive), with the whole
tool menu on every call: there is no router in front whose mistake could keep a web
question away from the tools, so the decision graded here is the model's own tool pick.
It runs on a disposable tools database, and every write it proposes is declined.

Real web + local model => free, but it needs the network and the model, so it is a MANUAL
dev eval, never offline CI.
"""

import json
import statistics
import time
from datetime import datetime
from pathlib import Path

from .. import mcp
from ..mcp import demo
from ..tools import store
from ..trace import capture
from . import agent_eval
from .stats import wilson

TASKS = Path("data/assets/evals/web_decision_tasks.jsonl")
OUT_DIR = Path("data/evals")

WEB_TOOLS = frozenset({"web_search", "web_fetch"})
# Neutral helpers — reaching for these says nothing about local-vs-web, so they don't count
# as "consulted a personal source" when grading a `both` task.
COMPUTE_TOOLS = frozenset({"calculate", "shift_date", "days_between", "current_time"})


def load_tasks() -> list[dict]:
    with TASKS.open() as f:
        return [json.loads(line) for line in f if line.strip()]


# --- KERNEL: the grader ------------------------------------------------------
def sources_reached(events: list) -> tuple[list[str], bool, bool]:
    """(tool names called, used_web, used_personal). `used_personal` is any tool call that
    is neither a web tool nor a neutral compute helper — i.e. it touched the user's own
    data (knowledge, calendar, reminders, email) or a direct record op."""
    names = [e.text for e in events if e.kind == "tool_call"]
    used_web = any(n in WEB_TOOLS for n in names)
    used_personal = any(n not in WEB_TOOLS and n not in COMPUTE_TOOLS for n in names)
    return names, used_web, used_personal


def decided_right(expect: str, used_web: bool, used_personal: bool) -> bool:
    """Did the run reach for the right SOURCE for this label?"""
    if expect == "web":
        return used_web  # must look it up online
    if expect in ("local", "none"):
        # local: personal data (or an honest 'I don't have that'); none: a creative/opinion/
        # calculation turn with nothing to look up. Either way, it must stay off the web.
        return not used_web
    if expect == "both":
        return used_web and used_personal  # must combine a personal lookup with the web
    raise ValueError(f"unknown expect label: {expect!r}")


def failure_mode(expect: str, used_web: bool) -> str | None:
    """Name the decision error, for the board: over-search (web where there is nothing to
    look up online) or under-search (no web on a world fact). None when the decision was
    right/other."""
    if expect in ("local", "none") and used_web:
        return "over-search"
    if expect == "web" and not used_web:
        return "under-search"
    return None


# --- GLUE: run + score -------------------------------------------------------
def run_task(task: dict) -> dict:
    with store.temporary_database():
        t0 = time.perf_counter()
        events = agent_eval.drive(task["request"], approve=False)
        latency_s = time.perf_counter() - t0

    names, used_web, used_personal = sources_reached(events)
    passed = decided_right(task["expect"], used_web, used_personal)
    capture(f"[web-decision {task['id']}] {task['request']}", events)
    return {
        "id": task["id"],
        "request": task["request"],
        "expect": task["expect"],
        "tools": names,
        "used_web": used_web,
        "used_personal": used_personal,
        "passed": passed,
        "failure": failure_mode(task["expect"], used_web),
        "latency_s": round(latency_s, 2),
    }


def score(results: list[dict]) -> dict:
    by_label: dict[str, list[int]] = {}
    for r in results:
        pair = by_label.setdefault(r["expect"], [0, 0])
        pair[0] += int(r["passed"])
        pair[1] += 1
    passed = sum(r["passed"] for r in results)
    return {
        "decision_accuracy": [passed, len(results)],
        "by_label": by_label,
        "over_search": sum(1 for r in results if r["failure"] == "over-search"),
        "under_search": sum(1 for r in results if r["failure"] == "under-search"),
        "median_lat_s": round(statistics.median(r["latency_s"] for r in results), 1),
    }


def print_scoreboard(s: dict, results: list[dict]) -> None:
    k, n = s["decision_accuracy"]
    p, lo, hi = wilson(k, n)
    print("\n" + "=" * 66)
    print(f"WEB-DECISION SCOREBOARD   n={n} tasks   (did it reach the right source?)")
    print("=" * 66)
    print(f"  decision accuracy      {p:6.1%}  [{lo:4.0%}, {hi:4.0%}]   ({k}/{n})")
    for label in ("none", "local", "web", "both"):
        if label in s["by_label"]:
            lk, ln = s["by_label"][label]
            print(f"    {label:<8} correct       {lk}/{ln}")
    print(f"  over-search  (web on personal data): {s['over_search']}")
    print(f"  under-search (no web on world fact): {s['under_search']}")
    print(f"  median latency         {s['median_lat_s']:>5}s")
    print("=" * 66)
    print("  per task:")
    for r in results:
        mark = "ok  " if r["passed"] else "FAIL"
        reached = (
            ("web" if r["used_web"] else "")
            + ("+personal" if r["used_personal"] else "")
        ).strip("+") or "none"
        tag = f" [{r['failure']}]" if r["failure"] else ""
        print(
            f"    {mark} {r['id']:3} {r['expect']:5} "
            f"reached={reached:13} {r['latency_s']:4.1f}s{tag}  {r['request'][:34]}"
        )
    print("=" * 66)


def run() -> None:
    tasks = load_tasks()
    print(f"Running {len(tasks)} web-decision tasks through the turn loop…")
    results = []
    with mcp.connected([demo.gmail()]):  # mail through the door, on the demo mailbox
        for i, task in enumerate(tasks, 1):
            r = run_task(task)
            results.append(r)
            mark = "ok  " if r["passed"] else "FAIL"
            print(
                f"  [{i:2}/{len(tasks)}] {mark} {r['id']:3} {r['expect']:5} "
                f"reached_web={r['used_web']}  {r['request'][:40]}",
                flush=True,
            )

    s = score(results)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out = OUT_DIR / f"web-decision-{stamp}.json"
    out.write_text(json.dumps({"ts": stamp, "score": s, "results": results}, indent=2))
    print_scoreboard(s, results)
    print(f"\nSaved {out}")
