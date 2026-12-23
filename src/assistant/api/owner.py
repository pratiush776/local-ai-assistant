"""What Splash knows about the person: read, corrected and forgotten in Knowledge,
and what is still open ticked off."""

from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from assistant import owner


class Choice(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    action: Literal["edit", "forget", "link", "done", "undone"]
    revision: int
    text: str | None = Field(default=None, max_length=600)
    space_id: str | None = Field(default=None, max_length=160)


def _result(payload):
    return JSONResponse(payload, headers={"Cache-Control": "no-store"})


def install(app: FastAPI, prefix: str, path: Path) -> None:
    @app.get(f"{prefix}/owner")
    def about():
        return _result({"notes": owner.saved(path)})

    @app.post(f"{prefix}/owner/{{note_id}}")
    def decide(note_id: str, choice: Choice):
        try:
            owner.act(path, note_id, choice.model_dump(exclude_none=True))
        except LookupError as exc:
            raise HTTPException(409, "This note has changed. Review it again.") from exc
        except ValueError as exc:
            raise HTTPException(422, "Check the note and try again.") from exc
        return _result({})
