"""The door: the assistant's client for outside servers that speak the Model Context
Protocol. The only code that knows the protocol; the rest of the assistant sees more
tools on its menu, each with our own labels.

`start` reads the settings (`servers`), puts every server's entries on the tool list
and starts one hub for the process; `stop` ends it; `status` says how each server and
entry is doing; `reconnect` takes up a server's new sign-in. `connected` does the same for a block of code (tests, evals).

Mail is read from the server named `gmail`. The personal desktop uses only configured
servers. Development and demo launchers may fall back to the sample mailbox.
"""

import atexit
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

from assistant.mcp import demo, entries, settings
from assistant.mcp.hub import Hub, ServerStatus
from assistant.mcp.settings import Server
from assistant.tools import registry

LOG_DIR = Path("data/logs")  # where a local server's error output goes

_lock = threading.Lock()
_started = False
_problems: list[str] = []
_hub: Hub | None = None
_installed: list[str] = []
_at_exit = False


def servers(path: Path | None = None) -> tuple[list[Server], list[str]]:
    """The servers of the settings at `path` (`settings.CONNECTIONS_PATH` when None),
    with the demo mail server (`demo.gmail`) added when none is named `gmail`, and the
    problems the settings have. When a server of the settings already has a tool of
    the demo's name, the demo is left out whole, and that is one more problem: demo mail
    beside the user's own mail would mix the two."""
    found, problems = settings.load(path)
    if any(server.name == "gmail" for server in found):
        return found, problems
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
    return found, problems


def start(
    path: Path | None = None, *, connect: bool = True, demo_mail: bool = True
) -> list[str]:
    """Put the tools of every server (`servers`) on the tool list and start the
    process's hub; return the problems the settings have. Returns at once; a second
    call does nothing and returns the same problems. With `connect` False the hub is
    not started: the tools are on the menu and every call says the server is not
    connected. Pass `demo_mail=False` to use only configured servers, even when
    the settings file is absent or unreadable."""
    global _started, _problems, _hub, _at_exit
    with _lock:
        if _started:
            return list(_problems)
        found, problems = servers(path) if demo_mail else settings.load(path)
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
    global _started, _problems, _hub
    with _lock:
        hub, _hub = _hub, None
        for name in _installed:
            registry.remove(name)
        _installed.clear()
        _started, _problems = False, []
    if hub is not None:
        hub.stop()


def reconnect(name: str, then: Callable[[], None] | None = None) -> None:
    """Connect to the server `name` again at once (`Hub.reconnect`), taking up its
    sign-in as the Keychain holds it now, `then` run between the two connections;
    nothing when the hub does not run."""
    hub = _hub
    if hub is not None:
        hub.reconnect(name, then)


def status() -> list[ServerStatus]:
    """Each server's state and each entry's; empty when nothing is started."""
    hub = _hub
    return hub.status() if hub is not None else []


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
