"""The `connections` command: how the outside servers are doing (`status`), a draft
definition of a server's tools for a person to review (`inspect`), the sign-in of a
server that needs one (`login`, `logout`), and the user's own answer to a server that
asks before it gives their data out (`allow`)."""

import argparse
import asyncio
import functools
import getpass
import json
import sys
import time
from contextlib import AsyncExitStack
from typing import Any

import mcp_types as types
from anyio import BrokenResourceError, ClosedResourceError
from mcp import Client, InputRequiredRoundsExceededError, MCPError
from mcp_types import CONNECTION_CLOSED, INVALID_REQUEST, REQUEST_TIMEOUT
from pydantic import ValidationError

from assistant import mcp
from assistant.mcp import hub, keychain, signin
from assistant.mcp.entries import render
from assistant.mcp.keychain import KeychainProblem
from assistant.mcp.settings import Entry, Server, Withheld
from assistant.mcp.signin import NeedsSignIn

ATTEMPTS = 3  # tries at a valid choice before a server's question is declined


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
    """Revoke the sign-in of the server `name` and remove it from the Keychain, with
    its client: the next `login` asks for a client again."""
    server = _signing_in(name)
    if server is None:
        return 1
    outcome = signin.logout(server, keep_client=False)
    print(outcome.said)
    return 0 if outcome.ok else 1


def allow(name: str) -> int:
    """Connect to the server `name` once, ready to put the questions it asks to the
    user, and make the calls its definition's `allow` lists, in order, saying after
    each what came back. A server that holds the user's data back until they allow it
    asks them here. What it asks and what the user chooses are shown in the terminal
    and kept nowhere."""
    servers, _ = mcp.servers()
    server = next((s for s in servers if s.name == name), None)
    if server is None:
        print(f"No server {name!r} is in the settings.", file=sys.stderr)
        return 1
    if not server.definition.allow:
        print(f"{name} has nothing to allow.", file=sys.stderr)
        return 1
    return asyncio.run(_allow(server))


async def _allow(server: Server) -> int:
    asks = functools.partial(_ask, server.definition.service)
    async with AsyncExitStack() as stack:
        try:
            if server.sign_in_scopes and not await asyncio.to_thread(
                keychain.signed_in, server.name
            ):
                raise NeedsSignIn()
            # The deadline is the connect's only: a question waits for the person.
            async with asyncio.timeout(server.connect_seconds):
                client = await stack.enter_async_context(
                    Client(hub._target(server, stack, None), elicitation_callback=asks)
                )
        except Exception as exc:  # noqa: BLE001 — said in plain words, nothing to undo
            reason = hub._reason(exc, server)
            print(f"{server.name} could not be reached ({reason}).", file=sys.stderr)
            return 1
        entries = {entry.name: entry for entry in server.definition.entries}
        failed = False
        previous: Any = None  # the previous step's structured result
        for step in server.definition.allow:
            entry = entries.get(step.entry)
            if entry is None:  # dropped from the settings for its name
                print(f"{step.entry} was skipped: it is not in the settings' tools.")
                previous = None
                continue
            taken = {a: _at(previous, path) for a, path in step.from_previous.items()}
            missing = [a for a, value in taken.items() if value is None]
            arguments = {**step.arguments, **taken}
            if missing:
                print(
                    f"{entry.name} was skipped: nothing came back for its {missing[0]}."
                )
                previous = None
                continue
            # what `Hub._call` sends for the entry: the constants over the arguments
            arguments = {**arguments, **entry.constants}
            try:
                result = await client.call_tool(
                    entry.tool, arguments, read_timeout_seconds=server.call_seconds
                )
            except Exception as exc:  # noqa: BLE001 — said in plain words
                print(f"{entry.name} failed: {_failure(server, entry, exc)}")
                failed, previous = True, None
                continue
            if result.is_error:
                text = " ".join(str(render(result)).split())[: hub.ERROR_MOST]
                print(
                    f"{entry.name} failed: {server.name} answered with an error: {text}"
                )
                failed, previous = True, None
                continue
            previous = result.structured_content
            print(_came_back(entry, previous, server.definition.withheld))
    return 1 if failed else 0


async def _ask(service: str, context: Any, params: Any) -> types.ElicitResult:
    """Put the server's question to the user and send back their choice; any question
    that is not one choice from a list, or that can not be answered in a terminal,
    is declined. Nothing of it is logged."""
    question = _choices(params)
    if question is None or not sys.stdin.isatty():
        print(
            f"{service} asked a question that could not be answered here; it was declined."
        )
        return types.ElicitResult(action="decline")
    name, values, labels = question
    print(f"{service} asks:")
    print(_plain(params.message))
    for number, label in enumerate(labels, start=1):
        print(f"  {number}. {_plain(label)}")
    # `input` blocks: it waits on a thread of its own so the connection keeps running
    choice = await asyncio.to_thread(_choose, len(values))
    if choice is None:
        print("The question could not be answered here; it was declined.")
        return types.ElicitResult(action="decline")
    return types.ElicitResult(action="accept", content={name: values[choice]})


def _choices(params: Any) -> tuple[str, list[str], list[str]] | None:
    """The one question this command answers: a form whose schema requires exactly one
    property, which has a list of values to choose from. Gives the property's name,
    its values, and the words shown for them (the `enumNames` where given)."""
    if getattr(params, "mode", None) != "form":
        return None
    schema = params.requested_schema
    required = schema.get("required") if isinstance(schema, dict) else None
    properties = schema.get("properties") if isinstance(schema, dict) else None
    if not isinstance(required, list) or len(required) != 1:
        return None
    if not isinstance(properties, dict) or not isinstance(
        properties.get(required[0]), dict
    ):
        return None
    spec = properties[required[0]]
    values = spec.get("enum")
    if (
        not isinstance(values, list)
        or not values
        or not all(isinstance(v, str) for v in values)
    ):
        return None
    labels = spec.get("enumNames")
    if not (
        isinstance(labels, list)
        and len(labels) == len(values)
        and all(isinstance(label, str) for label in labels)
    ):
        labels = values
    return required[0], values, labels


def _choose(count: int) -> int | None:
    """The index the user chose of `count` numbered choices, or None at the end of
    input or after `ATTEMPTS` answers that are not one of the numbers."""
    for _ in range(ATTEMPTS):
        try:
            said = input(f"Your choice (1-{count}): ").strip()
        except EOFError:
            print()
            return None
        if said.isdigit() and 1 <= int(said) <= count:
            return int(said) - 1
        print(f"Answer with a number from 1 to {count}.")
    return None


def _plain(text: str) -> str:
    """`text` without the control characters a terminal would act on."""
    return "".join(c for c in text if c.isprintable() or c in "\n\t")


def _at(value: Any, path: str) -> Any:
    """The value at `path` (field names joined by dots) in `value`, a list on the way
    standing for its first item; None when nothing is there."""
    for name in path.split("."):
        while isinstance(value, list):
            value = value[0] if value else None
        value = value.get(name) if isinstance(value, dict) else None
    return value


def _came_back(entry: Entry, content: Any, withheld: Withheld | None) -> str:
    """What a step's result holds: how many items came back (the length of each list
    at its top), and how many are still withheld (the numbers in the field `withheld`
    names) when the definition says where a server tells that."""
    content = content if isinstance(content, dict) else {}
    held = None
    if withheld is not None:
        held = _total(content.get(withheld.field))
        content = {k: v for k, v in content.items() if k != withheld.field}
    count = sum(len(v) for v in content.values() if isinstance(v, list))
    items = {0: "no items", 1: "1 item"}.get(count, f"{count} items")
    said = f"{entry.name}: {items} came back"
    if held is None:
        return f"{said}."
    if held == 0:
        return f"{said} and none is withheld."
    return f"{said} and {held} {'is' if held == 1 else 'are'} still withheld."


def _total(value: Any) -> int:
    """The sum of the whole numbers anywhere in `value`."""
    if isinstance(value, bool):
        return 0
    if isinstance(value, int):
        return value
    if isinstance(value, dict):
        return sum(_total(v) for v in value.values())
    if isinstance(value, list):
        return sum(_total(v) for v in value)
    return 0


def _failure(server: Server, entry: Entry, exc: BaseException) -> str:
    """Why a step's call raised, in the hub's words for the same failure."""
    exc = hub._leaf(exc)
    if isinstance(exc, TimeoutError) or (
        isinstance(exc, MCPError) and exc.code == REQUEST_TIMEOUT
    ):
        return str(hub._timed_out(server, entry))
    closed = isinstance(exc, MCPError) and exc.code == CONNECTION_CLOSED
    if closed or isinstance(exc, ClosedResourceError | BrokenResourceError):
        return str(hub._lost(server, entry))
    if isinstance(exc, InputRequiredRoundsExceededError) or (
        isinstance(exc, MCPError) and exc.code == INVALID_REQUEST
    ):
        return f"{server.name} asked for something this assistant does not provide."
    if isinstance(exc, MCPError):
        return str(hub._refused(server, exc))
    if isinstance(exc, RuntimeError | ValidationError):
        return (
            f"{server.name} returned a result that does not match its own description."
        )
    return str(hub._failed(server, exc))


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
    allowing = commands.add_parser(
        "allow", help="answer a server's question before it gives your data out"
    )
    allowing.add_argument("name", help="the server's name in the settings")
    args = parser.parse_args(argv)
    if args.command == "status":
        return status()
    if args.command == "login":
        return login(args.name)
    if args.command == "logout":
        return logout(args.name)
    if args.command == "allow":
        return allow(args.name)
    return inspect(args.name)
