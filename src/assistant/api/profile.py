"""Personal Mac setup. The greeting and opt-in share a single transaction."""

import sqlite3
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, field_validator

from assistant.agent import getting_started
from assistant.today import daily
from assistant.today.live import desktop_name


class ProfileChange(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    name: str
    prepare: bool = False

    @field_validator("name")
    @classmethod
    def greeting(cls, value: str) -> str:
        if (
            not value.isprintable()
            or "<" in value
            or ">" in value
            or len(value.strip()) > 40
        ):
            raise ValueError("Use up to 40 characters on one line.")
        return value.strip()


def _result(name: str | None, **setup) -> JSONResponse:
    return JSONResponse(
        {"name": name or "", "onboarded": name is not None and not setup, **setup},
        headers={"Cache-Control": "no-store"},
    )


def install(app: FastAPI, prefix: str, path: Path, onboarding=None) -> None:
    @app.get(f"{prefix}/profile")
    def get_profile():
        try:
            if not path.exists():
                return _result(None)
            with daily.connect(path) as db:
                if onboarding:
                    if onboarding.thread_id:
                        return _result(desktop_name(db), setup=onboarding.thread_id)
                    return _result(desktop_name(db) or "")
                return _result(desktop_name(db), **getting_started.status(db))
        except (sqlite3.Error, OSError) as exc:
            raise HTTPException(503, "Couldn’t read your profile.") from exc

    @app.put(f"{prefix}/profile")
    def save_profile(body: ProfileChange):
        try:
            with daily.connect(path, write=True) as db:
                current = desktop_name(db)
                if "prepare" in body.model_fields_set:
                    # A repeated setup request (e.g. after a lost response) must
                    # never overwrite a later name or regrant revoked access.
                    if current is not None:
                        pending = {} if onboarding else getting_started.status(db)
                        if pending.get("welcome"):
                            db.execute(
                                "CREATE TABLE IF NOT EXISTS intro_skipped(id INTEGER PRIMARY KEY)"
                            )
                            db.execute("INSERT OR IGNORE INTO intro_skipped VALUES(1)")
                            pending = {}
                        return _result(current, **pending)
                    db.execute("""CREATE TABLE IF NOT EXISTS desktop_profile(
                        id INTEGER PRIMARY KEY CHECK(id=1), name TEXT NOT NULL)""")
                    db.execute("INSERT INTO desktop_profile VALUES(1,?)", (body.name,))
                    if body.prepare and daily.read(db) is None:
                        daily.configure(db, daily.Preferences(enabled=True))
                else:
                    if current is None:
                        raise HTTPException(409, "Finish setup first.")
                    db.execute(
                        "UPDATE desktop_profile SET name=? WHERE id=1", (body.name,)
                    )
                return (
                    _result(body.name)
                    if onboarding
                    else _result(body.name, **getting_started.status(db))
                )
        except (sqlite3.Error, OSError) as exc:
            raise HTTPException(503, "Couldn’t save your profile.") from exc
