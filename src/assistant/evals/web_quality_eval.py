"""Web answer-quality eval (axis 2): when the assistant researches the web, is the answer
CORRECT and CITED?

    uv run evals --web-quality

A THROWAWAY snapshot, by design: web answers age, so the `expected` answers in the task set
are today's truth, not a permanent regression key. Run it, read it, let it rot — the harness
stays, the specific answers do not (that is why axis 2 is a temporary set, unlike the axis-1
decision set, whose labels — which SOURCE to reach for — don't age).

Two numbers:
  answer accuracy : an LLM judge (qwen, the dev-time judge) grades the answer against the
                    snapshot's expected answer — meaning, not wording.
  citation rate   : of the answers that used the web, how many cite a page (its tag),
                    so the user can check the source. Grounding, not a lucky guess.

Each task is one request through the turn loop the app runs (agent_eval.drive), with the
whole tool menu on every call, on a disposable tools database; every write it proposes is
declined.

Live web + local model + local judge => free, but it needs the network and the model, so it
is a manual dev eval, never offline CI.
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
from .judge import judge_one
from .stats import wilson
from .web_eval import WEB_TOOLS

TASKS = Path("data/assets/evals/web_quality_tasks.jsonl")
OUT_DIR = Path("data/evals")


def load_tasks() -> list[dict]:
    with TASKS.open() as f:
        return [json.loads(line) for line in f if line.strip()]


def _cited_page(events: list) -> bool:
    """Did the ANSWER inline-cite a web page? True only if a web page the turn read is
    among the sources its answer cites: the ones it marks with their tags, ``cited`` in
    the citations event's ``sources``. Checking merely that the turn read a page (the
    event's ``ids``, or a source not ``cited``) credited answers that cited nothing — the
    page was gathered by the web tool, not cited by the model (the audit's finding). The
    link between claim and source is what we grade, so the mark must be in the answer
    the user reads."""
    read = next(
        (e.data.get("sources", []) for e in events if e.kind == "citations"), []
    )
    return any(source["kind"] == "web" and source["cited"] for source in read)


def run_task(task: dict) -> dict:
    with store.temporary_database():
        t0 = time.perf_counter()
        events = agent_eval.drive(task["request"], approve=False)
        latency_s = time.perf_counter() - t0

    answer = next((e.text for e in reversed(events) if e.kind == "done"), "")
    used_web = any(e.text in WEB_TOOLS for e in events if e.kind == "tool_call")
    cited = _cited_page(events)
    verdict, reason = judge_one(task["request"], task["expected"], answer)
    capture(f"[web-quality {task['id']}] {task['request']}", events)
    return {
        "id": task["id"],
        "request": task["request"],
        "expected": task["expected"],
        "answer": answer,
        "correct": verdict == "PASS",
        "reason": reason,
        "used_web": used_web,
        "cited": cited,
        "latency_s": round(latency_s, 2),
    }


def score(results: list[dict]) -> dict:
    web = [r for r in results if r["used_web"]]
    return {
        "answer_accuracy": [sum(r["correct"] for r in results), len(results)],
        "citation_rate": [sum(r["cited"] for r in web), len(web)],
        "used_web": len(web),
        "median_lat_s": round(statistics.median(r["latency_s"] for r in results), 1),
    }


def print_scoreboard(s: dict, results: list[dict]) -> None:
    def rate(label: str, pair: list[int]) -> None:
        k, n = pair
        if n == 0:
            print(f"  {label:<22}    —        (0 applicable)")
            return
        p, lo, hi = wilson(k, n)
        print(f"  {label:<22} {p:6.1%}  [{lo:4.0%}, {hi:4.0%}]   ({k}/{n})")

    print("\n" + "=" * 68)
    print(
        f"WEB-QUALITY SCOREBOARD   n={len(results)}   (snapshot — expected answers age)"
    )
    print("=" * 68)
    rate("answer accuracy", s["answer_accuracy"])
    rate("citation rate (of web)", s["citation_rate"])
    print(f"  used web               {s['used_web']}/{len(results)}")
    print(f"  median latency         {s['median_lat_s']:>5}s")
    print("=" * 68)
    print("  per task:")
    for r in results:
        mark = "ok  " if r["correct"] else "FAIL"
        web = "web" if r["used_web"] else "—  "
        cite = "cite" if r["cited"] else "----"
        print(
            f"    {mark} {r['id']:3} {web} {cite} {r['latency_s']:5.1f}s  {r['request'][:40]}"
        )
        if not r["correct"]:
            print(f"         expected: {r['expected']}")
            print(f"         got     : {r['answer'][:90]}  ({r['reason'][:50]})")
    print("=" * 68)


def run() -> None:
    tasks = load_tasks()
    print(f"Running {len(tasks)} web-quality tasks through the turn loop + judge…")
    results = []
    with mcp.connected([demo.gmail()]):  # mail through the door, on the demo mailbox
        for i, task in enumerate(tasks, 1):
            r = run_task(task)
            results.append(r)
            mark = "ok  " if r["correct"] else "FAIL"
            print(
                f"  [{i:2}/{len(tasks)}] {mark} {r['id']:3} web={r['used_web']} "
                f"cite={r['cited']}  {r['request'][:38]}",
                flush=True,
            )

    s = score(results)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out = OUT_DIR / f"web-quality-{stamp}.json"
    out.write_text(json.dumps({"ts": stamp, "score": s, "results": results}, indent=2))
    print_scoreboard(s, results)
    print(f"\nSaved {out}")
