"""The door: the assistant's client for outside servers that speak the Model Context
Protocol. The only code that knows the protocol; the rest of the assistant sees more
tools on its menu, each with our own labels.

`start` reads the settings (`servers`), puts every server's entries on the tool list
and starts one hub for the process; `stop` ends it; `status` says how each server and
entry is doing. `connected` does the same for a block of code (tests, evals).

Mail is read from the server named `gmail`. Until the settings name one, the Gmail
double over the demo mailbox stands in for it (`demo.gmail`); `mail_connected` says
whether the user's own Gmail is connected.
"""

import atexit
import logging
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from assistant.mcp import demo, entries, keychain, settings
from assistant.mcp.hub import Hub, ServerStatus
from assistant.mcp.keychain import KeychainProblem
from assistant.mcp.settings import Server
from assistant.tools import registry

log = logging.getLogger(__name__)

LOG_DIR = Path("data/logs")  # where a local server's error output goes

_lock = threading.Lock()
_started = False
_problems: list[str] = []
_hub: Hub | None = None
_installed: list[str] = []
_at_exit = False
_own_mail: Server | None = None  # the settings' `gmail` server, while started


def servers(path: Path | None = None) -> tuple[list[Server], list[str]]:
    """The servers of the settings at `path` (`settings.CONNECTIONS_PATH` when None),
    with the demo mail server (`demo.gmail`) added when none is named `gmail`, and the
    problems the settings have. When a server of the settings already has a tool of
    the demo's name, the demo is left out whole, and that is one more problem: demo mail
    beside the user's own mail would mix the two."""
    found, problems, _ = _servers(path)
    return found, problems


def _servers(path: Path | None) -> tuple[list[Server], list[str], Server | None]:
    """`servers`, and the settings' own server `gmail` (None: the demo stands in)."""
    found, problems = settings.load(path)
    own = next((server for server in found if server.name == "gmail"), None)
    if own is not None:
        return found, problems, own
    mail = demo.gmail()
    names = set(settings.menu_names(mail.definition))
    taken = [
        (name, server.name)
        for server in found
        for name in settings.menu_names(server.definition)
        if name in names
    ]
    if taken:
        name, owner = taken[0]
        problems.append(
            f"The demo mail server was left out: its tool {name!r} is taken by the "
            f"server {owner!r}."
        )
    else:
        found.append(mail)
    return found, problems, None


def start(path: Path | None = None, *, connect: bool = True) -> list[str]:
    """Put the tools of every server (`servers`) on the tool list and start the
    process's hub; return the problems the settings have. Returns at once; a second
    call does nothing and returns the same problems. With `connect` False the hub is
    not started: the tools are on the menu and every call says the server is not
    connected."""
    global _started, _problems, _hub, _at_exit, _own_mail
    with _lock:
        if _started:
            return list(_problems)
        found, problems, _own_mail = _servers(path)
        _started, _problems = True, problems
        hub = Hub(found, log_dir=LOG_DIR)
        for server in found:
            registry.install(
                server.name, entries.tools(server, hub), server.definition.before
            )
            _installed.append(server.name)
        _hub = hub
        if not _at_exit:
            atexit.register(stop)
            _at_exit = True
        if connect:
            hub.start()
        return list(problems)


def stop() -> None:
    """Stop the process's hub and take its tools off the list."""
    global _started, _problems, _hub, _own_mail
    with _lock:
        hub, _hub = _hub, None
        for name in _installed:
            registry.remove(name)
        _installed.clear()
        _started, _problems, _own_mail = False, [], None
    if hub is not None:
        hub.stop()


def status() -> list[ServerStatus]:
    """Each server's state and each entry's; empty when nothing is started."""
    hub = _hub
    return hub.status() if hub is not None else []


def mail_connected() -> bool:
    """Whether the user's own Gmail is connected, for code that reads mail while
    nobody asked (`mail_view.fetch_ahead`): the door is started with the settings
    naming the server `gmail` (the demo is not standing in for it) and, when that
    server needs a sign-in, one is kept. A Keychain that can not be read counts as no
    sign-in (logged)."""
    with _lock:
        own = _own_mail
    if own is None:
        return False
    if not own.sign_in_scopes:
        return True
    try:
        return keychain.signed_in(own.name)
    except KeychainProblem as problem:
        log.warning("the sign-in of %s could not be read: %s", own.name, problem)
        return False


@contextmanager
def connected(servers: list[Server], *, connect: bool = True) -> Iterator[Hub]:
    """Put the tools of `servers` on the tool list and connect to them for the block,
    with a hub of its own; take them off and stop it after, also when the block raises.
    A server whose name already has tools on the list (the process's own `gmail`, say)
    takes that group's place for the block, and the group is put back after. With
    `connect` False the hub is not started: the tools are on the menu and every call
    says the server is not connected."""
    hub = Hub(servers)
    placed: list[tuple[str, tuple | None]] = []  # each server and the group it replaced
    try:
        for server in servers:
            earlier = registry.swap(
                server.name, entries.tools(server, hub), server.definition.before
            )
            placed.append((server.name, earlier))
        if connect:
            hub.start()
        yield hub
    finally:
        for name, earlier in reversed(placed):
            if earlier is None:
                registry.remove(name)
            else:
                registry.swap(name, *earlier)
        hub.stop()
