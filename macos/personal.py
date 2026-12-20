"""Run the regular product in a persistent workspace chosen by the Mac host."""

import asyncio
import fcntl
import os
import secrets
import socket
import sys
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(HERE), str(ROOT / "src")]

from local_model import models, say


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


def profile_keychain():
    """Keep a new profile separate from other launchers and previous resets.

    Preserve existing manually configured connections in their original Keychain.
    Only a public identifier is stored next to the personal data.
    """
    from assistant.mcp import keychain, settings

    marker = Path("data/.connections-profile")
    if not marker.exists():
        if settings.CONNECTIONS_PATH.exists():
            return
        with marker.open("x") as stream:
            stream.write(secrets.token_hex(16))
    identifier = marker.read_text()
    if len(identifier) != 32 or not all(c in "0123456789abcdef" for c in identifier):
        raise OSError("Invalid connection profile")
    keychain.SERVICE = f"app.splash.personal.{identifier}"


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


def main(folder: Path):
    os.umask(0o077)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    if folder.is_symlink() or folder.stat().st_uid != os.getuid():
        raise OSError("Invalid profile")
    os.chdir(folder)
    if Path(".splash-mira").exists():
        raise OSError("Sample profile")
    with Path(".lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            say("in-use")
            return 1
        Path("data").mkdir(exist_ok=True)
        os.environ["ASSISTANT_LOCAL_MODELS_ONLY"] = "1"
        os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
        os.environ["HF_HUB_OFFLINE"] = "1"
        with models():
            say("opening")
            return serve()


if __name__ == "__main__":
    try:
        result = main(Path(sys.argv[1]))
    except SystemExit as exc:
        say("ollama-error" if exc.code == "ollama" else "server-error")
        result = 1
    except OSError:
        say("profile-error")
        result = 1
    sys.exit(result)
