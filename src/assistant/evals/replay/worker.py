"""The worker: one assistant process for one thread run.

    python -m assistant.evals.replay.worker --driver today

Started by the parent (hermetic.WorkerDriver) with the scratch tree as its working
directory and a prepared environment. It builds the named driver, then answers one JSON
command per line on standard input with one JSON reply per line on standard output:

    {"op": "open", "thread_id": ..., "history": [...] | null}  ->  {"ok": true}
    {"op": "send", "thread_id": ..., "text": ..., "approval": "approve" | "deny"}
                                                   ->  {"ok": true, "result": {TurnResult}}
    {"op": "close"}                                             ->  (the worker exits)

Anything the backend prints goes to the log, never into that stream: the first thing the
worker does is keep the real standard output for itself and point file descriptor 1 at
standard error.
"""

import argparse
import json
import os
import sys
import traceback
from pathlib import Path

from . import contract, threads, today
from .hermetic import NetworkGuard
from .webfixtures import WebFixtures

# name -> a function (model_server_url, web_fixtures, *, thinking) -> (driver, info).
DRIVERS = {"today": today.bootstrap, "engine": contract.bootstrap}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="assistant.evals.replay.worker")
    parser.add_argument("--driver", default="today", choices=sorted(DRIVERS))
    parser.add_argument("--web-fixtures", type=Path, default=None)
    parser.add_argument(
        "--thinking",
        default="auto",
        choices=today.THINKING_SETTINGS,
        help="where the Settings switch for thinking effort is held for this run "
        "(the engine driver takes off, low or high)",
    )
    parser.add_argument(
        "--check-labels",
        action="store_true",
        help="run every scripted read turn's look-up through the tools, print the rows, exit",
    )
    args = parser.parse_args(argv)

    protocol = os.fdopen(os.dup(1), "w", encoding="utf-8")
    os.dup2(2, 1)
    sys.stdout = sys.stderr

    def reply(message: dict) -> None:
        protocol.write(json.dumps(message, ensure_ascii=False) + "\n")
        protocol.flush()

    guard = NetworkGuard().install()
    web = (
        WebFixtures.load(args.web_fixtures) if args.web_fixtures else WebFixtures.load()
    )
    driver, info = DRIVERS[args.driver](
        os.environ["ASSISTANT_MODEL_SERVER_URL"], web, thinking=args.thinking
    )
    if args.check_labels:
        scripted = [
            t
            for t in threads.load_all().values()
            if t.today == os.environ["ASSISTANT_TODAY"]
        ]
        reply({"rows": today.check_labels_with_tools(scripted, threads.matches)})
        return 0
    reply({"ready": True, "driver": driver.name, "info": info, "cwd": os.getcwd()})

    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            command = json.loads(line)
            op = command.get("op")
            if op == "close":
                break
            if op == "open":
                driver.open(command["thread_id"], command.get("history"))
                reply({"ok": True, "blocked_network": guard.blocked})
            elif op == "send":
                result = driver.send(
                    command["thread_id"], command["text"], command["approval"]
                )
                reply(
                    {
                        "ok": True,
                        "result": result.to_json(),
                        "blocked_network": guard.blocked,
                    }
                )
            else:
                reply({"ok": False, "error": f"unknown op {op!r}"})
        except Exception as exc:  # noqa: BLE001 — report it; the parent decides what next
            traceback.print_exc()
            reply({"ok": False, "error": f"{type(exc).__name__}: {exc}"})
    driver.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
