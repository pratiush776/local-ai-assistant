"""One daily look-up of approved topics, shared by the app and the sample clock.

The topics are the permission: with none, nothing runs. An ordinary Today read
never runs a model or contacts a site. A worker releases SQLite during a search
and checks the permission generation again before it keeps what was found.
"""

import json
import logging
import sqlite3
import threading
from collections.abc import Callable
from contextlib import closing, contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, field_validator

from assistant import clock
from assistant.jobs import control

from . import decision_notes

log = logging.getLogger(__name__)


class Preferences(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    hour: int = Field(default=3, ge=0, le=23)
    topics: list[str] = Field(default_factory=list, max_length=3)

    @field_validator("topics")
    @classmethod
    def check_topics(cls, values):
        from .project_research import valid_topic

        topics = [topic.strip() for topic in values]
        if any(len(t) > 100 or not valid_topic(t) for t in topics):
            raise ValueError("Use plain public topics without personal information.")
        return list(dict.fromkeys(topics))


@contextmanager
def connect(path: Path, *, write=False):
    with closing(sqlite3.connect(path, timeout=4)) as db, db:
        db.row_factory = sqlite3.Row
        if write:
            db.execute("PRAGMA secure_delete=ON")
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield db


def read(db):
    if decision_notes._exists(db, "today_preparation"):
        return db.execute("SELECT * FROM today_preparation WHERE id=1").fetchone()
    return None


def _ensure(db):
    db.execute("""CREATE TABLE IF NOT EXISTS today_preparation(
        id INTEGER PRIMARY KEY CHECK(id=1), preferences TEXT NOT NULL, epoch INTEGER NOT NULL,
        state TEXT DEFAULT 'idle', checked_at TEXT, checked_day TEXT,
        studies TEXT DEFAULT '{}', retry_at TEXT, attempts INTEGER DEFAULT 0)""")


def configure(db, prefs: Preferences):
    _ensure(db)
    old = read(db)
    if old and old["preferences"] == prefs.model_dump_json():
        return
    before = json.loads(old["preferences"])["topics"] if old else []
    if before and prefs.topics:
        studies = {
            k: v for k, v in json.loads(old["studies"]).items() if k in prefs.topics
        }
        # Time-only changes cannot grant another search or lose progress.
        added = bool(set(prefs.topics) - set(before))
        db.execute(
            """UPDATE today_preparation SET preferences=?,epoch=epoch+1,
                   studies=?,checked_day=CASE WHEN ? THEN NULL ELSE checked_day END,
                   state=CASE WHEN ? THEN 'idle' ELSE state END""",
            (prefs.model_dump_json(), json.dumps(studies), added, added),
        )
        return
    db.execute(
        """INSERT OR REPLACE INTO today_preparation(id,preferences,epoch)
        VALUES(1,?,?)""",
        (prefs.model_dump_json(), old["epoch"] + 1 if old else 1),
    )


def _at(db):
    if decision_notes.product_enabled(db):
        from .morning import sample_now

        return sample_now(db)
    return clock.local_now().replace(tzinfo=None)


def found(db):
    """What today's look-up found, by topic."""
    row = read(db)
    if not row:
        return {}
    today = _at(db).date().isoformat()
    return {
        topic: item
        for topic, item in json.loads(row["studies"]).items()
        if item["day"] == today
    }


def status(db, running=False):
    row = read(db)
    pref = json.loads(row["preferences"]) if row else Preferences().model_dump()
    return {
        **pref,
        "epoch": row["epoch"] if row else 0,
        "state": "off"
        if not pref["topics"]
        else "running"
        if running
        else row["state"],
        "checked_at": row["checked_at"] if row else None,
    }


def _due(row, now, prefs):
    if now.hour < prefs.hour:
        return False
    if row["checked_day"] != now.date().isoformat():
        return True
    return bool(row["retry_at"] and row["retry_at"] <= datetime.now(UTC).isoformat())


class Worker:
    def __init__(self, path: Path, available: Callable = lambda: True):
        self.path = path
        self.available = available
        self.closed = threading.Event()
        self.lock = threading.Lock()

    def state(self):
        if not self.path.exists():
            return {
                **Preferences().model_dump(),
                "state": "off",
                "epoch": 0,
                "checked_at": None,
            }
        with connect(self.path) as db:
            return status(db, self.lock.locked())

    def permitted(self):
        return not self.closed.is_set() and control.jobs_enabled() and self.available()

    def start(self, epoch):
        if not self.permitted() or not self.lock.acquire(blocking=False):
            return False
        threading.Thread(
            target=self._work, args=(True, epoch), name="today-preparation", daemon=True
        ).start()
        return True

    def run(self, *, force=False):
        if (
            self.path.is_file()
            and self.permitted()
            and self.lock.acquire(blocking=False)
        ):
            self._work(force)

    def _work(self, force, epoch=None):
        try:
            with connect(self.path) as db:
                row = read(db)
                if not row or epoch is not None and row["epoch"] != epoch:
                    return
                prefs = Preferences.model_validate_json(row["preferences"])
                now = _at(db)
                if not prefs.topics or not (force or _due(row, now, prefs)):
                    return
            try:
                self._prepare(row, prefs, now, force)
            except Exception:  # noqa: BLE001 - a background job must redact provider failures
                # Do not log inputs, query text, credentials or provider errors.
                log.warning("Today preparation interrupted. Will retry when available.")
                with connect(self.path, write=True) as db:
                    self._finish(db, row, now, "failed", force)
        except (ValueError, OSError, sqlite3.Error):
            log.warning("Today settings unavailable. Will recheck next cycle.")
        finally:
            self.lock.release()

    def _finish(self, db, row, now, state, force):
        day = now.date().isoformat()
        attempts = 1 if force or row["checked_day"] != day else row["attempts"] + 1
        retry = None
        if state != "ready" and attempts < 3:
            retry = (datetime.now(UTC) + timedelta(minutes=15 * attempts)).isoformat()
        db.execute(
            """UPDATE today_preparation SET checked_at=?,checked_day=?,state=?,
                      attempts=?,retry_at=? WHERE epoch=?""",
            (datetime.now(UTC).isoformat(), day, state, attempts, retry, row["epoch"]),
        )

    def _prepare(self, row, prefs, now, force):
        from . import project_research

        def current_grant(db):
            active = read(db)
            return (
                active
                and active["epoch"] == row["epoch"]
                and _at(db).date() == now.date()
                and self.permitted()
            )

        def allowed():
            with connect(self.path) as db:
                return bool(current_grant(db))

        # Checkpoint each finished topic, so a stopped worker can resume without
        # searching for it again.
        day = now.date().isoformat()
        studies = (
            {}
            if force
            else {
                k: v
                for k, v in json.loads(row["studies"]).items()
                if v["day"] == day and k in prefs.topics
            }
        )
        with connect(self.path, write=True) as db:
            if not current_grant(db):
                return
            db.execute("UPDATE today_preparation SET studies=?", (json.dumps(studies),))

        for topic in prefs.topics:
            if topic in studies:
                continue
            if not allowed():
                return
            result = project_research.research(topic, allowed=allowed)
            if result:
                studies[topic] = {**result, "day": day}
                with connect(self.path, write=True) as db:
                    if not current_grant(db):
                        return
                    db.execute(
                        "UPDATE today_preparation SET studies=?", (json.dumps(studies),)
                    )
        with connect(self.path, write=True) as db:
            if not current_grant(db):
                return
            state = "ready" if len(studies) == len(prefs.topics) else "partial"
            self._finish(db, row, now, state, force)
