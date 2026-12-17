"""Read and revise the local day through the existing same-origin app."""

from pathlib import Path

from fastapi import FastAPI, Response
from starlette.exceptions import HTTPException

from assistant.tools import store

from . import morning
from .contract import Change, Day, Problem
from .morning import ChangeMorning, MorningDay
from .service import Conflict, Unavailable, access


def install(app: FastAPI, prefix: str, path: Path, *, product: bool = False) -> None:
    def handle(
        response: Response,
        offset: int = 0,
        change: Change | None = None,
        edit: ChangeMorning | None = None,
        overview: bool = False,
    ) -> MorningDay | Day:
        response.headers["Cache-Control"] = "no-store"
        try:
            if product and overview and offset == 0:
                return morning.access(path, edit, product=True)
            if overview and path.resolve() == Path(store.DB_PATH).resolve():
                store.ensure_ready()
            day = access(
                path,
                offset=offset,
                change=change,
                overview=overview,
                edit=edit,
                sample_clock=product,
            )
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
    def get_day(
        response: Response, offset: int = 0, overview: bool = product
    ) -> MorningDay | Day:
        return handle(response, offset, overview=overview)

    @app.post(f"{prefix}/day")
    def change_day(body: Change, response: Response) -> MorningDay | Day:
        return handle(response, change=body)

    @app.post(f"{prefix}/day/schedule")
    def edit_today(body: ChangeMorning, response: Response) -> MorningDay | Day:
        if body.action not in ("edit_item", "place", "remove", "complete"):
            raise HTTPException(422, "Choose a schedule entry or a suggested activity.")
        return handle(response, edit=body, overview=True)
