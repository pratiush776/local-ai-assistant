"""One consent-scoped preparation loop shared by the app and the sample clock.

An ordinary Today read never runs a model or contacts a site. A worker reads
a bounded snapshot, releases SQLite during inference and validates the inputs
and permission generation again before publication.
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

from . import decision_notes, project_reader
from .findings import fingerprint

log = logging.getLogger(__name__)


class Preferences(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    enabled: bool = False
    knowledge: bool = False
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


class Update(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    key: str = Field(pattern=r"^project-[a-f0-9]{32}$")
    done: bool
    next_step: str | None = Field(default=None, min_length=1, max_length=200)

    @field_validator("next_step")
    @classmethod
    def valid_step(cls, value):
        if value is not None and not value.strip():
            raise ValueError("Enter a next step.")
        return value.strip() if value is not None else None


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
        inputs TEXT, projects TEXT DEFAULT '[]', studies TEXT DEFAULT '{}',
        retry_at TEXT, attempts INTEGER DEFAULT 0)""")
    db.execute("""CREATE TABLE IF NOT EXISTS today_project_updates(
        key TEXT PRIMARY KEY, done INTEGER NOT NULL, next_step TEXT,
        changed TEXT NOT NULL, thread TEXT NOT NULL, previous_step TEXT)""")
    # Clear derived text in the same transaction as removal of a source.
    # Existing profiles may not have all optional source tables yet.
    for table, events in [
        ("thread_entries", ["DELETE"]),
        ("conversations", ["DELETE"]),
        ("memories", ["DELETE", "UPDATE OF essence,points_to"]),
        ("documents", ["DELETE", "UPDATE OF blob_key,status,display_name"]),
        ("erased_memories", ["INSERT"]),
        ("morning_demo", ["UPDATE OF context"]),
        ("space_links", ["DELETE", "INSERT", "UPDATE"]),
        ("spaces", ["DELETE", "UPDATE OF state,name"]),
        ("decision_notes", ["UPDATE OF approved"]),
        ("week_sources", ["DELETE", "UPDATE"]),
    ]:
        if not decision_notes._exists(db, table):
            continue
        for event in events:
            erase = table == "erased_memories"
            chat = table in ("thread_entries", "conversations") or erase
            condition = "1"
            if table == "thread_entries":
                condition = "OLD.kind='user'"
            elif not chat and table not in ("morning_demo", "week_sources"):
                condition = "json_extract(preferences,'$.knowledge')=1"
            cleanup = ""
            retain = "'[]'"
            if chat:
                thread = "NEW.thread_id" if erase else "OLD.thread_id"
                cleanup = f"DELETE FROM today_project_updates WHERE thread={thread};"
                retain = f"""(SELECT json_group_array(json(value)) FROM json_each(projects)
                            WHERE json_extract(value,'$.thread')!={thread})"""
            db.execute(f"""CREATE TRIGGER IF NOT EXISTS today_invalidate_{table}_{event.split()[0]}
                 AFTER {event} ON {table}
                 BEGIN
                 UPDATE today_preparation SET projects={retain}, inputs=NULL, checked_day=NULL,
                       state='idle',retry_at=NULL, attempts=0 WHERE {condition};
                 {cleanup}
                 END""")


def configure(db, prefs: Preferences):
    _ensure(db)
    if not prefs.enabled:
        prefs = Preferences(hour=prefs.hour)
    old = read(db)
    if old and old["preferences"] == prefs.model_dump_json():
        return
    if old and prefs.enabled:
        previous = json.loads(old["preferences"])
        if previous["enabled"] and prefs.knowledge == previous["knowledge"]:
            studies = {
                k: v for k, v in json.loads(old["studies"]).items() if k in prefs.topics
            }
            # Time-only changes cannot grant another search or lose progress.
            added = bool(set(prefs.topics) - set(previous["topics"]))
            db.execute(
                """UPDATE today_preparation SET preferences=?,epoch=epoch+1,
                       studies=?,checked_day=CASE WHEN ? THEN NULL ELSE checked_day END,
                       state=CASE WHEN ? THEN 'idle' ELSE state END""",
                (prefs.model_dump_json(), json.dumps(studies), added, added),
            )
            return
    if not prefs.enabled:
        db.execute("DELETE FROM today_project_updates")
    db.execute(
        """INSERT OR REPLACE INTO today_preparation(id,preferences,epoch)
        VALUES(1,?,?)""",
        (prefs.model_dump_json(), old["epoch"] + 1 if old else 1),
    )


def sources(db, now, prefs):
    data = project_reader.snapshot(db, knowledge=prefs.knowledge)
    if decision_notes.product_enabled(db):
        # The fictional profile contributes its authorized source records only.
        # New chats, inference, updates and scheduling are shared with real use.
        from . import conversation_plan

        messages = conversation_plan._messages(db, now) or []
        sample = [
            {**m, "title": "Conversation"} for m in messages if m["author"] == "owner"
        ]
        data["messages"] = sample + data["messages"]
        if prefs.knowledge and sample:
            catalog = json.loads(
                db.execute(
                    "SELECT material FROM week_sources WHERE kind='personal' AND allowed=1"
                ).fetchone()[0]
            )["catalog"]
            for note in decision_notes.read(db, now):
                entry = {"id": note["id"], "title": note["space"], "text": note["text"]}
                if minutes := catalog.get(note["id"], {}).get("minutes"):
                    entry["minutes"] = minutes
                data["notes"].append(entry)
    return data


def _at(db):
    if decision_notes.product_enabled(db):
        from .morning import sample_now

        return sample_now(db)
    return clock.local_now().replace(tzinfo=None)


def current(db):
    row = read(db)
    if not row or not json.loads(row["preferences"])["enabled"]:
        return [], {}
    marks = {m["key"]: m for m in db.execute("SELECT * FROM today_project_updates")}
    projects = json.loads(row["projects"])
    if projects:
        # An owner can cancel or revise work between checks. Withhold
        # uncertain results now and let the next preparation reconcile them.
        messages = sources(db, _at(db), Preferences(enabled=True))["messages"]
        projects = [p for p in projects if project_reader.still_open(p, messages)]
    for item in projects:
        mark = marks.get(item["key"])
        item.update(
            done=bool(mark and mark["done"]),
            next_step=mark["next_step"] if mark else None,
            changed=mark["changed"] if mark else None,
        )
    today = _at(db).date().isoformat()
    return projects, {
        key: item
        for key, item in json.loads(row["studies"]).items()
        if item["day"] == today
    }


def status(db, running=False):
    row = read(db)
    pref = json.loads(row["preferences"]) if row else Preferences().model_dump()
    projects, studies = current(db)
    return {
        **pref,
        "epoch": row["epoch"] if row else 0,
        "state": "off"
        if not pref["enabled"]
        else "running"
        if running
        else row["state"],
        "checked_at": row["checked_at"] if row else None,
        "count": sum(not p["done"] for p in projects) + len(studies),
        "projects": [
            {k: p[k] for k in ("key", "action", "done", "next_step")} for p in projects
        ],
    }


def update(db, change: Update):
    projects, _ = current(db)
    project = next((p for p in projects if p["key"] == change.key), None)
    if not project:
        return False
    if not change.done and not change.next_step:
        # Undo restores the last explicit step, even after completion.
        restored = db.execute(
            """UPDATE today_project_updates SET done=0,next_step=previous_step,
                       previous_step=NULL,changed=?
               WHERE key=? AND previous_step IS NOT NULL""",
            (_at(db).isoformat(timespec="seconds"), change.key),
        )
        if not restored.rowcount:
            db.execute("DELETE FROM today_project_updates WHERE key=?", (change.key,))
    elif not project["done"]:
        db.execute(
            """INSERT OR REPLACE INTO today_project_updates VALUES(?,?,?,?,?,?)""",
            (
                change.key,
                change.done,
                None if change.done else change.next_step,
                _at(db).isoformat(timespec="seconds"),
                project["thread"],
                project["next_step"],
            ),
        )
    return True


def _due(row, now, prefs):
    if now.hour < prefs.hour:
        return False
    if row["checked_day"] != now.date().isoformat():
        return True
    return bool(row["retry_at"] and row["retry_at"] <= datetime.now(UTC).isoformat())


class Worker:
    def __init__(self, path: Path, model: Callable, available: Callable = lambda: True):
        self.path = path
        self.model = model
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
                "count": 0,
                "projects": [],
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
        from . import together

        try:
            together.purge(self.path)
            with connect(self.path) as db:
                row = read(db)
                if not row or epoch is not None and row["epoch"] != epoch:
                    return
                prefs = Preferences.model_validate_json(row["preferences"])
                now = _at(db)
                if not prefs.enabled or not (force or _due(row, now, prefs)):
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

        with connect(self.path, write=True) as db:
            if not current_grant(db):
                return
            _ensure(db)
            data = sources(db, now, prefs)
        model = self.model()
        digest = fingerprint([data, model])
        if digest == row["inputs"] and not force:
            projects = json.loads(row["projects"])
        else:
            projects = (
                project_reader.propose(data, model=model) if data["messages"] else []
            )
            if projects is not None:
                # A model can repeat a completed promise. Recheck the same
                # evidence used when hiding stale projects between runs.
                projects = [
                    p
                    for p in projects
                    if project_reader.still_open(p, data["messages"])
                ]
                for p in projects:
                    p["through"] = data["messages"][-1]["id"]
                    p["key"] = "project-" + fingerprint([p["thread"], p["key"]])[:32]
        # Checkpoint completed stages independently so a stopped worker can
        # resume without rerunning an expensive model pass or a finished search.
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
            if fingerprint([sources(db, now, prefs), model]) != digest:
                self._finish(db, row, now, "partial", force)
                return
            if projects is not None:
                db.execute(
                    "UPDATE today_preparation SET projects=?, inputs=?",
                    (json.dumps(projects), digest),
                )
                # A short model result is not a deletion. Explicit progress
                # follows the source chat until removal or withdrawal.
            else:
                db.execute("UPDATE today_preparation SET projects='[]',inputs=NULL")
            db.execute("UPDATE today_preparation SET studies=?", (json.dumps(studies),))

        for topic in prefs.topics:
            if topic in studies:
                continue
            if not allowed():
                return
            found = project_research.research(topic, allowed=allowed, model=model)
            if found:
                studies[topic] = {**found, "day": day}
                with connect(self.path, write=True) as db:
                    if not current_grant(db):
                        return
                    db.execute(
                        "UPDATE today_preparation SET studies=?", (json.dumps(studies),)
                    )
        with connect(self.path, write=True) as db:
            if not current_grant(db) or read(db)["inputs"] != (
                digest if projects is not None else None
            ):
                return
            result = "ready" if len(studies) == len(prefs.topics) else "partial"
            self._finish(
                db, row, now, result if projects is not None else "failed", force
            )
