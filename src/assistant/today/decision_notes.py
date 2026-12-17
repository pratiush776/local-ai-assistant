"""Publish the fictional notes as real Knowledge on the demo clock.

Only the reviewed snapshot may seed this trial. Standalone trials retain
inert padding. The product demo indexes approved notes as they become due.
A grant follows one version of a memory in its original active Space.
"""

import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import sqlite_vec

from assistant.memory import store as memory
from assistant.models import gateway
from assistant.spaces import store as spaces

from . import demo_profiles
from .findings import fingerprint


def _exists(db, table: str) -> bool:
    return bool(
        db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
        ).fetchone()
    )


def _profile(db):
    if _exists(db, "morning_demo") and demo_profiles.identity(db):
        return db.execute("""SELECT json_extract(context,'$.time_zone')
            FROM morning_demo WHERE id=1""").fetchone()
    return None


def product_enabled(db: sqlite3.Connection) -> bool:
    """The product must never serve a trial containing out-of-scope memories."""
    return _exists(db, "product_knowledge") and bool(
        db.execute(
            "SELECT 1 FROM product_knowledge WHERE profile=?",
            (demo_profiles.identity(db),),
        ).fetchone()
    )


def seed(path: Path, notes: list[dict], *, product: bool = False) -> None:
    """Initialize once. Never replay a seed over deletions or revoked grants."""
    if not path.is_file():
        raise ValueError("Prepare the fictional morning first.")
    with closing(sqlite3.connect(path)) as db, db:
        if not _profile(db):
            raise ValueError("A fictional morning is required.")
        if _exists(db, "decision_notes"):
            if product != product_enabled(db):
                raise ValueError("Use a fresh fictional Knowledge profile.")
            return
        # Let the app initialize both stores before doing one atomic seed.
        if spaces.every(path=path) or memory.list_memories(path=path):
            raise ValueError("Use an empty fictional Knowledge profile.")
        db.execute("BEGIN IMMEDIATE")
        if product:
            db.execute(
                "CREATE TABLE product_knowledge(profile TEXT PRIMARY KEY NOT NULL)"
            )
            db.execute(
                "INSERT INTO product_knowledge VALUES(?)", (demo_profiles.identity(db),)
            )
        db.execute("""CREATE TABLE decision_notes (
            id TEXT PRIMARY KEY NOT NULL, space_id INTEGER NOT NULL,
            available TEXT NOT NULL, approved INTEGER NOT NULL CHECK(approved IN (0,1)),
            memory_id INTEGER UNIQUE, pending TEXT, digest TEXT NOT NULL)""")
        add_fixture_notes(db, notes)
        # A later edit back to the same words, re-filing or unarchiving
        # cannot renew permission. No deleted content survives in the queue.
        for operation, condition in [
            ("UPDATE ON memories", "memory_id=OLD.id"),
            ("DELETE ON memories", "memory_id=OLD.id"),
            (
                "DELETE ON space_links",
                "OLD.kind='memory' AND space_id=OLD.space_id AND CAST(memory_id AS TEXT)=OLD.thing",
            ),
            ("UPDATE OF state,name ON spaces", "space_id=OLD.id"),
            ("DELETE ON spaces", "space_id=OLD.id"),
        ]:
            name = operation.split()[0] + "_" + operation.split()[-1]
            db.execute(f"""CREATE TRIGGER decision_retire_{name} AFTER {operation}
                BEGIN UPDATE decision_notes SET approved=0,pending=NULL WHERE {condition}; END""")


def add_fixture_notes(db: sqlite3.Connection, notes: list[dict]) -> None:
    """Add a reviewed batch to new Spaces in the caller's fictional transaction."""
    if not _profile(db) or not db.in_transaction:
        raise ValueError("A fictional seed transaction is required.")
    product = product_enabled(db)
    ids = {}
    now = datetime.now(UTC).isoformat(timespec="microseconds")
    for note in notes:
        key, name, text, available, approved = (
            note[k] for k in ("id", "space", "text", "available", "approved")
        )
        stamp = datetime.fromisoformat(available)
        if (
            not isinstance(key, str)
            or not key
            or not name
            or spaces.name_of(name) != name
            or not isinstance(text, str)
            or not text.strip()
            or type(approved) is not bool
            or stamp.tzinfo
            or stamp.isoformat(timespec="seconds") != available
        ):
            raise ValueError("Invalid fictional note.")
        # Even a never-approved note's Space name must stay out of the app.
        if product and not approved:
            continue
        if name not in ids:
            ids[name] = db.execute(
                """INSERT INTO spaces(name,name_key,made_at,changed_at)
                VALUES (?,?,?,?)""",
                (name, name.casefold(), now, now),
            ).lastrowid
        sid = ids[name]
        db.execute(
            "INSERT INTO decision_notes VALUES(?,?,?,?,NULL,?,?)",
            (
                key,
                sid,
                available,
                approved,
                text,
                fingerprint([key, sid, available, text]),
            ),
        )


def _embeddings(texts: list[str]) -> list[bytes]:
    """Use the local Knowledge writer's document prefix and vector format."""
    if gateway.server_url() not in (
        gateway.LOOPBACK_SERVER_URL,
        gateway.DEFAULT_SERVER_URL,
    ):
        raise ValueError("The product demo needs the local model server.")
    try:
        vectors = np.asarray(memory.embed(texts, "search_document"), dtype=np.float32)
    except Exception as exc:
        raise ValueError(
            "Could not index demo Knowledge with the local embedding model."
        ) from exc
    if (
        vectors.shape != (len(texts), 768)
        or not np.isfinite(vectors).all()
        or not vectors.any(axis=1).all()
    ):
        raise ValueError("Invalid embeddings for demo Knowledge.")
    return [sqlite_vec.serialize_float32(v) for v in vectors]


def sync(path: Path | sqlite3.Connection, at: datetime) -> None:
    """Use the caller's transaction when advancing or rewinding a live demo."""
    if isinstance(path, Path):
        if path.is_file():
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("BEGIN IMMEDIATE")
                sync(db, at)
        return
    db = path
    if not _exists(db, "decision_notes") or not (profile := _profile(db)):
        return
    modified = datetime.now(UTC).isoformat(timespec="microseconds")
    zone = ZoneInfo(profile[0])
    cutoff = at.isoformat(timespec="seconds")
    # Rewind only intact demo data. Detach the grant first, so our own
    # deletion cannot revoke the original permission on the next replay.
    future = db.execute(
        """SELECT n.id,n.space_id,n.available,n.digest,n.memory_id,m.essence
        FROM decision_notes n JOIN memories m ON m.id=n.memory_id
        WHERE n.available>? AND m.source_trace_id='decision:'||n.id""",
        (cutoff,),
    ).fetchall()
    for key, sid, when, digest, mid, text in future:
        if fingerprint([key, sid, when, text]) != digest:
            continue
        db.execute(
            "UPDATE decision_notes SET pending=CASE WHEN approved THEN ? END,memory_id=NULL WHERE id=?",
            (text, key),
        )
        spaces.unlink(db, "memory", [mid])
        db.execute("DELETE FROM memories WHERE id=?", (mid,))
        db.execute("UPDATE spaces SET changed_at=? WHERE id=?", (modified, sid))

    product = product_enabled(db)
    rows = db.execute(
        """SELECT n.id,n.space_id,n.available,n.pending,n.digest
        FROM decision_notes n JOIN spaces s ON s.id=n.space_id AND s.state='active'
        WHERE n.pending IS NOT NULL AND n.available<=? AND (n.approved=1 OR ?=0)
        ORDER BY n.available,n.id""",
        (cutoff, product),
    )
    due = [
        (key, sid, when, text)
        for key, sid, when, text, digest in rows
        if fingerprint([key, sid, when, text]) == digest
    ]
    if not due:
        return
    vectors = (
        _embeddings([row[3] for row in due]) if product else [bytes(3072)] * len(due)
    )
    for (key, sid, when, text), vector in zip(due, vectors, strict=True):
        stamp = (
            datetime.fromisoformat(when)
            .replace(tzinfo=zone)
            .astimezone(UTC)
            .isoformat(timespec="microseconds")
        )
        row = db.execute(
            """INSERT INTO memories
            (essence,embedding,date,created_at,updated_at,observed_at,source_trace_id)
            VALUES(?,?,?,?,?,?,?) ON CONFLICT(essence) DO NOTHING RETURNING id""",
            (text, vector, when[:10], stamp, stamp, stamp, "decision:" + key),
        ).fetchone()
        if row:
            db.execute("UPDATE spaces SET changed_at=? WHERE id=?", (modified, sid))
            db.execute(
                """INSERT INTO space_links(space_id,kind,thing,filed_by,filed_at)
                VALUES(?,'memory',?,'person',?)""",
                (sid, str(row[0]), stamp),
            )
        db.execute(
            "UPDATE decision_notes SET pending=NULL,memory_id=? WHERE id=?",
            (row[0] if row else None, key),
        )


def read(db: sqlite3.Connection, at: datetime) -> list[dict]:
    """Return only live, approved, self-contained memories. Never create tables."""
    if not _exists(db, "decision_notes") or not _profile(db):
        return []
    rows = db.execute(
        """SELECT n.id,s.id,s.name,m.essence,n.available,n.digest
        FROM decision_notes n JOIN memories m ON m.id=n.memory_id
        JOIN spaces s ON s.id=n.space_id AND s.state='active'
        JOIN space_links l ON l.space_id=s.id AND l.kind='memory' AND l.thing=CAST(m.id AS TEXT)
        WHERE n.approved=1 AND n.available<=? AND m.points_to IS NULL
        AND m.source_trace_id='decision:'||n.id ORDER BY n.available,n.id""",
        (at.isoformat(timespec="seconds"),),
    )
    return [
        {"id": key, "space": name, "text": text, "available": when}
        for key, sid, name, text, when, digest in rows
        if fingerprint([key, sid, when, text]) == digest
    ]
