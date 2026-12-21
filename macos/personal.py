"""Run the regular product in a persistent workspace chosen by the Mac host."""

import asyncio
import fcntl
import os
import secrets
import shutil
import socket
import sqlite3
import stat
import sys
import threading
from contextlib import closing
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(HERE), str(ROOT / "src")]

from local_model import models, say

DATA = Path("data")
PENDING = Path(".splash-reset-in-progress")
MARKER = DATA / ".connections-profile"
RESET = {"--reset", "--reset-only"}


class WindowOnly:
    """The private startup pipe gives just this WebKit session the cookie."""

    def __init__(self, app, token):
        self.app = app
        self.token = token

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            from starlette.requests import Request
            from starlette.responses import Response

            value = Request(scope).cookies.get("splash_window", "")
            if not secrets.compare_digest(value.encode(), self.token.encode()):
                await Response(status_code=403)(scope, receive, send)
                return
        await self.app(scope, receive, send)


def _owned(path, *, directory=False):
    info = path.lstat()
    matches = (
        stat.S_ISDIR(info.st_mode)
        if directory
        else (stat.S_ISREG(info.st_mode) and info.st_nlink == 1)
    )
    if info.st_uid != os.getuid() or not matches:
        raise OSError("Invalid personal workspace")
    return info


def _profile_service():
    if _owned(MARKER).st_size != 32:
        raise OSError("Invalid connection profile")
    with os.fdopen(os.open(MARKER, os.O_RDONLY | os.O_NOFOLLOW), "rb") as stream:
        identifier = stream.read(33)
    if len(identifier) != 32 or not all(c in b"0123456789abcdef" for c in identifier):
        raise OSError("Invalid connection profile")
    return "app.splash.personal." + identifier.decode("ascii")


def profile_keychain():
    """Keep a new profile separate from other launchers and previous resets.

    Preserve existing manually configured connections in their original Keychain.
    Only a public identifier is stored next to the personal data.
    """
    from assistant.mcp import keychain, settings

    if not MARKER.exists(follow_symlinks=False):
        if settings.CONNECTIONS_PATH.exists():
            return
        with MARKER.open("x") as stream:
            stream.write(secrets.token_hex(16))
    keychain.SERVICE = _profile_service()


def _clear_profile_keys(service):
    # Use the same Security framework binding as keyring. Deleting by this
    # profile's service also covers accounts no longer listed in connections.
    # Do not enumerate, read, or send any sign-in material.
    from keyring.backends.macOS import api

    query = api.create_query(
        kSecClass=api.k_("kSecClassGenericPassword"),
        kSecAttrService=service,
    )
    while (result := api.SecItemDelete(query)) != api.error.item_not_found:
        api.Error.raise_for_status(result)


def _reset_service():
    # Reject redirected files before any destructive operation. Do not use
    # environment overrides for databases or services from other launchers.
    connections = DATA / "connections.json"
    if connections.exists(follow_symlinks=False):
        _owned(connections)
    db = DATA / "assistant.db"
    if db.exists(follow_symlinks=False):
        _owned(db)
    if MARKER.exists(follow_symlinks=False):
        return _profile_service()
    # Legacy workspaces use a shared Keychain. Require positive evidence of a
    # personal workspace, but leave that Keychain alone.
    _owned(connections)
    _owned(db)
    with closing(
        sqlite3.connect("file:data/assistant.db?mode=ro&immutable=1", uri=True)
    ) as c:
        if c.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='desktop_profile'"
        ).fetchone():
            return None
    raise OSError("Not a personal workspace")


def _walk_error(error):
    raise error


def _erase():
    """Under the workspace lock, before starting models, jobs or the server."""
    if not shutil.rmtree.avoids_symlink_attacks:
        return "reset-error"
    pending = PENDING.exists(follow_symlinks=False)
    root = PENDING if pending else DATA
    if pending and DATA.exists(follow_symlinks=False):
        return "reset-error"
    _owned(root, directory=True)
    # rmtree safely unlinks symlinks, but descends into mounted volumes.
    # Check directories before touching credentials or moving the data.
    for folder, _, _ in root.walk(on_error=_walk_error, follow_symlinks=False):
        if folder.is_mount():
            return "reset-error"
    if not pending:
        service = _reset_service()
        if service:
            try:
                _clear_profile_keys(service)
            except Exception:  # noqa: BLE001 - do not expose backend error details
                return "reset-keychain"
        # A crash during removal must never serve a half-erased workspace.
        # This rename is within the workspace and does not create a copy.
        DATA.rename(PENDING)
    try:
        shutil.rmtree(PENDING)
    except OSError:
        return "reset-incomplete"
    return "reset-done"


def serve():
    import uvicorn

    from assistant import machine
    from assistant.api.__main__ import GRACE_SECONDS
    from assistant.api.app import create_app

    class WindowServer(uvicorn.Server):
        async def startup(self, sockets=None):
            await super().startup(sockets=sockets)
            if self.started and not self.should_exit:
                say(f"ready {listener.getsockname()[1]} {token}")

    try:
        settings = machine.load()
    except machine.MachineError:
        say("settings-error")
        return 1

    profile_keychain()
    token = secrets.token_hex(32)
    app = create_app(machine=settings, desktop=True, require_onboarding=True)
    server = WindowServer(
        uvicorn.Config(
            WindowOnly(app, token),
            access_log=False,
            timeout_graceful_shutdown=GRACE_SECONDS,
            ws="none",
            lifespan="on",
        )
    )

    def parent_watch():
        # Quit and a crashed window both close this private pipe.
        if not os.read(0, 1):
            server.should_exit = True

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        threading.Thread(target=parent_watch, daemon=True).start()
        asyncio.run(server.serve(sockets=[listener]))
        return 0 if server.started else 1


def main(folder: Path, command=None):
    os.umask(0o077)
    if command is not None and command not in RESET:
        say("profile-error")
        return 1
    if not command:
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    elif not folder.is_absolute() or folder.resolve(strict=True) != folder:
        raise OSError("Invalid personal workspace")
    _owned(folder, directory=True)
    os.chdir(folder)
    if Path(".splash-mira").exists(follow_symlinks=False):
        raise OSError("Sample profile")
    lock_path = Path(".lock")
    if not command and not lock_path.exists(follow_symlinks=False):
        lock_path.touch(mode=0o600, exist_ok=False)
    _owned(lock_path)
    with os.fdopen(os.open(lock_path, os.O_RDONLY | os.O_NOFOLLOW), "rb") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            say("in-use")
            return 1
        if command:
            result = _erase()
            say(result)
            if result != "reset-done":
                return 1
        elif PENDING.exists(follow_symlinks=False):
            say("reset-incomplete")
            return 1
        DATA.mkdir(mode=0o700, exist_ok=True)
        _owned(DATA, directory=True)
        if command == "--reset-only":
            return 0
        os.environ["ASSISTANT_LOCAL_MODELS_ONLY"] = "1"
        os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
        os.environ["HF_HUB_OFFLINE"] = "1"
        with models():
            say("opening")
            return serve()


def run(args):
    if len(args) not in (1, 2):
        say("profile-error")
        return 1
    try:
        return main(Path(args[0]), *args[1:])
    except SystemExit as exc:
        say("ollama-error" if exc.code == "ollama" else "server-error")
    except (OSError, sqlite3.Error):
        say("reset-error" if len(args) == 2 else "profile-error")
    return 1


if __name__ == "__main__":
    sys.exit(run(sys.argv[1:]))
