"""Fold one turn's event stream into one self-contained trace record."""

import json
import logging
import threading
import time
import uuid
from collections.abc import Collection
from datetime import date
from pathlib import Path

from ..events import Event
from . import lines

TRACE_DIR = Path("data/traces")
_lock = threading.Lock()  # a record is appended, and a chat's records erased, under it

# The turn's totals, carried by its `done` event: the turn loop's (`agent/engine.py`)
# cost and how the last call stopped, and the paid-model command's token counts and
# wall-clock time. Names ending in `_ms` go
# under `timings_ms`, the rest under `tokens`.
TOTALS = (
    "steps",
    "model_ms",
    "tools_ms",
    "total_ms",
    "input_tokens",
    "output_tokens",
    "stop_reason",
    "cut_off",
    "stopped",
)


def record_turn(
    user_msg: str, events: list[Event], *, thread_id: str | None = None
) -> dict:
    """The trace record of one turn of the thread `thread_id` (None for a turn of no
    thread: an eval's), which it carries, so the record goes with its thread
    (`erase_chat`). Every tool call and result is kept in full under `steps`, every
    model call's record under `model_calls`; the totals come from `done`. `model` is
    the model `done` names (the paid-model command names it), else the last model the
    turn's model calls name. Event kinds it does not know are ignored."""
    rec = {
        "turn_id": uuid.uuid4().hex[:12],
        "thread_id": thread_id,
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "query": user_msg,
        "model": None,
        "answer": "",
        "citations": [],
        "steps": [],  # tool calls and results, in order
        # one record per model call the turn made, in order: the gateway's numbers for
        # it (queue/load/read/write ms, first-token ms, tokens, window fill, stop
        # reason, cut-off) — never prompt or reply text
        "model_calls": [],
        "timings_ms": {},
        "tokens": {},
    }

    done = None
    for ev in events:
        if ev.kind == "compaction":
            rec["compaction"] = {
                key: val for key, val in ev.data.items() if key != "history"
            }
        elif ev.kind == "citations":
            rec["citations"] = ev.data["ids"]
        elif ev.kind == "tool_call":
            rec["steps"].append(
                {"type": "call", "tool": ev.text, "args": ev.data.get("args", {})}
            )
        elif ev.kind == "tool_result":
            rec["steps"].append(
                {"type": "result", "tool": ev.text, "result": ev.data.get("result", "")}
            )
        elif ev.kind == "model_call":
            rec["model_calls"].append(ev.data)
            # Every model call of a turn is labelled with the turn's id; the trace takes
            # the same id, so traces, per-call records and a wire tap all join.
            if ev.data.get("turn_id"):
                rec["turn_id"] = ev.data["turn_id"]
        elif ev.kind == "done":
            done = ev

    if done is not None:
        rec["answer"] = done.text
        for key in TOTALS:
            if key in done.data:
                bucket = "timings_ms" if key.endswith("_ms") else "tokens"
                rec[bucket][key] = done.data[key]
        rec["model"] = done.data.get("model")
    if rec["model"] is None:
        named = [call.get("model") for call in rec["model_calls"] if call.get("model")]
        rec["model"] = named[-1] if named else None
    return rec


def write_trace(record: dict) -> Path:
    path = TRACE_DIR / f"{date.today()}.jsonl"
    with _lock:
        TRACE_DIR.mkdir(parents=True, exist_ok=True)
        with path.open("a") as f:
            f.write(json.dumps(record) + "\n")
    return path


def erase_chat(thread_id: str, turn_ids: Collection[str]) -> None:
    """Take the records of the thread `thread_id` out of every daily file: those that
    carry its id, and those of its turns (`turn_ids`), which is how a record written
    without the thread's id is found. Raises OSError when a file can not be
    rewritten."""
    with _lock:
        for path in sorted(TRACE_DIR.glob("????-??-??.jsonl")):
            lines.drop(
                path,
                lambda record: (
                    record.get("thread_id") == thread_id
                    or record.get("turn_id") in turn_ids
                ),
            )


def erase_turns(turn_ids: Collection[str], since: date) -> None:
    """Take the records of the turns `turn_ids`, which began on the day `since`, out of
    the daily files. Raises OSError when a file can not be rewritten."""
    with _lock:
        for path in sorted(TRACE_DIR.glob("????-??-??.jsonl")):
            if path.stem >= since.isoformat():
                lines.drop(path, lambda record: record.get("turn_id") in turn_ids)


def capture(
    user_msg: str, events: list[Event], *, thread_id: str | None = None
) -> dict:
    """One call both surfaces make after a turn: fold, then persist. `thread_id` is the
    turn's thread (`record_turn`).

    Best-effort by contract: a trace is diagnostic, so nothing here may propagate and take
    down the turn — or, on a surface that saves chat history right after, the history itself.
    Any failure is logged and swallowed; the caller still gets whatever record was folded
    (its ``turn_id`` is what `erase_turns` finds it by).

    Memory is not written here — it is distilled from the whole conversation at thread
    retirement, not per turn."""
    rec: dict = {}
    try:
        rec = record_turn(user_msg, events, thread_id=thread_id)
        write_trace(rec)
    except Exception:
        logging.getLogger(__name__).exception("trace capture failed; turn not traced")
    return rec


def find_turn(turn_id: str) -> dict | None:
    """Look up a source turn in the daily chat traces."""
    for path in sorted(TRACE_DIR.glob("????-??-??.jsonl"), reverse=True):
        with path.open(encoding="utf-8") as traces:
            for line in traces:
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if record.get("turn_id") == turn_id:
                    return record
    return None
