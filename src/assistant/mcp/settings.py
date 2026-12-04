"""What the door connects to: the outside servers (`Server`), what each one offers the
model (`Definition`, one `Entry` per tool), read from the connections file (`load`).

An entry is ours, not the server's: the name and description the model reads, the
arguments it may fill, the values always sent, and the labels the safety rules read. The
labels a missing setting gives are the cautious ones: the user is asked first, and the
result is text written by others.
"""

import dataclasses
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from assistant.tools import registry

CONNECTIONS_PATH = Path(
    os.environ.get("ASSISTANT_CONNECTIONS", "data/connections.json")
)
DEFINITIONS_DIR = Path(__file__).with_name("definitions")

_ENTRY_NAME = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
# A server's name is also a file name (its log) and a definition's name a file in
# `DEFINITIONS_DIR`: neither may reach outside its folder.
_FILE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
_FIELD_PATH = re.compile(r"[^.]+(?:\.[^.]+)*")  # field names joined by dots


@dataclass(frozen=True)
class Entry:
    """One tool the model may call, over one tool of the server."""

    name: str  # what the model sees
    tool: str  # the server's tool
    description: str  # what the model reads to choose it
    parameters: dict  # the JSON schema of the arguments the model may fill
    constants: dict = field(default_factory=dict)  # always sent, over the model's
    asks: bool = True
    outside_text: bool = True
    recipients: tuple[str, ...] = ()  # the arguments that hold addresses
    destroys: bool = False
    trust_changing: bool = False
    reviewed: str | None = None  # the server tool's fingerprint when it was reviewed
    omit: tuple[str, ...] = ()  # result fields left out (see `entries.leave_out`)


@dataclass(frozen=True)
class Definition:
    """For one service, the entries the model is offered."""

    service: str
    entries: tuple[Entry, ...]
    before: str | None = None  # the built-in tool the entries sit before on the menu


@dataclass(frozen=True)
class Server:
    """How to reach one server that implements a definition: a local child process
    (`command`) or a remote address (`url`), never both. A remote server with
    `sign_in_scopes` needs an OAuth sign-in (`mcp.signin`) for those scopes; what the
    sign-in holds is kept in the Keychain, never here."""

    name: str
    definition: Definition
    command: str | None = None
    args: tuple[str, ...] = ()
    env: dict = field(default_factory=dict)
    cwd: str | None = None
    url: str | None = None
    call_seconds: float = 20.0
    connect_seconds: float = 10.0
    sign_in_scopes: tuple[str, ...] = ()


_SERVER_KEYS = {
    "definition",
    "command",
    "args",
    "env",
    "cwd",
    "url",
    "call_seconds",
    "connect_seconds",
    "sign_in",
}
_DEFINITION_KEYS = {"service", "before", "entries"}
_ENTRY_KEYS = {
    "name",
    "tool",
    "description",
    "parameters",
    "constants",
    "asks",
    "outside_text",
    "recipients",
    "destroys",
    "trust_changing",
    "reviewed",
    "omit",
}
_LABELS = ("asks", "outside_text", "destroys", "trust_changing")


class _Fault(Exception):
    """A structural fault: the whole server is skipped. Its message is the sentence."""


def load(path: Path | None = None) -> tuple[list[Server], list[str]]:
    """The servers of the connections file at `path` (`CONNECTIONS_PATH` when None),
    and each thing wrong with it as one plain sentence. Never raises.

    A missing file is no servers and no problem. A structural fault skips its whole
    server (the file, when the fault is the file's). An entry whose name clashes, with
    a built-in tool or with an entry of a server earlier in the file, is dropped alone.
    """
    path = CONNECTIONS_PATH if path is None else path
    try:
        text = path.read_text()
    except FileNotFoundError:
        return [], []
    except OSError as exc:
        return [], [f"The connections file {path} could not be read ({exc.strerror})."]
    try:
        data = json.loads(text)
    except ValueError as exc:
        return [], [f"The connections file {path} is not valid JSON ({exc})."]
    if not isinstance(data, dict) or "servers" not in data:
        return [], [f'The connections file {path} has no "servers" object.']
    unknown = sorted(set(data) - {"servers"})
    if unknown:
        return [], [f"The connections file {path} has an unknown key {unknown[0]!r}."]
    if not isinstance(data["servers"], dict):
        return [], [f'The connections file {path} has no "servers" object.']

    servers: list[Server] = []
    problems: list[str] = []
    taken = {tool.name: "a built-in tool" for tool in registry.BUILT_IN}
    for name, settings in data["servers"].items():
        try:
            server = _server(name, settings)
        except _Fault as fault:
            problems.append(f"The server {name!r} was skipped: {fault}")
            continue
        kept = []
        for entry in server.definition.entries:
            if entry.name in taken:
                problems.append(
                    f"The entry {entry.name!r} of the server {name!r} was dropped: "
                    f"its name is taken by {taken[entry.name]}."
                )
                continue
            taken[entry.name] = f"the server {name!r}"
            kept.append(entry)
        definition = dataclasses.replace(server.definition, entries=tuple(kept))
        servers.append(dataclasses.replace(server, definition=definition))
    return servers, problems


def _object(value: object, what: str) -> dict:
    if not isinstance(value, dict):
        raise _Fault(f"{what} is not an object.")
    return value


def _keys(value: dict, allowed: set[str], required: set[str], what: str) -> None:
    unknown = sorted(set(value) - allowed)
    if unknown:
        raise _Fault(f"{what} has an unknown key {unknown[0]!r}.")
    missing = sorted(required - set(value))
    if missing:
        raise _Fault(f"{what} has no {missing[0]!r}.")


def _text(value: object, what: str) -> str:
    if not isinstance(value, str):
        raise _Fault(f"{what} is not text.")
    return value


def _seconds(value: object, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float) or value <= 0:
        raise _Fault(f"{what} is not a number of seconds above zero.")
    return float(value)


def _server(name: str, settings: object) -> Server:
    if not _FILE_NAME.match(name):
        raise _Fault("its name may hold only letters, digits, '-' and '_'.")
    settings = _object(settings, "its settings")
    _keys(settings, _SERVER_KEYS, {"definition"}, "its settings")
    if ("command" in settings) == ("url" in settings):
        raise _Fault('it needs either a "command" or a "url", not both or neither.')
    command = url = cwd = None
    if "command" in settings:
        command = _text(settings["command"], "its command")
    if "url" in settings:
        url = _text(settings["url"], "its url")
    args = settings.get("args", [])
    if not isinstance(args, list) or not all(isinstance(a, str) for a in args):
        raise _Fault("its args are not a list of text.")
    env = _object(settings.get("env", {}), "its env")
    if not all(isinstance(v, str) for v in env.values()):
        raise _Fault("its env holds a value that is not text.")
    if "cwd" in settings:
        cwd = _text(settings["cwd"], "its cwd")
    scopes = ()
    if "sign_in" in settings:
        if url is None:
            raise _Fault('its "sign_in" is only for a server with a "url".')
        scopes = _scopes(settings["sign_in"])
    return Server(
        name=name,
        definition=_definition(settings["definition"]),
        command=command,
        args=tuple(args),
        env=dict(env),
        cwd=cwd,
        url=url,
        call_seconds=_seconds(settings.get("call_seconds", 20.0), "its call_seconds"),
        connect_seconds=_seconds(
            settings.get("connect_seconds", 10.0), "its connect_seconds"
        ),
        sign_in_scopes=scopes,
    )


def _scopes(value: object) -> tuple[str, ...]:
    """The scopes of a server's `sign_in`: one or more, each text without spaces."""
    sign_in = _object(value, "its sign_in")
    _keys(sign_in, {"scopes"}, {"scopes"}, "its sign_in")
    scopes = sign_in["scopes"]
    whole = isinstance(scopes, list) and all(
        isinstance(s, str) and s and not any(c.isspace() for c in s) for s in scopes
    )
    if not whole or not scopes:
        raise _Fault(
            "its sign_in scopes are not a list of one or more scopes (text without "
            "spaces)."
        )
    return tuple(scopes)


def definition(name: str) -> Definition:
    """The definition named `name` (its file in `DEFINITIONS_DIR`), for a server the
    assistant sets up itself (`mcp.demo`). A definition that can not be used raises
    `ValueError`, its message the sentence a connections file would get."""
    try:
        return _definition(name)
    except _Fault as fault:
        raise ValueError(f"The definition {name!r} can not be used: {fault}") from None


def _definition(value: object) -> Definition:
    if isinstance(value, str):
        if not _FILE_NAME.match(value):
            raise _Fault(f"its definition {value!r} is not a definition's name.")
        path = DEFINITIONS_DIR / f"{value}.json"
        try:
            value = json.loads(path.read_text())
        except OSError:
            raise _Fault(f"its definition {value!r} has no file {path}.") from None
        except ValueError as exc:
            raise _Fault(
                f"its definition file {path} is not valid JSON ({exc})."
            ) from None
    definition = _object(value, "its definition")
    _keys(definition, _DEFINITION_KEYS, {"service", "entries"}, "its definition")
    service = _text(definition["service"], "its definition's service")
    before = definition.get("before")
    if before is not None:
        before = _text(before, "its definition's before")
    entries = definition["entries"]
    if not isinstance(entries, list):
        raise _Fault("its definition's entries are not a list.")
    return Definition(service, tuple(_entry(e) for e in entries), before)


def _entry(value: object) -> Entry:
    entry = _object(value, "an entry")
    name = entry.get("name")
    what = f"the entry {name!r}" if isinstance(name, str) else "an entry"
    _keys(entry, _ENTRY_KEYS, {"name", "tool", "description", "parameters"}, what)
    name = _text(name, f"{what}'s name")
    if not _ENTRY_NAME.match(name):
        raise _Fault(
            f"{what} has a name that is not lower-case letters, digits and '_' "
            "(starting with a letter, at most 64)."
        )
    tool = _text(entry["tool"], f"{what}'s tool")
    description = _text(entry["description"], f"{what}'s description")
    if not description.strip():
        raise _Fault(f"{what} has an empty description.")
    parameters = entry["parameters"]
    properties = _object_schema(parameters, what)
    constants = _object(entry.get("constants", {}), f"{what}'s constants")
    both = sorted(set(constants) & set(properties))
    if both:
        raise _Fault(f"{what} has {both[0]!r} both as a parameter and as a constant.")
    recipients = entry.get("recipients", [])
    if not isinstance(recipients, list) or not all(
        isinstance(r, str) for r in recipients
    ):
        raise _Fault(f"{what}'s recipients are not a list of names.")
    for recipient in recipients:
        if recipient not in properties and recipient not in constants:
            raise _Fault(
                f"{what} names the recipient {recipient!r}, which is neither a "
                "parameter nor a constant."
            )
    labels = {}
    for label in _LABELS:
        if label in entry:
            if not isinstance(entry[label], bool):
                raise _Fault(f"{what}'s {label} is not true or false.")
            labels[label] = entry[label]
    reviewed = entry.get("reviewed")
    if reviewed is not None:
        reviewed = _text(reviewed, f"{what}'s reviewed")
    omit = entry.get("omit", [])
    if not isinstance(omit, list) or not all(
        isinstance(path, str) and _FIELD_PATH.fullmatch(path) for path in omit
    ):
        raise _Fault(
            f"{what}'s omit is not a list of field paths (names joined by dots)."
        )
    return Entry(
        name=name,
        tool=tool,
        description=description,
        parameters=parameters,
        constants=dict(constants),
        recipients=tuple(recipients),
        reviewed=reviewed,
        omit=tuple(omit),
        **labels,
    )


def _object_schema(parameters: object, what: str) -> dict:
    """The properties of `parameters`, which must be a JSON schema of an object."""
    if not isinstance(parameters, dict) or parameters.get("type") != "object":
        raise _Fault(f"{what}'s parameters are not the schema of an object.")
    properties = parameters.get("properties", {})
    if not isinstance(properties, dict) or not all(
        isinstance(p, dict) for p in properties.values()
    ):
        raise _Fault(f"{what}'s parameters have properties that are not schemas.")
    required = parameters.get("required", [])
    if not isinstance(required, list) or not all(
        isinstance(r, str) and r in properties for r in required
    ):
        raise _Fault(f"{what}'s parameters require a name they do not hold.")
    return properties
