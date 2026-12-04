"""The `connections` command: how the outside servers are doing (`status`), a draft
definition of a server's tools for a person to review (`inspect`), and the sign-in of a
server that needs one (`login`, `logout`)."""

import argparse
import getpass
import json
import sys
import time

from assistant import mcp
from assistant.mcp import hub, keychain, signin
from assistant.mcp.keychain import KeychainProblem
from assistant.mcp.settings import Server


def status() -> int:
    """Start the door, wait for every server's first connect (at most the longest
    connect deadline), print each server's state and each entry's, and the problems
    the settings have; then stop."""
    servers, _ = mcp.servers()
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
    servers, _ = mcp.servers()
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


def _signing_in(name: str) -> Server | None:
    """The server `name` of the settings when it is one that signs in; else None,
    after saying why."""
    servers, _ = mcp.servers()
    server = next((s for s in servers if s.name == name), None)
    if server is None:
        print(f"No server {name!r} is in the settings.", file=sys.stderr)
        return None
    if server.url is None or not server.sign_in_scopes:
        print(
            f"{name} has no sign-in: only a server with a url and sign_in scopes in "
            "the settings has one.",
            file=sys.stderr,
        )
        return None
    return server


def login(name: str) -> int:
    """Sign in to the server `name` in the browser and keep the sign-in in the
    Keychain. The OAuth client's id and secret are asked for when the Keychain does
    not hold them yet (the secret without showing it)."""
    server = _signing_in(name)
    if server is None:
        return 1
    try:
        kept = keychain.read(name)
    except KeychainProblem as problem:
        print(f"{name} is not signed in: {problem}.", file=sys.stderr)
        return 1
    if kept is None:
        client_id = input("Client ID: ").strip()
        client_secret = getpass.getpass("Client secret: ").strip()
    else:
        client_id = kept.client.client_id
        client_secret = kept.client.client_secret or ""
    if not client_id or not client_secret:
        print(f"{name} is not signed in: a client ID and secret are needed.")
        return 1
    outcome = signin.login(server, client_id, client_secret)
    print(outcome.said)
    return 0 if outcome.ok else 1


def logout(name: str) -> int:
    """Revoke the sign-in of the server `name` and remove it from the Keychain."""
    server = _signing_in(name)
    if server is None:
        return 1
    outcome = signin.logout(server)
    print(outcome.said)
    return 0 if outcome.ok else 1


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
    logging_in = commands.add_parser("login", help="sign in to a server in the browser")
    logging_in.add_argument("name", help="the server's name in the settings")
    logging_out = commands.add_parser(
        "logout", help="revoke a server's sign-in and forget it"
    )
    logging_out.add_argument("name", help="the server's name in the settings")
    args = parser.parse_args(argv)
    if args.command == "status":
        return status()
    if args.command == "login":
        return login(args.name)
    if args.command == "logout":
        return logout(args.name)
    return inspect(args.name)
