"""The talk in which Splash gets to know the person, as its page asks for it: where it
stands and its paper, its beginning and its end (`assistant.meeting`). The talk itself is
a chat like any other, answered by the routes every chat has."""

from collections.abc import Callable
from pathlib import Path
from typing import Literal

from fastapi import FastAPI
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict

from assistant import meeting
from assistant.agent import reading
from assistant.api.runs import Runs
from assistant.conversations import store as conversations


class Kept(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    lines: list[int]


class Aloud(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    line: Literal["hello", "question"]


def _question(paper: meeting.Paper) -> str | None:
    """What Splash asks once the talk is over, when there is something to keep."""
    return meeting.QUESTION if paper.closing and paper.lines else None


def install(
    app: FastAPI,
    prefix: str,
    path: Path,
    live: Runs,
    say: Callable[[str | None], Response],
) -> None:
    """`say` reads a line aloud, or answers why it does not (None: there is none)."""

    def _result() -> JSONResponse:
        first, paper = meeting.state(path), meeting.paper(path)
        return JSONResponse(
            {
                "state": first.state,
                "thread_id": first.thread_id,
                "hello": paper and paper.hello,
                "lines": paper.lines if paper else [],
                "missing": paper.missing if paper else [],
                "closing": bool(paper and paper.closing),
                "question": paper and _question(paper),
                "writing": bool(paper) and live.writing(paper.thread_id),
            },
            headers={"Cache-Control": "no-store"},
        )

    @app.get(f"{prefix}/meeting")
    def get_meeting():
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
        """End it without a choice about the notes. A chat nobody has said anything in
        goes as a chat deleted by hand does; one where a message has just come stays."""
        thread_id = meeting.skip(path)
        if thread_id is not None and live.hold(thread_id, "deleting") == "held":
            gone = False
            try:
                if live.settle(thread_id):
                    conversations.delete_chat(thread_id, discard=True, db_path=path)
                    gone = True
            finally:
                live.release(thread_id, gone=gone)
        return _result()

    @app.delete(f"{prefix}/meeting/lines/{{line_id}}")
    def take_off(line_id: int):
        if not meeting.take_off(path, line_id):
            return JSONResponse({"error": "not_found"}, status_code=404)
        return Response(status_code=204)

    @app.post(f"{prefix}/meeting/keep")
    def keep(body: Kept):
        """The person's choice, which ends the meeting. What every chat begins with is
        read again after it, as after every change (`app.KeepsTheTop`)."""
        try:
            meeting.keep(path, body.lines)
        except meeting.Closed:
            return JSONResponse({"error": "changed"}, status_code=409)
        return _result()

    @app.post(f"{prefix}/meeting/speech")
    def speech(body: Aloud):
        paper = meeting.paper(path)
        if paper is None:
            return say(None)
        return say(paper.hello if body.line == "hello" else _question(paper))
