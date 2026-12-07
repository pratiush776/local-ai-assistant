"""Serve the web app's backend on the loopback address only: `python -m assistant.api`.
The port is `ASSISTANT_API_PORT`, 8000 when it is not set. Voice is on when
`ASSISTANT_VOICE` is ``1``."""

import os

import uvicorn

from assistant.api.app import create_app

HOST = "127.0.0.1"
PORT_ENV = "ASSISTANT_API_PORT"
VOICE_ENV = "ASSISTANT_VOICE"
# A stream stays open while its turn runs, and the server waits for open streams before
# it shuts the app down. After this many seconds it closes them, and the app's shutdown
# stops the turns still running, so each is recorded as stopped.
GRACE_SECONDS = 1


def main() -> None:
    uvicorn.run(
        create_app(voice=os.environ.get(VOICE_ENV) == "1"),
        host=HOST,
        port=int(os.environ.get(PORT_ENV, "8000")),
        timeout_graceful_shutdown=GRACE_SECONDS,
    )


if __name__ == "__main__":
    main()
