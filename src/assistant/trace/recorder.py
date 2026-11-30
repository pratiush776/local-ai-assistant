"""Fold one turn's event stream into one self-contained trace record."""

import json
import logging
import time
import uuid
from datetime import date
from pathlib import Path

from ..events import Event
from ..knowledge import rag

TRACE_DIR = Path("data/traces")
CHUNKS_FILE = TRACE_DIR / "chunks.jsonl"


def record_turn(user_msg: str, events: list[Event]) -> dict:
    # record shape
    rec = {
        "turn_id": uuid.uuid4().hex[:12],
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "query": user_msg,
        "route": None,
        "label": None,
        "model": None,
        "retrieved": [],
        "kept": [],
        "answer": "",
        "not_found": False,
        "citations": [],
        "steps": [],  # agent tool calls/results, in order
        # one record per model call the agent loop made, in order: the gateway's numbers
        # for it (queue/load/read/write ms, first-token ms, tokens, window fill, stop
        # reason, cut-off) — never prompt or reply text
        "model_calls": [],
        "timings_ms": {},
        "tokens": {},
    }

    # fold each ecent into the record
    for ev in events:
        if ev.kind == "route":
            rec["route"] = ev.data["route"]
            rec["label"] = ev.data["label"]
        elif ev.kind == "compaction":
            rec["compaction"] = {
                key: val for key, val in ev.data.items() if key != "history"
            }
        elif ev.kind == "retrieval":
            rec["retrieved"] = ev.data["chunks"]
            # A chunk surfaced in a retrieval event IS a kept passage unless it marks
            # itself otherwise: the fact path emits only the evidence it kept. Default True.
            # (Was `c["kept"]`, which KeyError'd on that event shape — and because capture
            # ran before the GUI's history save, that error discarded the whole turn.)
            rec["kept"] = [c["id"] for c in ev.data["chunks"] if c.get("kept", True)]
        elif ev.kind == "memory_recall":
            rec["memory_recall"] = ev.data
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
            # The turn handler labels every model call with the turn's id; the trace
            # takes the same id, so traces, per-call records and a wire tap all join.
            if ev.data.get("turn_id"):
                rec["turn_id"] = ev.data["turn_id"]
        elif ev.kind == "timing":
            for key, val in ev.data.items():
                bucket = "timings_ms" if key.endswith("_ms") else "tokens"
                rec[bucket][key] = val
        elif ev.kind == "done":
            rec["answer"] = ev.text
            rec["model"] = ev.data.get("model")
            rec["not_found"] = ev.data.get("not_found", False)
    if not any(ev.kind == "timing" for ev in events):
        _fold_loop_totals(rec, events)
    return rec


# What the turn loop's `done` carries that the old path sent in its `timing` event.
LOOP_TOTALS = (
    "steps",
    "model_ms",
    "tools_ms",
    "input_tokens",
    "output_tokens",
    "stop_reason",
    "cut_off",
    "stopped",
)


def _fold_loop_totals(rec: dict, events: list[Event]) -> None:
    """A turn of the turn loop (`agent/engine.py`) sends no `timing` event: its totals
    ride on `done`. They go where the old path's `timing` put them (`*_ms` under
    `timings_ms`, the rest under `tokens`), and the model, which the loop's `done` does
    not name, is the one its model calls name. A turn of the old path always sends a
    `timing` event and never comes here."""
    done = next((ev for ev in reversed(events) if ev.kind == "done"), None)
    if done is None:
        return
    for key in LOOP_TOTALS:
        if key in done.data:
            bucket = "timings_ms" if key.endswith("_ms") else "tokens"
            rec[bucket][key] = done.data[key]
    if rec["model"] is None:
        named = [call.get("model") for call in rec["model_calls"] if call.get("model")]
        rec["model"] = named[-1] if named else None


def write_trace(record: dict) -> Path:
    TRACE_DIR.mkdir(parents=True, exist_ok=True)
    path = TRACE_DIR / f"{date.today()}.jsonl"
    with path.open("a") as f:
        f.write(json.dumps(record) + "\n")
    return path


# ---------- glue: content-addressed chunk-text sidecar ----------
def _seen_cids() -> set[str]:
    """Chunk ids already frozen in the sidecar (so we never write one twice)."""
    if not CHUNKS_FILE.exists():
        return set()
    with CHUNKS_FILE.open() as f:
        return {json.loads(line)["cid"] for line in f if line.strip()}


def write_chunks(cids: list[str]) -> None:
    """Freeze full text for any not-yet-stored cid. Idempotent: because a cid IS
    the content hash, the same chunk is written exactly once, ever."""
    new = [c for c in cids if c not in _seen_cids()]
    if not new:
        return
    texts = rag.texts_for_chunks(new)
    TRACE_DIR.mkdir(parents=True, exist_ok=True)
    with CHUNKS_FILE.open("a") as f:
        for cid in new:
            if cid in texts:
                f.write(json.dumps({"cid": cid, "text": texts[cid]}) + "\n")


def capture(user_msg: str, events: list[Event]) -> dict:
    """One call both surfaces make after a turn: fold -> persist -> freeze text.

    Best-effort by contract: a trace is diagnostic, so nothing here may propagate and take
    down the turn — or, on a surface that saves chat history right after, the history itself.
    Any failure is logged and swallowed; the caller still gets whatever record was folded.

    Memory is no longer written here — it is distilled from the whole conversation at
    thread retirement (Step 3), not per turn."""
    rec: dict = {}
    try:
        rec = record_turn(user_msg, events)
        write_trace(rec)
        write_chunks([c["id"] for c in rec["retrieved"]])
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
