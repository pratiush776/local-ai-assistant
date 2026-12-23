"""Approved owner notes. Text lives in General or Knowledge, never in a
second profile. Metadata follows edits/deletions from either surface.
"""

import logging
import re
import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

import sqlite_vec

from assistant import volatile
from assistant.knowledge import rag
from assistant.memory import store as memory
from assistant.models import gateway
from assistant.spaces import store as spaces
from assistant.today import daily
from assistant.today.live import desktop_name

NAME = "owner-name"
_NO_VECTOR = bytes(3072)  # of a note that could not be given one: it is found by none

log = logging.getLogger(__name__)
log.addFilter(volatile.public_record)


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="microseconds")


def exists(db, table):
    return bool(
        db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
        ).fetchone()
    )


def vectors(texts: list[str], *, lane: gateway.Lane = "foreground") -> list[bytes]:
    """The vector each note is found by, of its text as it stands. A note is written
    also when that fails, which is logged: it gets its vector at a start then
    (`owner.find_all`)."""
    if not texts:
        return []
    try:
        found = rag.embed(texts, "search_document", lane=lane)
    except Exception:
        log.exception("%d notes were given no vector", len(texts))
        return [_NO_VECTOR] * len(texts)
    return [sqlite_vec.serialize_float32(vector) for vector in found]


def query(said: str) -> bytes | None:
    """The vector the notes nearest to these words are found with; None when it could
    not be made, which is logged."""
    try:
        [vector] = rag.embed([said], "search_query", lane="background")
    except Exception:
        log.exception("the notes nearest to a message could not be told")
        return None
    return sqlite_vec.serialize_float32(vector)


def prepare(db):
    """In the transaction that makes a personal database ready, once it has notes: the
    trigger that keeps up with a corrected note is the one of this version. An older one
    emptied the note's vector."""
    db.execute("DROP TRIGGER IF EXISTS owner_correct")
    db.execute("""CREATE TRIGGER IF NOT EXISTS owner_corrected AFTER UPDATE OF essence ON memories
        WHEN OLD.essence!=NEW.essence AND EXISTS(
            SELECT 1 FROM owner_notes WHERE memory_id=OLD.id) BEGIN
        UPDATE owner_notes SET revision=revision+1, turn_id=NULL, source='',approval='edited',
               confidence='explicit',observed_at=NEW.updated_at WHERE memory_id=OLD.id;
        END""")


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
    # revision even on an empty greeting so a stale edit cannot overwrite it.
    db.execute("""CREATE TRIGGER IF NOT EXISTS owner_greeting AFTER UPDATE OF name ON desktop_profile
        WHEN OLD.name!=NEW.name BEGIN
        UPDATE owner_notes SET revision=revision+1, thread_id=NULL, turn_id=NULL,
               source='',approval='edited',confidence='explicit',observed_at=CURRENT_TIMESTAMP
               WHERE id='owner-name';
        END""")
    prepare(db)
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


def details(kind: str):
    return {
        "subject": "owner",
        "purpose": {"name": "greeting", "way": "reply style"}.get(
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


def persist(db, note: dict, text: str, vector: bytes = _NO_VECTOR):
    """A clear instruction or approval authorizes exactly one passage. `vector` is of
    `text` (`vectors`); a name has none."""
    ident, stamp = note["id"], now()
    if note["kind"] == "name":
        ident = NAME
        db.execute("UPDATE desktop_profile SET name=? WHERE id=1", (text,))
    else:
        mid = db.execute(
            """INSERT INTO memories
            (essence,embedding,date,created_at,updated_at,observed_at,source_trace_id)
            VALUES(?,?,?,?,?,?,?) ON CONFLICT(essence) DO NOTHING RETURNING id""",
            (
                text,
                vector,
                note["observed_at"][:10],
                stamp,
                stamp,
                stamp,
                memory.OWNER + ident,
            ),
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


def change(db, note: dict, text: str, vector: bytes = _NO_VECTOR):
    """The person corrects a note to `text`, whose vector is `vector`, or takes it out
    (""). The chat it came from is marked, as for a memory they erase or correct
    (`memory.mark_chat`), so its write-up does not bring the words back, and the lines
    that offered it leave the record (`memory.forget_offers`)."""
    if note["id"] == NAME:
        db.execute("UPDATE desktop_profile SET name=? WHERE id=1", (text,))
        if text:
            db.execute(
                "UPDATE owner_notes SET thread_id=? WHERE id=?",
                (note["thread_id"], NAME),
            )
        return
    mid = _memory_id(note)
    if text != note["text"]:
        [was] = db.execute("SELECT embedding FROM memories WHERE id=?", (mid,))
        memory.mark_chat(db, note["thread_id"], was["embedding"])
        memory.forget_offers(db, note["id"])
    if not text:
        remove(db, note)
        return
    stamp = now()
    try:
        db.execute(
            """UPDATE memories SET essence=?,embedding=?,date=?,
            observed_at=?,updated_at=? WHERE id=?""",
            (text, vector, stamp[:10], stamp, stamp, mid),
        )
    except sqlite3.IntegrityError as exc:
        raise ValueError("This note already exists in Knowledge.") from exc


def name_note(db) -> dict:
    """The note of the name, as it stands."""
    return next(note for note in approved(db) if note["id"] == NAME)


def change_name(db, name: str, origin: dict | None) -> None:
    """Call the person `name`, "" for no name, told or kept as `origin` says (the
    fields of a note; None: nothing is known of it)."""
    db.execute("UPDATE desktop_profile SET name=? WHERE id=1", (name,))
    if name and origin is not None:
        fields = ("thread_id", "turn_id", "source", "approval", "confidence")
        fields += ("observed_at",)
        db.execute(
            f"UPDATE owner_notes SET {','.join(f'{each}=?' for each in fields)} WHERE id=?",
            (*(origin[each] for each in fields), NAME),
        )


def _memory_id(note: dict) -> int:
    return int(note["memory_id"].split("-")[1])


# Where a note stands: the tables, and what finds its rows by the memory's id.
_ROWS = (
    ("memories", "id=?"),
    ("owner_notes", "memory_id=?"),
    (spaces.LINKS, "kind='memory' AND thing=CAST(? AS TEXT)"),
)


def remove(db, note: dict) -> dict[str, list[dict]]:
    """Take out a note other than the name. Its rows, by their table, as `put_back`
    takes them."""
    mid = _memory_id(note)
    rows = {
        table: [
            dict(row)
            for row in db.execute(f"SELECT * FROM {table} WHERE {which}", (mid,))
        ]
        for table, which in _ROWS
    }
    db.execute("DELETE FROM memories WHERE id=?", (mid,))
    spaces.unlink(db, "memory", [mid])
    return rows


def put_back(db, rows: dict[str, list[dict]]) -> None:
    """The rows of a note taken out (`remove`), written as they were. Not when Knowledge
    holds its words again, and not into a space that is gone."""
    [stood] = rows["memories"]
    if holds(db, stood["essence"]):
        return
    for table, _ in _ROWS:
        for row in rows[table]:
            if (
                table == spaces.LINKS
                and not db.execute(
                    "SELECT 1 FROM spaces WHERE id=?", (row["space_id"],)
                ).fetchone()
            ):
                continue
            db.execute(
                f"INSERT INTO {table} ({','.join(row)}) "
                f"VALUES ({','.join('?' * len(row))})",
                tuple(row.values()),
            )


def holds(db, text: str) -> bool:
    """Whether Knowledge holds these words."""
    return (
        db.execute("SELECT 1 FROM memories WHERE essence=?", (text,)).fetchone()
        is not None
    )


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
