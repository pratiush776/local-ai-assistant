"""The personal Mac profile: the name Splash greets the person with."""

import logging
import sqlite3
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, field_validator

from assistant.conversations import store
from assistant.storage import empty_write_ahead_log
from assistant.today import daily
from assistant.today.live import desktop_name

log = logging.getLogger(__name__)

# What the four-question introduction of an older version left in a personal database.
# The tables hold copies of what the person said, and its triggers write to them.
_OLD_TRIGGERS = (
    "type='trigger' AND (name='remove_today_request' "
    "OR (tbl_name='owner_notes' AND name GLOB 'portrait_*'))"
)
_OLD_TABLES = (
    "owner_processed",
    "owner_declined",
    "portrait_sources",
    "portrait_reviews",
    "portrait_pending",
    "intro_review",
    "intro_passages",
    "intro_guide",
    "intro_skipped",
    "desktop_onboarding",
    "today_requests",
)


class ProfileChange(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    name: str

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


def prepare(path: Path) -> None:
    """Make a personal database ready as the app starts, in one transaction: the
    profile is there, and nothing of the old introduction is. The triggers go before
    the tables they write to, so an edit of a note never meets a missing table. The
    notes about the person, their name and their chats are not touched."""
    with store.connect(path) as db:  # what it drops is overwritten in the file
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS desktop_profile(
            id INTEGER PRIMARY KEY CHECK(id=1), name TEXT NOT NULL)""")
        db.execute("INSERT OR IGNORE INTO desktop_profile VALUES(1,'')")
        for (name,) in db.execute(
            f"SELECT name FROM sqlite_master WHERE {_OLD_TRIGGERS}"
        ).fetchall():
            db.execute(f'DROP TRIGGER "{name}"')
        tables = {
            name
            for (name,) in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        old = [table for table in _OLD_TABLES if table in tables]
        for table in old:
            db.execute(f"DROP TABLE {table}")
    if old:
        try:
            empty_write_ahead_log(path)
        except (sqlite3.Error, RuntimeError):
            log.exception("the old introduction's pages are still in the log")


def _result(name: str | None) -> JSONResponse:
    return JSONResponse(
        {"name": name or "", "onboarded": name is not None},
        headers={"Cache-Control": "no-store"},
    )


def install(app: FastAPI, prefix: str, path: Path) -> None:
    @app.get(f"{prefix}/profile")
    def get_profile():
        try:
            if not path.exists():
                return _result(None)
            with daily.connect(path) as db:
                return _result(desktop_name(db))
        except (sqlite3.Error, OSError) as exc:
            raise HTTPException(503, "Couldn’t read your profile.") from exc

    @app.put(f"{prefix}/profile")
    def save_profile(body: ProfileChange):
        try:
            with daily.connect(path, write=True) as db:
                if not db.execute(
                    "UPDATE desktop_profile SET name=? WHERE id=1", (body.name,)
                ).rowcount:
                    raise HTTPException(503, "Couldn’t save your profile.")
                return _result(body.name)
        except (sqlite3.Error, OSError) as exc:
            raise HTTPException(503, "Couldn’t save your profile.") from exc
