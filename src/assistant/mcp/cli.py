"""The `connections` command: how the outside servers are doing (`status`), and a draft
definition of a server's tools for a person to review (`inspect`)."""

import argparse
import json
import sys
import time

from assistant import mcp
from assistant.mcp import hub, settings


def status() -> int:
    """Start the door, wait for every server's first connect (at most the longest
    connect deadline), print each server's state and each entry's, and the problems
    the settings have; then stop."""
    servers, _ = settings.load()
    problems = mcp.start()
    try:
        deadline = time.monotonic() + max(
            (s.connect_seconds for s in servers), default=0.0
        )
        while time.monotonic() < deadline and any(
            s.state == "starting" for s in mcp.status()
        ):
            time.sleep(0.1)
        shown = mcp.status()
        if not shown:
            print("No servers are set up.")
        for server in shown:
            line = f"{server.name}: {server.state}"
            if server.reason:
                line += f" ({server.reason})"
            print(f"{line} since {server.since:%Y-%m-%d %H:%M:%S %Z}")
            for entry in server.entries:
                said = "on" if entry.on else f"off ({entry.reason})"
                if entry.changed_since_review:
                    said += ", changed since review"
                print(f"  {entry.name}: {said}")
        if problems:
            print("Problems in the settings:")
            for problem in problems:
                print(f"  {problem}")
    finally:
        mcp.stop()
    return 0


def inspect(name: str) -> int:
    """Print a draft definition of every tool the server `name` lists, with the
    cautious labels and each tool's fingerprint as `reviewed`. Writes no file and
    switches nothing on."""
    servers, _ = settings.load()
    server = next((s for s in servers if s.name == name), None)
    if server is None:
        print(f"No server {name!r} is in the settings.", file=sys.stderr)
        return 1
    try:
        listed = hub.list_tools(server)
    except Exception as exc:  # noqa: BLE001 — said in plain words, nothing to undo
        print(f"{name} could not be reached ({type(exc).__name__}).", file=sys.stderr)
        return 1
    draft = {
        "service": name,
        "entries": [
            {
                "name": tool.name,
                "tool": tool.name,
                "description": tool.description or "",
                "parameters": tool.input_schema,
                "constants": {},
                "asks": True,
                "outside_text": True,
                "reviewed": hub.fingerprint(tool),
            }
            for tool in listed
        ],
    }
    print(json.dumps(draft, indent=2, ensure_ascii=False))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="connections", description="The outside servers the assistant connects to."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("status", help="how each server and its tools are doing")
    inspecting = commands.add_parser(
        "inspect", help="print a draft definition of a server's tools"
    )
    inspecting.add_argument("name", help="the server's name in the settings")
    args = parser.parse_args(argv)
    if args.command == "status":
        return status()
    return inspect(args.name)
