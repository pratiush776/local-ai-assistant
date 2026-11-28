"""Capture the eight current-chat pilot cases for rubric review.

Run from the repository root: python -m assistant.evals.product_pilot
"""

import json
import threading
from contextlib import ExitStack
from datetime import datetime
from functools import partial
from pathlib import Path
from time import perf_counter
from unittest.mock import patch

from ..agent import loop, tools
from ..knowledge import rag
from ..memory.store import recall
from ..respond import PRIMARY_LOCAL_MODEL, respond, respond_resume
from ..retrieval import sqlite
from ..trace.recorder import record_turn
from .agent_eval import SEED_REMINDER
from .memory_eval import _parse_date, _replay_sqlite

CASES = Path("data/assets/evals/product_cases_v1.jsonl")


def prepare_memory(case, directory, stack):
    probes = json.loads(Path(case["source_file"]).read_text())
    probe = next(row for row in probes if row["question_id"] == case["source_key"])
    started = perf_counter()
    _, writes, errors = _replay_sqlite(probe, directory, PRIMARY_LOCAL_MODEL)
    today = _parse_date(probe["question_date"]).date().isoformat()
    system = loop.AGENT_SYSTEM.replace(tools.PERSONA_TODAY, today)
    stack.enter_context(
        patch.object(loop, "AGENT_SYSTEM", system.replace("Emma", "the user"))
    )
    stack.enter_context(patch.object(tools, "PERSONA_TODAY", today))
    stack.enter_context(patch.object(tools, "CALENDAR_SEED", directory / "no-calendar"))
    stack.enter_context(patch.object(tools, "_inbox", return_value=[]))
    stack.enter_context(patch.object(tools, "_files", return_value=[]))
    stack.enter_context(patch.object(sqlite, "DB_PATH", directory / "empty-files.db"))
    stack.enter_context(patch.object(sqlite, "_local", threading.local()))
    return {
        "writes": writes,
        "errors": errors,
        "seconds": round(perf_counter() - started, 3),
    }


def reminders(db):
    return [
        list(row) for row in db.execute("SELECT text,date FROM reminders ORDER BY id")
    ]


def replay(case, directory):
    directory.mkdir()
    with ExitStack() as stack:
        preparation = None
        if case["fixture"].startswith("memory:"):
            preparation = prepare_memory(case, directory, stack)
        db = stack.enter_context(tools.temporary_database())
        if case["fixture"] == "emma-one-reminder":
            with db:
                db.execute(
                    "INSERT INTO reminders (text,date) VALUES (?,?)", SEED_REMINDER
                )
        reader = partial(recall, path=directory / "case.db")
        stack.enter_context(patch("assistant.respond.recall", reader))
        before = reminders(db)
        started = perf_counter()
        events = list(respond(case["request"], [], use_memory=True))
        approvals = []
        pause = next((e for e in events if e.kind == "approval_request"), None)
        if pause:
            args = pause.data["args"]
            approved = (
                case.get("decision") == "approve"
                and pause.text == "add_reminder"
                and args.get("date") == "2024-05-17"
                and "dentist" in args.get("text", "").lower()
                and "call" in args.get("text", "").lower()
            )
            approvals.append(
                {
                    "name": pause.text,
                    "args": args,
                    "approved": approved,
                    "reminders_before_decision": reminders(db),
                }
            )
            events.extend(
                respond_resume(
                    pause.data["state"],
                    pause.text,
                    args,
                    approved,
                    tainted=pause.data.get("tainted", False),
                    resume=pause.data.get("resume"),
                )
            )
        elapsed = perf_counter() - started
        after = reminders(db)
        passages = []
        for event in events:
            if event.kind == "citations":
                ids = event.data["ids"]
                sources = rag.sources_for_chunks(ids)
                passages = [
                    {"id": cid, "source": sources.get(cid), "text": text}
                    for cid, text in zip(ids, event.data["texts"], strict=True)
                ]
        return {
            "case": case["id"],
            "model": PRIMARY_LOCAL_MODEL,
            "elapsed_s": round(elapsed, 3),
            "memory_preparation": preparation,
            "approvals": approvals,
            "reminders_before": before,
            "reminders_after": after,
            "last_event": events[-1].kind,
            "passages": passages,
            "trace": record_turn(case["request"], events),
        }


def main():
    folder = Path("data/evals") / datetime.now().strftime(
        "product-pilot-%Y%m%dT%H%M%S%f"
    )
    folder.mkdir(parents=True)
    print(folder, flush=True)
    for line in CASES.read_text().splitlines():
        case = json.loads(line)
        if case["split"] == "pilot":
            result = replay(case, folder / case["id"])
            (folder / case["id"] / "result.json").write_text(
                json.dumps(result, indent=2)
            )
            print(
                case["id"],
                result["elapsed_s"],
                result["trace"]["answer"][:160],
                flush=True,
            )


if __name__ == "__main__":
    main()
