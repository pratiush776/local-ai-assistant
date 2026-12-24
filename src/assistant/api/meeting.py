"""The first conversation, as its page asks for it: where it stands and its paper, its
beginning, and that it is passed over (`assistant.meeting`). The talk itself is a chat
like any other, answered by the routes every chat has."""

from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import JSONResponse, Response

from assistant import meeting
from assistant.agent import reading


def install(
    app: FastAPI,
    prefix: str,
    path: Path,
    say: Callable[[str | None], Response],
    wait_for_goodbye: Callable[[str | None], None],
) -> None:
    """`say` reads a line aloud, or answers why it does not (None: there is none).
    `wait_for_goodbye` returns once it is told whether the last message of a chat was one
    (`Runs.wait_for_goodbye`)."""

    def _result() -> JSONResponse:
        return JSONResponse(
            asdict(meeting.paper(path)), headers={"Cache-Control": "no-store"}
        )

    @app.get(f"{prefix}/meeting")
    def get_meeting():
        """Where it stands. The page asks this as soon as an answer is out."""
        wait_for_goodbye(meeting.state(path).thread_id)
        return _result()

    @app.post(f"{prefix}/meeting")
    def begin():
        """Begin the meeting, and have the model read its chat, or give the open one."""
        thread_id, begun = meeting.begin(path)
        if begun:
            reading.ready(thread_id, db_path=path)
        return _result()

    @app.post(f"{prefix}/meeting/skip")
    def skip():
        meeting.skip(path)
        return _result()

    @app.post(f"{prefix}/meeting/speech")
    def speech():
        """The first line of the open meeting, read aloud."""
        paper = meeting.paper(path)
        return say(paper.hello if paper.state == meeting.TALKING else None)
