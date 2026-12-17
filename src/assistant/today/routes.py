"""Read and revise the local day through the existing same-origin app."""

from pathlib import Path

from fastapi import FastAPI, Response
from starlette.exceptions import HTTPException

from .contract import Change, Day, Problem
from .service import Conflict, Unavailable, access


def install(app: FastAPI, prefix: str, path: Path) -> None:
    def handle(
        response: Response, offset: int = 0, change: Change | None = None
    ) -> Day:
        response.headers["Cache-Control"] = "no-store"
        try:
            day = access(path, offset=offset, change=change)
            assert day is not None
            return day
        except Problem as exc:
            status = (
                409
                if isinstance(exc, Conflict)
                else 503
                if isinstance(exc, Unavailable)
                else 422
            )
            raise HTTPException(status, str(exc)) from exc

    @app.get(f"{prefix}/day")
    def get_day(response: Response, offset: int = 0) -> Day:
        return handle(response, offset)

    @app.post(f"{prefix}/day")
    def change_day(body: Change, response: Response) -> Day:
        return handle(response, change=body)
