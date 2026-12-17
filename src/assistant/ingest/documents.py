"""The documents registry (K0.2): one durable row per logical document.

Separates the three identities the PM called out:
  - doc_id       the STABLE system identity — chunks key on it, K1 memory points to it,
                 and it survives both a rename and a content update. Never changes.
  - blob_key     the CURRENT version's content sha (the bytes in the blob store).
                 MUTABLE: "Replace" in the conflict pass re-versions under the same doc_id.
  - display_name the HUMAN label (default: the filename), renamable.

A near-duplicate waits in `pending_review` before it goes live. A document
being erased is hidden from readers until the last of its bytes is removed.

K1 adds one doc-level facet here:
  - content_date  the single date the document is *about* (ISO YYYY-MM-DD), model-
                  extracted at ingest — distinct from created_at (when we ingested it).
                  Fuzzy, nullable ('' when none is shown); feeds "latest"/"newer".

The type facet (`doc_type`, and a human-given `user_label`) is deferred to K3, where a
real query defines what the filter needs and the upload UI captures the human's framing
together — the title already carries kind+subject, so there is nothing load-bearing to
store here yet.
"""

import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from ..spaces import store as spaces
from ..storage import APP_DB_PATH

# One extra character tells the file page when it must show "Cut here".
MOST_FILE_TEXT = 200_000
_CACHE_LIMIT = MOST_FILE_TEXT + 1


@dataclass
class Document:
    doc_id: str
    display_name: str
    blob_key: str
    status: str
    title: str  # model-generated one-liner ("what is this doc") — KC's verify signal
    content_date: str  # ISO date the doc is *about* (K1), '' if none; != created_at
    created_at: str
    updated_at: str
    # Provenance for legible citations (Step 3): how this document came to exist.
    #   upload       — a file/paste the user brought (origin_ref = '')
    #   conversation — distilled from a chat thread (origin_ref = the thread id)
    #   (web is a future *tool*, cited inline, not a stored document)
    origin: str = "upload"
    origin_ref: str = ""


@contextmanager
def _connect(path: Path) -> Iterator[sqlite3.Connection]:
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA secure_delete = ON")  # a row deleted is overwritten
        db.execute("""
            CREATE TABLE IF NOT EXISTS documents (
                doc_id TEXT PRIMARY KEY,
                display_name TEXT NOT NULL,
                blob_key TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'active',
                title TEXT NOT NULL DEFAULT '',
                content_date TEXT NOT NULL DEFAULT '',
                origin TEXT NOT NULL DEFAULT 'upload',
                origin_ref TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)
        # additive migrations for a pre-existing table (no backcompat, just no crash)
        cols = {r[1] for r in db.execute("PRAGMA table_info(documents)")}
        for col in ("title", "content_date", "origin_ref"):
            if col not in cols:
                db.execute(
                    f"ALTER TABLE documents ADD COLUMN {col} TEXT NOT NULL DEFAULT ''"
                )
        if "origin" not in cols:  # existing rows are uploads
            db.execute(
                "ALTER TABLE documents ADD COLUMN origin TEXT NOT NULL DEFAULT 'upload'"
            )
        # The text read from a document's current version, for the page (`kept_text`).
        db.execute("""
            CREATE TABLE IF NOT EXISTS document_texts (
                doc_id TEXT PRIMARY KEY,
                blob_key TEXT NOT NULL,
                text TEXT NOT NULL
            )
        """)
        # A previous version capped only the HTTP response. Trim those caches
        # once, retaining exactly what the page needs, without parsing again.
        db.execute(
            "CREATE TABLE IF NOT EXISTS done_once (name TEXT PRIMARY KEY, done_at TEXT)"
        )
        if not db.execute(
            "SELECT 1 FROM done_once WHERE name = 'file_text_cap'"
        ).fetchone():
            with db:
                db.execute(
                    "UPDATE document_texts SET text = substr(text, 1, ?) WHERE length(text) > ?",
                    (_CACHE_LIMIT, _CACHE_LIMIT),
                )
                db.execute(
                    "INSERT OR IGNORE INTO done_once (name, done_at) VALUES ('file_text_cap', ?)",
                    (_now(),),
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
        created_at=r["created_at"],
        updated_at=r["updated_at"],
        origin=r["origin"],
        origin_ref=r["origin_ref"],
    )


def _now() -> str:
    return datetime.now(UTC).isoformat()


def get_or_create(
    blob_key: str,
    display_name: str,
    *,
    origin: str = "upload",
    origin_ref: str = "",
    db_path: Path = APP_DB_PATH,
) -> tuple[Document, bool]:
    """Resolve identical content to one document: if a document already has this
    `blob_key`, return it (created=False); otherwise mint a new stable doc_id
    (created=True). This is where whole-file dedup lives — two files with different
    names but identical bytes from the same source map to the same document. `origin`/`origin_ref` record
    provenance (upload by default; 'conversation' + a thread id for a harvested doc)."""
    # The same bytes can be an upload and the write-up of several independent
    # chats. Share the bytes, but give each source its own erasure boundary.
    with _connect(db_path) as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT * FROM documents WHERE blob_key = ? AND origin = ? AND origin_ref = ? "
            "AND status != 'erasing' ORDER BY created_at LIMIT 1",
            (blob_key, origin, origin_ref),
        ).fetchone()
        if row is not None:
            return _doc(row), False
        doc_id = uuid.uuid4().hex
        now = _now()
        db.execute(
            "INSERT INTO documents (doc_id, display_name, blob_key, status, title, "
            "content_date, origin, origin_ref, created_at, updated_at) "
            "VALUES (?, ?, ?, 'active', '', '', ?, ?, ?, ?)",
            (doc_id, display_name, blob_key, origin, origin_ref, now, now),
        )
        return (
            Document(
                doc_id,
                display_name,
                blob_key,
                "active",
                "",
                "",
                now,
                now,
                origin,
                origin_ref,
            ),
            True,
        )


def get(
    doc_id: str, *, db_path: Path = APP_DB_PATH, include_erasing: bool = False
) -> Document | None:
    with _connect(db_path) as db:
        r = db.execute("SELECT * FROM documents WHERE doc_id = ?", (doc_id,)).fetchone()
        return _doc(r) if r and (include_erasing or r["status"] != "erasing") else None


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


def set_blob_key(doc_id: str, blob_key: str, *, db_path: Path = APP_DB_PATH) -> bool:
    """Re-version a document in place: point it at a new blob under the SAME doc_id
    (the 'Replace' resolution — keeps the identity K1 memory pointers rely on). The
    text kept from the version before goes with it (`kept_text`)."""
    with _connect(db_path) as db:
        cur = db.execute(
            "UPDATE documents SET blob_key = ?, updated_at = ? WHERE doc_id = ?",
            (blob_key, _now(), doc_id),
        )
        db.execute(
            "DELETE FROM document_texts WHERE doc_id = ? AND blob_key != ?",
            (doc_id, blob_key),
        )
        return cur.rowcount > 0


def kept_text(doc_id: str, blob_key: str, *, db_path: Path = APP_DB_PATH) -> str | None:
    """The text read from the version `blob_key` of the document, as `keep_text` kept
    it; None when none is kept for that version."""
    with _connect(db_path) as db:
        row = db.execute(
            "SELECT text FROM document_texts WHERE doc_id = ? AND blob_key = ?",
            (doc_id, blob_key),
        ).fetchone()
        return None if row is None else row["text"]


def keep_text(
    doc_id: str, blob_key: str, text: str, *, db_path: Path = APP_DB_PATH
) -> bool:
    """Keep `text`, read from the version `blob_key` of the document, in place of any
    text kept for it: only while the document is there at that version, checked in the
    same statement, so a text read while the document was deleted or re-versioned is
    not kept. Whether it was kept."""
    with _connect(db_path) as db:
        cur = db.execute(
            "INSERT OR REPLACE INTO document_texts (doc_id, blob_key, text) "
            "SELECT doc_id, blob_key, ? FROM documents WHERE doc_id = ? AND blob_key = ? "
            "AND status != 'erasing'",
            (text[:_CACHE_LIMIT], doc_id, blob_key),
        )
        return cur.rowcount > 0


def delete(doc_id: str, *, db_path: Path = APP_DB_PATH) -> bool:
    """Remove a document row (the provisional pending doc after Replace, or a cancelled
    upload), the text kept from it (`kept_text`) and its links to the spaces it is filed
    in (`spaces.unlink`), in one transaction. The content-addressed blob is left in
    place (cheap; GC is a later cleanup)."""
    with _connect(db_path) as db:
        cur = db.execute("DELETE FROM documents WHERE doc_id = ?", (doc_id,))
        db.execute("DELETE FROM document_texts WHERE doc_id = ?", (doc_id,))
        spaces.unlink(db, "file", [doc_id])
        return cur.rowcount > 0


def set_status(doc_id: str, status: str, *, db_path: Path = APP_DB_PATH) -> bool:
    """An erasure is terminal. Keep the version keys needed for a retry,
    detach cached words and links, and prevent new claims in this transaction."""
    with _connect(db_path) as db:
        cur = db.execute(
            "UPDATE documents SET status = ?, updated_at = ? WHERE doc_id = ? "
            "AND status != 'erasing'",
            (status, _now(), doc_id),
        )
        if cur.rowcount and status == "erasing":
            db.execute(
                "UPDATE documents SET display_name='', title='', content_date='' WHERE doc_id=?",
                (doc_id,),
            )
            db.execute("DELETE FROM document_texts WHERE doc_id = ?", (doc_id,))
            spaces.unlink(db, "file", [doc_id])
            if db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='ingestion_tasks'"
            ).fetchone():
                db.execute(
                    "UPDATE ingestion_tasks SET status='erasing', display_name='', "
                    "result=NULL, error=NULL WHERE doc_id=?",
                    (doc_id,),
                )
        return cur.rowcount > 0


def list_documents(*, db_path: Path = APP_DB_PATH) -> list[Document]:
    with _connect(db_path) as db:
        rows = db.execute(
            "SELECT * FROM documents WHERE status != 'erasing' ORDER BY created_at DESC"
        ).fetchall()
        return [_doc(r) for r in rows]


def pending_erasure(*, db_path: Path = APP_DB_PATH) -> list[str]:
    """Sources hidden until a failed or interrupted removal finishes."""
    with _connect(db_path) as db:
        return [
            r[0]
            for r in db.execute("SELECT doc_id FROM documents WHERE status = 'erasing'")
        ]


def for_origin_ref(
    origin_ref: str, *, origin: str = "conversation", db_path: Path = APP_DB_PATH
) -> Document | None:
    """The document harvested from a given source (e.g. a conversation thread id), if
    one exists. Used to supersede a thread's prior write-up on re-harvest rather than
    duplicate it."""
    if not origin_ref:
        return None
    with _connect(db_path) as db:
        r = db.execute(
            "SELECT * FROM documents WHERE origin_ref = ? AND origin = ? "
            "AND status != 'erasing' ORDER BY created_at LIMIT 1",
            (origin_ref, origin),
        ).fetchone()
        return _doc(r) if r else None
