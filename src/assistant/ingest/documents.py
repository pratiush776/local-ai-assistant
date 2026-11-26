"""The documents registry (K0.2): one durable row per logical document.

Separates the three identities the PM called out:
  - doc_id       the STABLE system identity — chunks key on it, K1 memory points to it,
                 and it survives both a rename and a content update. Never changes.
  - blob_key     the CURRENT version's content sha (the bytes in the blob store).
                 MUTABLE: "Replace" in the conflict pass re-versions under the same doc_id.
  - display_name the HUMAN label (default: the filename), renamable.

`status` (active | pending_review | superseded) is forward-prep for the document-
conflict pass that lands right after K0.2: it quarantines a near-duplicate upload as
`pending_review` before it goes live, and marks a replaced version `superseded`. K0.2
only ever writes `active`.

K1 adds two more doc-level facets here:
  - content_date  the single date the document is *about* (ISO YYYY-MM-DD), model-
                  extracted at ingest — distinct from created_at (when we ingested it).
                  Fuzzy, nullable ('' when none is shown); feeds "latest"/"newer".
  - user_label    an optional, AUTHORITATIVE type the human gave at upload ("my auto
                  policy"). Never model-guessed, often ''. The categorical/model-derived
                  doc_type is deferred to K3, where a real query defines the facet.
"""

import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from ..storage import APP_DB_PATH


@dataclass
class Document:
    doc_id: str
    display_name: str
    blob_key: str
    status: str
    title: str  # model-generated one-liner ("what is this doc") — KC's verify signal
    content_date: str  # ISO date the doc is *about* (K1), '' if none; != created_at
    user_label: str  # human-given type at upload (K1), '' if none; never model-guessed
    created_at: str
    updated_at: str


@contextmanager
def _connect(path: Path) -> Iterator[sqlite3.Connection]:
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("""
            CREATE TABLE IF NOT EXISTS documents (
                doc_id TEXT PRIMARY KEY,
                display_name TEXT NOT NULL,
                blob_key TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'active',
                title TEXT NOT NULL DEFAULT '',
                content_date TEXT NOT NULL DEFAULT '',
                user_label TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)
        # additive migrations for a pre-existing table (no backcompat, just no crash)
        cols = {r[1] for r in db.execute("PRAGMA table_info(documents)")}
        for col in ("title", "content_date", "user_label"):
            if col not in cols:
                db.execute(
                    f"ALTER TABLE documents ADD COLUMN {col} TEXT NOT NULL DEFAULT ''"
                )
        yield db


def _doc(r: sqlite3.Row) -> Document:
    return Document(
        doc_id=r["doc_id"],
        display_name=r["display_name"],
        blob_key=r["blob_key"],
        status=r["status"],
        title=r["title"],
        content_date=r["content_date"],
        user_label=r["user_label"],
        created_at=r["created_at"],
        updated_at=r["updated_at"],
    )


def _now() -> str:
    return datetime.now(UTC).isoformat()


def get_or_create(
    blob_key: str,
    display_name: str,
    *,
    user_label: str = "",
    db_path: Path = APP_DB_PATH,
) -> tuple[Document, bool]:
    """Resolve identical content to one document: if a document already has this
    `blob_key`, return it (created=False); otherwise mint a new stable doc_id
    (created=True). This is where whole-file dedup lives — two files with different
    names but identical bytes map to the same document. `user_label` is the optional,
    human-given type carried in from an in-chat upload ('' when none)."""
    with _connect(db_path) as db:
        row = db.execute(
            "SELECT * FROM documents WHERE blob_key = ? ORDER BY created_at LIMIT 1",
            (blob_key,),
        ).fetchone()
        if row is not None:
            return _doc(row), False
        doc_id = uuid.uuid4().hex
        now = _now()
        db.execute(
            "INSERT INTO documents (doc_id, display_name, blob_key, status, title, "
            "content_date, user_label, created_at, updated_at) "
            "VALUES (?, ?, ?, 'active', '', '', ?, ?, ?)",
            (doc_id, display_name, blob_key, user_label, now, now),
        )
        return (
            Document(
                doc_id, display_name, blob_key, "active", "", "", user_label, now, now
            ),
            True,
        )


def get(doc_id: str, *, db_path: Path = APP_DB_PATH) -> Document | None:
    with _connect(db_path) as db:
        r = db.execute("SELECT * FROM documents WHERE doc_id = ?", (doc_id,)).fetchone()
        return _doc(r) if r else None


def display_name(source: str, *, db_path: Path = APP_DB_PATH) -> str:
    """Resolve a chunk's stored `source` to a human label. A registered doc_id maps to
    its (renamable) display_name; anything else — a CLI/eval corpus ingested with a
    filename as its source, which never entered the registry — falls back to its own
    basename. So mixed corpora render cleanly without a registry lookup failing."""
    doc = get(source, db_path=db_path)
    if doc is not None:
        return doc.display_name
    return Path(source).name


def rename(doc_id: str, new_name: str, *, db_path: Path = APP_DB_PATH) -> bool:
    with _connect(db_path) as db:
        cur = db.execute(
            "UPDATE documents SET display_name = ?, updated_at = ? WHERE doc_id = ?",
            (new_name, _now(), doc_id),
        )
        return cur.rowcount > 0


def set_title(doc_id: str, title: str, *, db_path: Path = APP_DB_PATH) -> bool:
    """Store the model-generated one-liner (KC's verify signal / review evidence)."""
    with _connect(db_path) as db:
        cur = db.execute(
            "UPDATE documents SET title = ?, updated_at = ? WHERE doc_id = ?",
            (title[:300], _now(), doc_id),
        )
        return cur.rowcount > 0


def set_content_date(
    doc_id: str, iso_date: str, *, db_path: Path = APP_DB_PATH
) -> bool:
    """Store the model-extracted primary date (ISO YYYY-MM-DD, or '' when none)."""
    with _connect(db_path) as db:
        cur = db.execute(
            "UPDATE documents SET content_date = ?, updated_at = ? WHERE doc_id = ?",
            (iso_date, _now(), doc_id),
        )
        return cur.rowcount > 0


def set_user_label(doc_id: str, label: str, *, db_path: Path = APP_DB_PATH) -> bool:
    """Store/clear the human-given type (authoritative; never model-guessed)."""
    with _connect(db_path) as db:
        cur = db.execute(
            "UPDATE documents SET user_label = ?, updated_at = ? WHERE doc_id = ?",
            (label[:100], _now(), doc_id),
        )
        return cur.rowcount > 0


def set_blob_key(doc_id: str, blob_key: str, *, db_path: Path = APP_DB_PATH) -> bool:
    """Re-version a document in place: point it at a new blob under the SAME doc_id
    (the 'Replace' resolution — keeps the identity K1 memory pointers rely on)."""
    with _connect(db_path) as db:
        cur = db.execute(
            "UPDATE documents SET blob_key = ?, updated_at = ? WHERE doc_id = ?",
            (blob_key, _now(), doc_id),
        )
        return cur.rowcount > 0


def delete(doc_id: str, *, db_path: Path = APP_DB_PATH) -> bool:
    """Remove a document row (the provisional pending doc after Replace, or a cancelled
    upload). The content-addressed blob is left in place (cheap; GC is a later cleanup)."""
    with _connect(db_path) as db:
        cur = db.execute("DELETE FROM documents WHERE doc_id = ?", (doc_id,))
        return cur.rowcount > 0


def set_status(doc_id: str, status: str, *, db_path: Path = APP_DB_PATH) -> bool:
    """Forward-prep for the conflict pass (active | pending_review | superseded)."""
    with _connect(db_path) as db:
        cur = db.execute(
            "UPDATE documents SET status = ?, updated_at = ? WHERE doc_id = ?",
            (status, _now(), doc_id),
        )
        return cur.rowcount > 0


def list_documents(*, db_path: Path = APP_DB_PATH) -> list[Document]:
    with _connect(db_path) as db:
        rows = db.execute("SELECT * FROM documents ORDER BY created_at DESC").fetchall()
        return [_doc(r) for r in rows]
