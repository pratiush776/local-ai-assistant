"""Serve the web app's backend on the loopback address only: `python -m assistant.api`.
The port is `ASSISTANT_API_PORT`, 8000 when it is not set. What this Mac runs (the chat
models, and the picture engine and the speech engines when they are installed) is read
once, here, from the machine file (`machine.load`); a file that can not be read stops
the start with one sentence that says why. The server writes no line per request: a
request's address names its chat, and a log outlives a deleted chat.

Each start makes a secret, and the app answers only a browser that holds it
(`window.WindowOnly`). Once the server listens, the one address that hands the browser
the secret is printed and opened in the default browser (not with ``--no-open``). The
secret is written nowhere else. `ASSISTANT_API_OPEN=1` serves the app without it, for
scripted runs on scratch data, after a line that says so."""

import argparse
import os
import secrets
import sys
import webbrowser

import uvicorn
from starlette.types import ASGIApp
from uvicorn.config import STARTUP_FAILURE

from assistant import machine
from assistant.api.app import create_app
from assistant.api.window import OPEN_PATH, OPENED, WindowOnly

HOST = "127.0.0.1"
PORT_ENV = "ASSISTANT_API_PORT"
OPEN_ENV = "ASSISTANT_API_OPEN"  # "1": served without the secret
UNPROTECTED = (
    f"Warning: {OPEN_ENV}=1, so the API is unprotected: any program on this Mac can "
    "use it."
)
# A stream stays open while its turn runs, and the server waits for open streams before
# it shuts the app down. After this many seconds it closes them, and the app's shutdown
# stops the turns still running, so each is recorded as stopped.
GRACE_SECONDS = 1


def guarded(app: ASGIApp, token: str) -> ASGIApp:
    """`app` behind the secret `token`, with the browser's way in (`WindowOnly`); with
    `OPEN_ENV` set to 1, `app` itself, after the warning line `UNPROTECTED`."""
    if os.environ.get(OPEN_ENV) == "1":
        print(UNPROTECTED, flush=True)
        return app
    return WindowOnly(app, token, opens=True)


class _Server(uvicorn.Server):
    """The server, saying where to open Splash once it listens (`address`), and
    opening it in the default browser when `opens`."""

    def __init__(self, config: uvicorn.Config, address: str, *, opens: bool) -> None:
        super().__init__(config)
        self.address = address
        self.opens = opens

    async def startup(self, sockets=None) -> None:
        await super().startup(sockets=sockets)
        if self.started and not self.should_exit:
            print(f"Open Splash: {self.address}", flush=True)
            if self.opens:
                webbrowser.open(self.address)


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m assistant.api")
    parser.add_argument("--no-open", action="store_true", help="open no browser")
    options = parser.parse_args()
    port = int(os.environ.get(PORT_ENV, "8000"))
    token = secrets.token_urlsafe(32)
    app = guarded(create_app(machine=machine.load_or_exit()), token)
    # without the secret there is no way in to open: the page itself is opened
    where = f"{OPEN_PATH}?k={token}" if isinstance(app, WindowOnly) else OPENED
    config = uvicorn.Config(
        app,
        host=HOST,
        port=port,
        timeout_graceful_shutdown=GRACE_SECONDS,
        access_log=False,
    )
    server = _Server(config, f"http://{HOST}:{port}{where}", opens=not options.no_open)
    # as `uvicorn.run` ends: quietly on Control-C, with its code when it never started
    try:
        server.run()
    except KeyboardInterrupt:
        pass
    if not server.started:
        sys.exit(STARTUP_FAILURE)


if __name__ == "__main__":
    main()
