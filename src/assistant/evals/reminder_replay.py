"""Replay the same reminder lookup through chat and the agent.

Run from the repo root with python -m assistant.evals.reminder_replay.
"""

import json
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch

from ..agent import run_agent, tools
from ..mcp import client
from ..memory.store import recall
from ..respond import PRIMARY_LOCAL_MODEL, respond
from ..trace.recorder import record_turn
from .agent_eval import SEED_REMINDER

QUESTION = "do I have any reminders"


def main() -> None:
    for entry in ("chat", "agent"):
        with TemporaryDirectory() as folder, tools.temporary_database() as db:
            with db:
                db.execute(
                    "INSERT INTO reminders (text,date) VALUES (?,?)", SEED_REMINDER
                )
            # Keep the real memory reader, pointed at a fresh persona's memory.
            read_memory = partial(recall, path=Path(folder) / "assistant.db")
            with patch("assistant.respond.recall", read_memory):
                started = perf_counter()
                if entry == "chat":
                    stream = respond(QUESTION, [], use_memory=True)
                else:
                    stream = run_agent(QUESTION, [], client.SCHEMAS)
                events = list(stream)
                elapsed = round(perf_counter() - started, 3)

        trace = record_turn(QUESTION, events)
        print(
            json.dumps(
                {
                    "entry": entry,
                    "model": PRIMARY_LOCAL_MODEL,
                    "expected_reminder": SEED_REMINDER,
                    "elapsed_s": elapsed,
                    "route_decision": next(
                        (e.data for e in events if e.kind == "route"), None
                    ),
                    "awaiting_approval": any(
                        e.kind == "approval_request" for e in events
                    ),
                    "trace": trace,
                },
                ensure_ascii=False,
            ),
            flush=True,
        )


if __name__ == "__main__":
    main()
