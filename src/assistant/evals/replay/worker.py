"""The worker: one assistant process for one thread run.

    python -m assistant.evals.replay.worker --thinking off

Started by the parent (hermetic.WorkerDriver) with the scratch tree as its working
directory and a prepared environment. It builds the driver (contract.py), then answers
one JSON command per line on standard input with one JSON reply per line on standard
output:

    {"op": "open", "thread_id": ..., "history": [...] | null}  ->  {"ok": true}
    {"op": "send", "thread_id": ..., "text": ..., "approval": "approve" | "deny"}
                                                   ->  {"ok": true, "result": {TurnResult}}
    {"op": "close"}                                             ->  (the worker exits)

Anything the backend prints goes to the log, never into that stream: the first thing the
worker does is keep the real standard output for itself and point file descriptor 1 at
standard error.

Mail is read through the door from the Gmail double over the scratch tree's demo
mailbox, on the day the worker's environment pins, for the worker's whole life: a
worker never reads the user's own connections.
"""

import argparse
import json
import os
import sys
import traceback
from pathlib import Path

from gmail_double.mailbox import message_id

from ... import mcp
from ...mcp import demo
from ...tools.tool import ToolResult
from . import contract, threads
from .driver import THINKING_SETTINGS
from .hermetic import NetworkGuard
from .webfixtures import WebFixtures

# ------------------- are the labels true against the tools? -------------------
# evidence type -> (the tool a look-up of that kind uses, its arguments)
_LOOKUPS = {
    "calendar_day": lambda item, question: ("list_events", {"date": item["date"]}),
    "calendar_event": lambda item, question: ("find_event", {"title": item["title"]}),
    "unread_emails": lambda item, question: ("find_emails", {"which": "unread"}),
    # an email is opened as read_email opens one (`_opened`), by its id here: the
    # check has no list on a screen for a number to name
    "email": lambda item, question: ("read_email", {"id": message_id(item["id"])}),
    "email_search": lambda item, question: ("find_emails", {"words": item["query"]}),
    "reminders": lambda item, question: ("list_reminders", {}),
    "web_page": lambda item, question: ("web_fetch", {"url": item["url"]}),
    "web_search": lambda item, question: ("web_search", {"query": item["query"]}),
    # files and documents are reached by searching with the user's own words
    "file": lambda item, question: ("deep_search", {"query": question}),
    "document": lambda item, question: ("deep_search", {"query": question}),
}


def _opened(id: str) -> ToolResult:
    """The email `id` as `read_email` gives it, its text read by Mail's open item (the
    same text, `mcp.shapers.gmail.opened`); a failed result when it can not be
    opened."""
    from ... import app_view, mail_view

    try:
        opened = mail_view.PROVIDER.open(id)
    except (app_view.NotFound, app_view.NotConnected, app_view.Unreachable) as exc:
        return ToolResult(f"email {id} could not be opened: {exc!r}", failed=True)
    return ToolResult(opened["text"])


def _listed(text: str, data: dict) -> str:
    """A list tool's result as the model reads it: its text, then the rows it showed."""
    from ...agent import snapshot

    shown = snapshot.from_tool("", data["shown"])
    return f"{text}\n\n{snapshot.render(shown).text}"


def check_labels_with_tools(threads: list, matches) -> list[dict]:
    """Run every read turn's look-up through the backend's own tools, one row per
    look-up.

    threads.verify_labels reasons from the persona files; this asks the code that will
    actually answer. A look-up is `ok` when what the model reads of the tool's output
    holds every answer string the label names (for a list of emails: its rows, as the
    model reads them beside the result) — or, for a file or
    document (whose stored passages are worded differently from the source file), when
    the search over all files, given the user's own question, returns at least one
    passage from that file. Call it inside a scratch tree after `contract.bootstrap`;
    file look-ups need the embedding model."""
    from ...knowledge import rag
    from ...tools import registry

    rows = []
    for thread in threads:
        for number, turn in enumerate(thread.turns, 1):
            if not turn.needs_tool or turn.write is not None:
                continue
            for item in turn.evidence:
                tool, arguments = _LOOKUPS[item["type"]](item, turn.user)
                row = {
                    "thread": thread.id,
                    "turn": number,
                    "evidence": item["type"],
                    "tool": tool,
                    "ok": False,
                    "detail": "",
                }
                rows.append(row)
                if item["type"] == "email":
                    output = _opened(arguments["id"])
                else:
                    output = registry.run(tool, arguments)
                text = str(output)
                if tool == "find_emails" and not output.failed and output.data:
                    text = _listed(text, output.data)
                if output.failed:  # a failed look-up is a row
                    row["detail"] = text[:200]
                    continue
                if item["type"] in ("file", "document"):
                    found = getattr(output, "data", None) or {}
                    ids = [e.id for e in found.get("evidence", [])]
                    sources = rag.sources_for_chunks(ids) if ids else {}
                    ranks = [
                        rank
                        for rank, chunk in enumerate(ids, 1)
                        if str(sources.get(chunk, "")).endswith("/" + item["name"])
                    ]
                    row["ok"] = bool(ranks)
                    row["detail"] = (
                        f"{len(ranks)} of {len(ids)} passages are from {item['name']} "
                        f"(best rank {ranks[0]}); {len(text)} characters returned"
                        if ranks
                        else f"none of {len(ids)} passages is from {item['name']}"
                    )
                    continue
                if item["type"] == "email_search":
                    # an answer may sit past a preview: open each email the search showed
                    shown = (output.data or {}).get("shown", {}).get("rows", [])
                    for ref, _ in shown:
                        text += "\n" + str(_opened(ref.id))
                if item["type"] == "web_search":
                    # an answer may sit on a result's page rather than in its snippet
                    for line in text.splitlines():
                        if line.startswith("http"):
                            page = registry.run("web_fetch", {"url": line})
                            text += "\n" + str(page)
                missing = [a for a in item.get("answer", []) if not matches(a, text)]
                row["ok"] = not missing
                row["detail"] = (
                    f"missing {missing}" if missing else f"{len(text)} characters"
                )
    return rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="assistant.evals.replay.worker")
    parser.add_argument("--web-fixtures", type=Path, default=None)
    parser.add_argument(
        "--thinking",
        default="off",
        choices=THINKING_SETTINGS,
        help="the loop's thinking level for this run",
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
    with mcp.connected([demo.gmail()]):
        return _serve(args, web, guard, reply)


def _serve(args: argparse.Namespace, web: WebFixtures, guard: NetworkGuard, reply):
    """Build the driver, then check the labels or answer commands until `close`."""
    driver, info = contract.bootstrap(web, thinking=args.thinking)
    if args.check_labels:
        scripted = [
            t
            for t in threads.load_all().values()
            if t.today == os.environ["ASSISTANT_TODAY"]
        ]
        reply({"rows": check_labels_with_tools(scripted, threads.matches)})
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
