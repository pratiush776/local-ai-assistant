"""The personal Mac profile: the name Splash greets the person with."""

import json
import logging
import sqlite3
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, field_validator

from assistant import meeting, notebook
from assistant.agent import top
from assistant.conversations import store
from assistant.storage import empty_write_ahead_log
from assistant.today import daily
from assistant.today.live import desktop_name

log = logging.getLogger(__name__)

# What older versions left in a personal database: the four-question introduction, and
# the projects read from the chats at night. The tables hold copies of what the person
# said, and their triggers write to them.
_OLD_TRIGGERS = (
    "type='trigger' AND (name='remove_today_request' "
    "OR name GLOB 'today_invalidate_*' "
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
    "today_project_updates",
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


def _leave_projects(db: sqlite3.Connection, tables: set[str]) -> None:
    """Keep the hour, the approved topics and what was found for them from a table that
    holds projects too. A calendar entry made for a project stays as an ordinary one."""
    if "today_preparation" not in tables or "projects" not in {
        column["name"] for column in db.execute("PRAGMA table_info(today_preparation)")
    }:
        return
    row = daily.read(db)
    db.execute("DROP TABLE today_preparation")
    daily._ensure(db)
    if row:
        prefs = json.loads(row["preferences"])
        kept = daily.Preferences(hour=prefs["hour"], topics=prefs["topics"])
        db.execute(
            """INSERT INTO today_preparation(id,preferences,epoch,state,checked_at,
                   checked_day,studies,retry_at,attempts) VALUES(1,?,?,?,?,?,?,?,?)""",
            (kept.model_dump_json(), row["epoch"], row["state"], row["checked_at"])
            + (row["checked_day"], row["studies"], row["retry_at"], row["attempts"]),
        )
    if "morning_placements" in tables:
        db.execute("DELETE FROM morning_placements WHERE idea_id GLOB '*/project-*'")
    if "today_sessions" in tables:
        db.execute("DELETE FROM today_sessions WHERE idea_id GLOB 'project-*'")


def prepare(path: Path) -> None:
    """Make a personal database ready as the app starts, in one transaction: the
    profile and the first meeting are there (`meeting.prepare`), how far the chats were
    read for notes is known (`notebook.prepare`), and nothing of the old introduction
    is, nor of the old meeting's paper (`meeting.leave_unread`), nor of the projects
    read from the chats (`_leave_projects`). The triggers go before
    the tables they write to, so an edit of a note never meets a missing table. What the
    notes about the person say, their name and their chats are not touched. Then a
    meeting nobody spoke in is undone (`meeting.undo_unspoken`)."""
    with store.connect(path) as db:  # what it drops is overwritten in the file
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS desktop_profile(
            id INTEGER PRIMARY KEY CHECK(id=1), name TEXT NOT NULL)""")
        made = db.execute("INSERT OR IGNORE INTO desktop_profile VALUES(1,'')").rowcount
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
        if "meeting_threads" in tables:
            meeting.leave_unread(db)
        old = [t for t in (*_OLD_TABLES, *meeting.OLD_TABLES) if t in tables]
        for table in old:
            db.execute(f"DROP TABLE {table}")
        _leave_projects(db, tables)
        meeting.prepare(db, known=not made)
        notebook.prepare(db)
    if old:
        try:
            empty_write_ahead_log(path)
        except (sqlite3.Error, RuntimeError):
            log.exception("the pages of the old tables are still in the log")
    meeting.undo_unspoken(path)


def install(app: FastAPI, prefix: str, path: Path) -> None:
    def _result(name: str) -> JSONResponse:
        first = meeting.state(path)
        return JSONResponse(
            {
                "name": name,
                "meeting": {"state": first.state, "thread_id": first.thread_id},
            },
            headers={"Cache-Control": "no-store"},
        )

    @app.get(f"{prefix}/profile")
    def get_profile():
        try:
            with daily.connect(path) as db:
                name = desktop_name(db)
            return _result(name or "")
        except (sqlite3.Error, OSError) as exc:
            raise HTTPException(503, "Couldn’t read your profile.") from exc

    @app.put(f"{prefix}/profile")
    def save_profile(body: ProfileChange):
        try:
            with daily.connect(path, write=True) as db:
                was = desktop_name(db)
                if not db.execute(
                    "UPDATE desktop_profile SET name=? WHERE id=1", (body.name,)
                ).rowcount:
                    raise HTTPException(503, "Couldn’t save your profile.")
            if was != body.name:
                top.went([{"kind": "name", "text": was}])
            return _result(body.name)
        except (sqlite3.Error, OSError) as exc:
            raise HTTPException(503, "Couldn’t save your profile.") from exc
