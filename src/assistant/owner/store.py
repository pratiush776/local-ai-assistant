"""Approved owner notes. Text lives in General or Knowledge, never in a
second profile. Metadata follows edits/deletions from either surface.
"""

import re
import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from assistant.memory import store as memory
from assistant.spaces import store as spaces
from assistant.today import daily
from assistant.today.live import desktop_name

NAME = "owner-name"


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="microseconds")


def exists(db, table):
    return bool(
        db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
        ).fetchone()
    )


def source(db, thread_id: str, turn_id: str):
    """Authorize only a recorded first-person message in an introduction."""
    if not exists(db, "meeting_threads"):
        return None
    return db.execute(
        """SELECT e.id, json_extract(e.payload,'$.text') AS text, e.created_at
           FROM thread_entries e JOIN meeting_threads m ON e.thread_id=m.thread_id
           WHERE m.thread_id=? AND e.turn_id=? AND e.kind='user'""",
        (thread_id, turn_id),
    ).fetchone()


def claim(db, thread_id: str, turn_id: str, text: str):
    passage = source(db, thread_id, turn_id)
    if not passage or passage["text"] != text:
        return None
    # A dismissed, corrected or forgotten passage cannot regenerate a note on
    # retries. Retain just its source id and only as long as the chat survives.
    db.execute("""CREATE TABLE IF NOT EXISTS owner_processed(
        thread_id TEXT, turn_id TEXT, PRIMARY KEY(thread_id,turn_id))""")
    if db.execute(
        "INSERT OR IGNORE INTO owner_processed VALUES(?,?)", (thread_id, turn_id)
    ).rowcount:
        return passage
    return None


def _ensure(db):
    db.execute("""CREATE TABLE IF NOT EXISTS owner_notes(
        id TEXT PRIMARY KEY, kind TEXT NOT NULL, memory_id INTEGER UNIQUE,
        thread_id TEXT, turn_id TEXT, source TEXT NOT NULL DEFAULT '',
        approval TEXT NOT NULL DEFAULT 'edited', confidence TEXT NOT NULL DEFAULT 'explicit',
        revision INTEGER NOT NULL DEFAULT 1, observed_at TEXT)""")
    db.execute(
        """INSERT OR IGNORE INTO owner_notes(id,kind) VALUES ('owner-name','name')"""
    )
    # General and Knowledge already have mature edit/delete controls. Keep a
    # revision even on an empty greeting so a stale review cannot overwrite it.
    db.execute("""CREATE TRIGGER IF NOT EXISTS owner_greeting AFTER UPDATE OF name ON desktop_profile
        WHEN OLD.name!=NEW.name BEGIN
        UPDATE owner_notes SET revision=revision+1, thread_id=NULL, turn_id=NULL,
               source='',approval='edited',confidence='explicit',observed_at=CURRENT_TIMESTAMP
               WHERE id='owner-name';
        END""")
    db.execute("""CREATE TRIGGER IF NOT EXISTS owner_correct AFTER UPDATE OF essence ON memories
        WHEN OLD.essence!=NEW.essence AND EXISTS(
            SELECT 1 FROM owner_notes WHERE memory_id=OLD.id) BEGIN
        UPDATE memories SET embedding=zeroblob(length(NEW.embedding)) WHERE id=NEW.id;
        UPDATE owner_notes SET revision=revision+1, turn_id=NULL, source='',approval='edited',
               confidence='explicit',observed_at=NEW.updated_at WHERE memory_id=OLD.id;
        END""")
    db.execute("""CREATE TRIGGER IF NOT EXISTS owner_erase AFTER DELETE ON memories BEGIN
        DELETE FROM owner_notes WHERE memory_id=OLD.id;
        END""")
    if daily.read(db):
        # Attach invalidators if these are the first memory or Space tables.
        daily._ensure(db)


@contextmanager
def write(path: Path):
    # Both stores perform their own migrations before the shared transaction.
    with spaces._connect(path):
        pass
    with memory._connect(path) as db:
        db.execute("BEGIN IMMEDIATE")
        if desktop_name(db) is None:
            raise LookupError("No personal profile.")
        _ensure(db)
        yield db


def greeting_revision(db):
    if not exists(db, "owner_notes"):
        return 1
    return db.execute(
        "SELECT revision FROM owner_notes WHERE id=?", (NAME,)
    ).fetchone()[0]


def details(kind: str):
    return {
        "subject": "owner",
        "purpose": {"name": "greeting", "preference": "reply style"}.get(
            kind, "relevant help"
        ),
    }


def approved(db, *, for_context=False):
    greeting = desktop_name(db)
    if not exists(db, "owner_notes"):
        if not greeting:
            return []
        return [
            dict(
                id=NAME,
                kind="name",
                text=greeting,
                source="",
                thread_id=None,
                turn_id=None,
                state="saved",
                revision=1,
                approval="edited",
                confidence="explicit",
                observed_at=None,
                spaces=[],
                memory_id=None,
                **details("name"),
            )
        ]
    notes = []
    for row in db.execute("""SELECT o.*,m.essence,
            GROUP_CONCAT('space-'||s.id) AS links, MAX(s.state='active') AS active
        FROM owner_notes o LEFT JOIN memories m ON o.memory_id=m.id
        LEFT JOIN space_links l ON l.kind='memory' AND l.thing=CAST(m.id AS TEXT)
        LEFT JOIN spaces s ON s.id=l.space_id
        WHERE o.id='owner-name' OR (m.id IS NOT NULL AND m.points_to IS NULL)
        GROUP BY o.id
        ORDER BY o.kind='name' DESC, o.observed_at DESC, o.rowid DESC"""):
        note = dict(row)
        essence = note.pop("essence")
        note["text"] = greeting if row["id"] == NAME else essence
        if not note["text"]:
            continue
        mid = row["memory_id"]
        links = note.pop("links")
        active = note.pop("active")
        if for_context and links and not active:
            continue
        note.update(
            state="saved",
            spaces=links.split(",") if links else [],
            memory_id=f"memory-{mid}" if mid else None,
            **details(note["kind"]),
        )
        notes.append(note)
    return notes


def persist(db, note: dict, text: str):
    """A clear instruction or approval authorizes exactly one passage."""
    ident, stamp = note["id"], now()
    if note["kind"] == "name":
        ident = NAME
        db.execute("UPDATE desktop_profile SET name=? WHERE id=1", (text,))
    else:
        # Dedicated owner context handles recall. Like an unindexed Space note,
        # it must never become a nearest-neighbor consolidation target.
        mid = db.execute(
            """INSERT INTO memories
            (essence,embedding,date,created_at,updated_at,observed_at,source_trace_id)
            VALUES(?,zeroblob(3072),?,?,?,?,?) ON CONFLICT(essence) DO NOTHING RETURNING id""",
            (text, note["observed_at"][:10], stamp, stamp, stamp, "owner:" + ident),
        ).fetchone()
        if mid is None:
            raise ValueError("This note already exists in Knowledge.")
        db.execute(
            "INSERT INTO owner_notes(id,kind,memory_id) VALUES(?,?,?)",
            (ident, note["kind"], mid[0]),
        )
    edited = text != note["text"]
    approval = "confirmed" if note["approval"] == "pending" else note["approval"]
    db.execute(
        """UPDATE owner_notes SET thread_id=?,turn_id=?,source=?,approval=?,
            confidence=?,observed_at=? WHERE id=?""",
        (
            note["thread_id"],
            None if edited else note["turn_id"],
            "" if edited else note["source"],
            "edited" if edited else approval,
            "explicit" if edited else note["confidence"],
            stamp if edited else note["observed_at"],
            ident,
        ),
    )
    return ident


def change(db, note: dict, text: str, *, undo: bool):
    if note["id"] == NAME:
        db.execute("UPDATE desktop_profile SET name=? WHERE id=1", (text,))
        if text and not undo:
            db.execute(
                "UPDATE owner_notes SET thread_id=? WHERE id=?",
                (note["thread_id"], NAME),
            )
        return
    mid = int(note["memory_id"].split("-")[1])
    if not text:
        db.execute("DELETE FROM memories WHERE id=?", (mid,))
        spaces.unlink(db, "memory", [mid])
        return
    stamp = now()
    try:
        db.execute(
            """UPDATE memories SET essence=?,embedding=zeroblob(3072),date=?,
            observed_at=?,updated_at=? WHERE id=?""",
            (text, stamp[:10], stamp, stamp, mid),
        )
    except sqlite3.IntegrityError as exc:
        raise ValueError("This note already exists in Knowledge.") from exc


def link(db, note: dict, space_id: str):
    if (
        not note["memory_id"]
        or not isinstance(space_id, str)
        or not re.fullmatch("space-[1-9][0-9]{0,17}", space_id)
    ):
        raise ValueError("Choose a current Space.")
    sid = int(space_id.split("-")[1])
    stamp = now()
    if not db.execute(
        "UPDATE spaces SET changed_at=? WHERE id=? AND state='active'", (stamp, sid)
    ).rowcount:
        raise LookupError("Space unavailable.")
    db.execute(
        """INSERT OR IGNORE INTO space_links(space_id,kind,thing,filed_by,filed_at)
        VALUES(?,'memory',?,'person',?)""",
        (sid, note["memory_id"].split("-")[1], stamp),
    )
