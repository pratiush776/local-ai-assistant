"""Serve the web app's backend on the loopback address only: `python -m assistant.api`.
The port is `ASSISTANT_API_PORT`, 8000 when it is not set. What this Mac runs (the chat
models, and the picture engine and the speech engines when they are installed) is read
once, here, from the machine file (`machine.load`); a file that can not be read stops
the start with one sentence that says why. The server writes no line per request: a
request's address names its chat, and a log outlives a deleted chat."""

import os

import uvicorn

from assistant import machine
from assistant.api.app import create_app

HOST = "127.0.0.1"
PORT_ENV = "ASSISTANT_API_PORT"
# A stream stays open while its turn runs, and the server waits for open streams before
# it shuts the app down. After this many seconds it closes them, and the app's shutdown
# stops the turns still running, so each is recorded as stopped.
GRACE_SECONDS = 1


def main() -> None:
    try:
        installed = machine.load()
    except machine.MachineError as error:
        raise SystemExit(str(error)) from None
    uvicorn.run(
        create_app(machine=installed),
        host=HOST,
        port=int(os.environ.get(PORT_ENV, "8000")),
        timeout_graceful_shutdown=GRACE_SECONDS,
        access_log=False,
    )


if __name__ == "__main__":
    main()
