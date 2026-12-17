"""Explicit, local-only seed and preparation for one disposable morning.

The reviewed fictional input is a substitute for a future profile and source
reader. No personal files, connected accounts, inference of consent or daemon.
"""

import json
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path

from assistant.tools import store

from . import demo_calendar, demo_profiles, ideas, recall

FIXTURE = Path(__file__).with_suffix(".json")
NIGHT = datetime(2026, 12, 15, 23)


def seed(*, profile: str = demo_profiles.DEFAULT) -> None:
    """Initialize only a brand new demo file. Never merge into an existing profile."""
    if profile == demo_profiles.DEFAULT:
        data = json.loads(FIXTURE.read_text())
        data["preferences"] = ideas.PREFERENCES
    else:
        data = demo_profiles.section(profile, "morning")
    path = Path(store.DB_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch(mode=0o600, exist_ok=False)
    store.init_db()
    with store.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT 1 FROM events LIMIT 1").fetchone():
            raise ValueError("Start with a fresh, empty demo calendar.")
        for event in data.pop("calendar"):
            db.execute(
                """INSERT INTO events(id,title,start,end,location,participants,description,organizer,origin)
                VALUES(:id,:title,:start,:end,:location,'','','','demo')""",
                event,
            )
        demo_calendar.seed(db, data.pop("calendar_changes", []))
        for reminder in data.pop("reminders"):
            due = datetime.fromisoformat(reminder["due"])
            db.execute(
                "INSERT INTO reminders(text,date,time,done,note) VALUES(?,?,?,?,?)",
                (
                    reminder["text"],
                    due.date().isoformat(),
                    due.strftime("%H:%M"),
                    reminder["done"],
                    reminder.get("note"),
                ),
            )
        inbox = {key: data.pop(key) for key in ("mail", "updates")}
        available = data.pop("mail_available")
        db.execute("""CREATE TABLE morning_demo(
            id INTEGER PRIMARY KEY CHECK(id=1),context TEXT NOT NULL,granted INTEGER NOT NULL,
            inbox TEXT NOT NULL,mail_available INTEGER NOT NULL,revision INTEGER NOT NULL DEFAULT 0,
            progress TEXT NOT NULL DEFAULT '{}', exercise TEXT)""")
        db.execute(
            """INSERT INTO morning_demo(id,context,granted,inbox,mail_available)
                    VALUES(1,?,?,?,?)""",
            (
                json.dumps(data),
                int(profile == demo_profiles.DEFAULT),
                json.dumps(inbox),
                available,
            ),
        )
        # A grant change or new snapshot immediately retires derived text. A
        # stale tab cannot display it again by returning to an older revision.
        db.execute("""CREATE TRIGGER pin_demo_owner BEFORE UPDATE OF context ON morning_demo
            WHEN json_extract(NEW.context,'$.profile.id') IS NOT json_extract(OLD.context,'$.profile.id')
            BEGIN SELECT RAISE(ABORT,'Use a separate fictional profile.'); END""")
        db.execute("""CREATE TRIGGER retire_exercise AFTER UPDATE OF context,granted ON morning_demo
            BEGIN UPDATE morning_demo SET exercise=NULL,revision=revision+1,
                progress=json_set(progress,'$.index',0,'$.revealed',json('false'),
                    '$.state',CASE WHEN json_extract(progress,'$.state') IN ('quiet','later')
                    THEN json_extract(progress,'$.state') ELSE 'idle' END)
            WHERE id=1; END""")
        # Recreating an event with the same ID is not a renewal of consent.
        for operation, name in [
            ("DELETE", "delete"),
            ("UPDATE OF id,start,title", "edit"),
        ]:
            db.execute(f"""CREATE TRIGGER expire_exam_on_{name} AFTER {operation} ON events
                WHEN OLD.id='exam' BEGIN UPDATE morning_demo SET granted=0 WHERE id=1; END""")


def authorized_notes(
    db: sqlite3.Connection, row: sqlite3.Row, at: datetime
) -> list[dict]:
    """The local grant covers only this reviewed goal, owner and source revision."""
    if row["granted"] != 1:
        return []
    data = json.loads(row["context"])
    approved = json.loads(FIXTURE.read_text())
    for key in (
        "scenario",
        "fictional",
        "local_date",
        "time_zone",
        "profile",
        "messages",
        "knowledge",
        "spaces",
        "owner_approved_links",
    ):
        if data.get(key) != approved[key]:
            return []
    by_id = {item["id"]: item for item in data["knowledge"]}
    note = by_id["bridge-notes"]
    goal = by_id["prepare-exam"]
    event = db.execute(
        "SELECT title,start FROM events WHERE id=?", (goal["event"],)
    ).fetchone()
    if (
        not event
        or event["title"] != "Structures exam"
        or event["start"] != goal["until"]
    ):
        return []
    if (
        not datetime.fromisoformat(note["updated"])
        <= at
        < datetime.fromisoformat(goal["until"])
    ):
        return []
    return note["passages"]


def prepare(path: Path, *, model: str | None = None) -> bool:
    """Prepare once with the night snapshot. Publish only if the grant still holds."""

    def read(db):
        return db.execute(
            "SELECT context,granted,revision,exercise FROM morning_demo WHERE id=1"
        ).fetchone()

    with closing(sqlite3.connect(path)) as db:
        db.row_factory = sqlite3.Row
        with db:
            db.execute("BEGIN")
            before = read(db)
            notes = authorized_notes(db, before, NIGHT)
            if not notes:
                return False
            if before["exercise"]:
                return recall.valid(json.loads(before["exercise"]), notes)
        items = recall.prepare(notes, model=model)
        if not recall.valid(items, notes):
            return False
        with db:
            db.execute("BEGIN IMMEDIATE")
            current = read(db)
            if (
                current["revision"] != before["revision"]
                or authorized_notes(db, current, NIGHT) != notes
            ):
                return False
            db.execute(
                "UPDATE morning_demo SET exercise=?,revision=revision+1 WHERE id=1",
                (json.dumps(items),),
            )
        return True
