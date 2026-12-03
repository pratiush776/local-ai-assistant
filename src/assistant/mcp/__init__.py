"""The door: the assistant's client for outside servers that speak the Model Context
Protocol. The only code that knows the protocol; the rest of the assistant sees more
tools on its menu, each with our own labels.

`start` reads the settings (`settings.load`), puts every server's entries on the tool
list and starts one hub for the process; `stop` ends it; `status` says how each server
and entry is doing. `connected` does the same for a block of code (tests, evals).
"""

import atexit
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from assistant.mcp import entries, settings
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


def start(path: Path | None = None) -> list[str]:
    """Load the settings at `path` (`settings.CONNECTIONS_PATH` when None), put every
    server's tools on the tool list, and start the process's hub; return the problems
    the settings have. Returns at once; a second call does nothing and returns the
    same problems. With no servers nothing is installed and no thread starts."""
    global _started, _problems, _hub, _at_exit
    with _lock:
        if _started:
            return list(_problems)
        servers, problems = settings.load(path)
        _started, _problems = True, problems
        if not servers:
            return list(problems)
        hub = Hub(servers, log_dir=LOG_DIR)
        for server in servers:
            registry.install(
                server.name, entries.tools(server, hub), server.definition.before
            )
            _installed.append(server.name)
        _hub = hub
        if not _at_exit:
            atexit.register(stop)
            _at_exit = True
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


def status() -> list[ServerStatus]:
    """Each server's state and each entry's; empty when nothing is started."""
    hub = _hub
    return hub.status() if hub is not None else []


@contextmanager
def connected(servers: list[Server], *, connect: bool = True) -> Iterator[Hub]:
    """Put the tools of `servers` on the tool list and connect to them for the block,
    with a hub of its own; take them off and stop it after, also when the block raises.
    With `connect` False the hub is not started: the tools are on the menu and every
    call says the server is not connected."""
    hub = Hub(servers)
    installed: list[str] = []
    try:
        for server in servers:
            registry.install(
                server.name, entries.tools(server, hub), server.definition.before
            )
            installed.append(server.name)
        if connect:
            hub.start()
        yield hub
    finally:
        for name in installed:
            registry.remove(name)
        hub.stop()
