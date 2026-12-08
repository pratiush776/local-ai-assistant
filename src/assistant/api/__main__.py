"""Serve the web app's backend on the loopback address only: `python -m assistant.api`.
The port is `ASSISTANT_API_PORT`, 8000 when it is not set. Voice is on when
`ASSISTANT_VOICE` is ``1``. Pictures are on when `ASSISTANT_PICTURE_ENGINE` is the path
of the picture engine, a file this process may run, and `ASSISTANT_PICTURE_MODEL` the
folder of the model it draws with. The server writes no line per request: a request's address names its chat, and a log outlives a deleted chat."""

import os
from pathlib import Path

import uvicorn

from assistant.api.app import create_app
from assistant.media import jobs

HOST = "127.0.0.1"
PORT_ENV = "ASSISTANT_API_PORT"
VOICE_ENV = "ASSISTANT_VOICE"
PICTURES_ENV = "ASSISTANT_PICTURE_ENGINE"
PICTURE_MODEL_ENV = "ASSISTANT_PICTURE_MODEL"
# A stream stays open while its turn runs, and the server waits for open streams before
# it shuts the app down. After this many seconds it closes them, and the app's shutdown
# stops the turns still running, so each is recorded as stopped.
GRACE_SECONDS = 1


def main() -> None:
    engine = os.environ.get(PICTURES_ENV)
    model = os.environ.get(PICTURE_MODEL_ENV)
    uvicorn.run(
        create_app(
            voice=os.environ.get(VOICE_ENV) == "1",
            pictures=jobs.Engine(Path(engine), Path(model))
            if engine and model
            else None,
        ),
        host=HOST,
        port=int(os.environ.get(PORT_ENV, "8000")),
        timeout_graceful_shutdown=GRACE_SECONDS,
        access_log=False,
    )


if __name__ == "__main__":
    main()
