"""Walk stored traces one at a time: when, which model, the question, the turn's steps
(each tool with its arguments and the start of its result), the answer, and my note.

Run:  uv run assistant-review              # review traces that have no note yet
      uv run assistant-review --all        # re-walk every trace
      uv run assistant-review --notes       # dump all notes (for grouping)

Reads the daily trace files the recorder writes (`trace/recorder.py`). A trace written
before the record took the turn loop's shape may carry fields it no longer has; they
are ignored.
"""

import json
import sys
import time
from pathlib import Path

from ..trace import recorder

NOTES_FILE = Path("data/evals/notes.jsonl")

PREVIEW = 300  # chars of each tool result to show


# ---------- load ----------
def load_traces() -> list[dict]:
    """Every trace record across all daily files, oldest first."""
    recs = []
    for path in sorted(recorder.TRACE_DIR.glob("????-??-??.jsonl")):
        with path.open(encoding="utf-8") as f:
            recs += [json.loads(line) for line in f if line.strip()]
    return recs


def noted_ids() -> set[str]:
    if not NOTES_FILE.exists():
        return set()
    with NOTES_FILE.open() as f:
        return {json.loads(line)["turn_id"] for line in f if line.strip()}


def save_note(rec: dict, note: str) -> None:
    NOTES_FILE.parent.mkdir(parents=True, exist_ok=True)
    row = {
        "turn_id": rec["turn_id"],
        "query": rec["query"],
        "note": note,
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    with NOTES_FILE.open("a") as f:
        f.write(json.dumps(row) + "\n")


# ---------- render ----------
def _step(step: dict) -> str:
    if step.get("type") == "call":
        args = json.dumps(step.get("args", {}), ensure_ascii=False)
        return f"  → {step.get('tool')}({args})"
    text = str(step.get("result", "")).replace("\n", " ")
    return f"      ↳ {text[:PREVIEW]}"


def show(rec: dict, n: int, total: int) -> None:
    print("\n" + "=" * 72)
    print(f"[{n}/{total}]  {rec.get('ts')}   model={rec.get('model')}")
    print(f"\nQ: {rec['query']}\n")
    for step in rec.get("steps") or []:
        print(_step(step))
    cites = len(rec.get("citations") or [])
    print(f"\nA ({cites} citations): {rec.get('answer', '')}")
    print("=" * 72)


# ---------- modes ----------
def dump_notes() -> None:
    if not NOTES_FILE.exists():
        print("No notes yet.")
        return
    with NOTES_FILE.open() as f:
        rows = [json.loads(line) for line in f if line.strip()]
    print(f"{len(rows)} notes:\n")
    for r in rows:
        print(f"- {r['query']}\n    {r['note']}\n")


def walk(review_all: bool) -> None:
    traces = load_traces()
    done = set() if review_all else noted_ids()
    todo = [r for r in traces if r["turn_id"] not in done]
    if not todo:
        print("Nothing to review (all traces noted). Use --all to re-walk.")
        return
    print(f"{len(todo)} trace(s) to review. Enter = skip, note = save, q = quit.")
    for i, rec in enumerate(todo, 1):
        show(rec, i, len(todo))
        note = input("note> ").strip()
        if note == "q":
            break
        if note:
            save_note(rec, note)


def main() -> None:
    if "--notes" in sys.argv:
        dump_notes()
    else:
        walk(review_all="--all" in sys.argv)


if __name__ == "__main__":
    main()
