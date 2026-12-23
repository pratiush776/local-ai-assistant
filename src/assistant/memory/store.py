"""Store knowledge in the unified shape and shortlist existing rows for consolidation.

Every entry is `id · essence(one-line) · date · points_to?`. The only structural
distinction is self-contained (no `points_to`) vs. a pointer (`points_to` names a
stable set of document ids where the detail lives). Pointers aim at documents, never
passages, so they survive re-ingestion/versioning.
"""

import json
import re
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import sqlite_vec
from pydantic import Field, field_validator

from ..knowledge.rag import embed
from ..models import gateway
from ..spaces import store as spaces
from ..storage import APP_DB_PATH
from .memory import FactCandidate, StoredFact, decide_write

MATCH_LIMIT = 5
RECALL_LIMIT = 3
# Chosen in Lesson 8.4: 17/32 vs 15/32 at 0.42 on the 32 prepared probes. No global
# cosine cutoff separates true matches (0.44-0.465) from hard-negative distractors
# (0.418-0.432); recall is a weak gate, so extraction quality carries the load (8.5).
RECALL_MAX_DISTANCE = 0.50


def within_recall(distance: float) -> bool:
    """Memory's kept-set policy, defined once: a match is recalled only within the
    distance cutoff. Shared by the chat-path recall() and the evidence layer, so "what
    counts as a recalled fact" lives in one place (mirrors rag.kept for files)."""
    return distance <= RECALL_MAX_DISTANCE


class MemoryRecord(StoredFact):
    source_trace_id: str
    date: str | None = None  # the date this knowledge is about (ISO)
    points_to: list[str] = Field(default_factory=list)  # [] = self-contained

    @field_validator("points_to", mode="before")
    @classmethod
    def _parse_points_to(cls, value):
        """Rows store the scope as a JSON array (or NULL); records carry a list."""
        if not value:
            return []
        return json.loads(value) if isinstance(value, str) else list(value)


class MemoryMatch(MemoryRecord):
    distance: float


def _dump_points_to(doc_ids) -> str | None:
    """A pointer scope serialises to a sorted JSON array; self-contained -> NULL."""
    return json.dumps(sorted(set(doc_ids))) if doc_ids else None


@contextmanager
def _connect(path: Path) -> Iterator[sqlite3.Connection]:
    """Open the memories, creating their tables when missing. What it deletes or
    overwrites is overwritten with zeros in the file (``secure_delete``), so the words
    of a memory erased or corrected are not left in the file's free space."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA secure_delete = ON")
        db.enable_load_extension(True)
        sqlite_vec.load(db)
        db.enable_load_extension(False)
        db.execute("""
            CREATE TABLE IF NOT EXISTS memories (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                essence TEXT NOT NULL UNIQUE,
                embedding BLOB NOT NULL,
                date TEXT,
                points_to TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                observed_at TEXT NOT NULL,
                source_trace_id TEXT NOT NULL
            )
        """)
        # Additive migration for a pre-Step-2 DB: rename the fact column to `essence`
        # and add the unified-shape fields. Existing rows become self-contained
        # entries (no pointer), dated by when they were observed.
        cols = {r[1] for r in db.execute("PRAGMA table_info(memories)")}
        if "text" in cols and "essence" not in cols:
            db.execute("ALTER TABLE memories RENAME COLUMN text TO essence")
            cols = (cols - {"text"}) | {"essence"}
        if "date" not in cols:
            db.execute("ALTER TABLE memories ADD COLUMN date TEXT")
            db.execute("UPDATE memories SET date = observed_at WHERE date IS NULL")
        if "points_to" not in cols:
            db.execute("ALTER TABLE memories ADD COLUMN points_to TEXT")
        # The mark a memory erased or corrected by the person leaves on the chat it
        # came from: no words, only the chat, the vector of the words erased or
        # replaced, and when (`mark_chat`). The chat's delete erases its marks
        # (`conversations.store`).
        db.execute("""
            CREATE TABLE IF NOT EXISTS erased_memories (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                thread_id TEXT NOT NULL,
                embedding BLOB NOT NULL,
                erased_at TEXT NOT NULL
            )
        """)
        db.execute(
            "CREATE INDEX IF NOT EXISTS idx_erased_memories_thread "
            "ON erased_memories(thread_id)"
        )
        db.commit()  # finish any legacy migration before a guarded insert
        yield db


# The source of a note about the person (`assistant.owner`): this, then the note's id.
OWNER = "owner:"


def _nearest(
    db: sqlite3.Connection, embedding: bytes, limit: int, *, notes: bool = True
) -> list[dict]:
    """The rows nearest to the vector, without the `notes` about the person when they
    are not wanted."""
    # A note can be visible in its Space without a usable embedding. Its
    # cosine distance is NULL, which would otherwise outrank every match.
    which = "1" if notes else f"source_trace_id NOT LIKE '{OWNER}%'"
    rows = db.execute(
        f"""
        SELECT id, essence, observed_at, source_trace_id, date, points_to,
               vec_distance_cosine(embedding, ?) AS distance
        FROM memories WHERE {which}
        ORDER BY distance NULLS LAST, id LIMIT ?
        """,
        (embedding, limit),
    )
    return [dict(row) for row in rows if row["distance"] is not None]


def _shortlist(path: Path, embedding: bytes) -> list[StoredFact]:
    """The facts a takeaway may repeat or update. A note about the person is none: it
    is theirs."""
    with _connect(path) as db:
        rows = _nearest(db, embedding, MATCH_LIMIT, notes=False)
    return [StoredFact.model_validate(row) for row in rows]


def rank_memories(user_msg: str, *, path: Path = APP_DB_PATH) -> list[MemoryMatch]:
    """Return the three nearest rows, including their distances and provenance."""
    if not user_msg.strip() or not path.exists():
        return []

    with _connect(path) as db:
        indexed = db.execute(
            "SELECT 1 FROM memories WHERE embedding <> zeroblob(length(embedding)) LIMIT 1"
        ).fetchone()
        if indexed is None:
            return []

        vector = embed([user_msg], "search_query")[0]
        query_embedding = sqlite_vec.serialize_float32(vector)
        rows = _nearest(db, query_embedding, RECALL_LIMIT)
    return [MemoryMatch.model_validate(row) for row in rows]


def recall(user_msg: str, *, path: Path = APP_DB_PATH) -> list[str]:
    """Return up to three current essences within the recall distance cutoff."""
    return [
        match.essence
        for match in rank_memories(user_msg, path=path)
        if within_recall(match.distance)
    ]


def list_memories(*, path: Path = APP_DB_PATH) -> list[MemoryRecord]:
    if not path.exists():
        return []
    with _connect(path) as db:
        rows = db.execute(
            "SELECT id, essence, observed_at, source_trace_id, date, points_to "
            "FROM memories ORDER BY updated_at DESC, id"
        )
        return [MemoryRecord.model_validate(dict(row)) for row in rows]


def _save(
    path: Path,
    essence: str,
    embedding: bytes,
    observed_at: datetime,
    source_trace_id: str,
    target: StoredFact | None,
    *,
    points_to=None,
    date: str | None = None,
    mark: bool = False,
    expected_doc: tuple[str, str] | None = None,
) -> int | None:
    """Insert the memory (`target` None), or put it in `target`'s place while the row
    is still that version and older. With `mark`, a correction that took effect leaves,
    in the same transaction, a mark with the replaced words' vector on the chat they
    came from (`mark_chat`), and the lines that offered them go (`forget_offers`)."""
    now = datetime.now(UTC).isoformat(timespec="microseconds")
    source_time = observed_at.astimezone(UTC).isoformat(timespec="microseconds")
    entry_date = date or source_time  # default: the date it was observed
    with _connect(path) as db:
        if target is None:
            # A memory can be erased or its source removed while the embedding
            # or reconciliation call runs. Re-check under the SQLite write lock.
            chat = _chat_of(source_trace_id)
            if chat or expected_doc:
                db.execute("BEGIN IMMEDIATE")
            if (
                chat
                and db.execute(
                    "SELECT 1 FROM erased_memories WHERE thread_id = ? "
                    "AND vec_distance_cosine(embedding, ?) <= ? LIMIT 1",
                    (chat, embedding, ERASED_NEAR_DISTANCE),
                ).fetchone()
            ):
                return None
            if (
                expected_doc
                and not db.execute(
                    "SELECT 1 FROM documents WHERE doc_id = ? AND blob_key = ? "
                    "AND status = 'active'",
                    expected_doc,
                ).fetchone()
            ):
                return None
            cursor = db.execute(
                """
                INSERT INTO memories
                    (essence, embedding, date, points_to,
                     created_at, updated_at, observed_at, source_trace_id)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(essence) DO NOTHING
                """,
                (
                    essence,
                    embedding,
                    entry_date,
                    _dump_points_to(points_to),
                    now,
                    now,
                    source_time,
                    source_trace_id,
                ),
            )
            return cursor.lastrowid if cursor.rowcount else None

        # A correction's UPDATE refreshes the essence + date; a pointer's scope is
        # merged separately (extend_points_to), never clobbered here.
        expected = target.observed_at.astimezone(UTC).isoformat(timespec="microseconds")
        # the vector of the words being replaced, for the mark (`mark`)
        before = db.execute(
            "SELECT source_trace_id, embedding FROM memories "
            "WHERE id = ? AND observed_at = ?",
            (target.id, expected),
        ).fetchone()
        cursor = db.execute(
            """
            UPDATE OR IGNORE memories
            SET essence = ?, embedding = ?, date = ?, updated_at = ?,
                observed_at = ?, source_trace_id = ?
            WHERE id = ? AND observed_at = ? AND observed_at < ?
            """,
            (
                essence,
                embedding,
                entry_date,
                now,
                source_time,
                source_trace_id,
                target.id,
                expected,
                source_time,
            ),
        )
        if not cursor.rowcount:
            return None
        if mark:
            chat = _origin(db, before["source_trace_id"])
            mark_chat(db, chat, before["embedding"])
            _forget_offers_of(db, before["source_trace_id"])
        return target.id


def add_entry(
    essence: str,
    *,
    points_to=None,
    date: str | None = None,
    observed_at: datetime,
    source_trace_id: str,
    lane: gateway.Lane = "foreground",
    path: Path = APP_DB_PATH,
) -> int | None:
    """Store one unified knowledge entry — self-contained, or a pointer when
    `points_to` (a set of stable document ids) is given. This is the write Step 3's
    distiller and ingestion will call. Returns the new row id, or None if an entry with
    this essence already exists. `lane` labels the embedding call."""
    essence = essence.strip()
    if not essence:
        raise ValueError("Essence cannot be blank.")
    if observed_at.utcoffset() is None:
        raise ValueError("The source observation time must include a timezone.")
    vector = sqlite_vec.serialize_float32(
        embed([essence], "search_document", lane=lane)[0]
    )
    return _save(
        path,
        essence,
        vector,
        observed_at,
        source_trace_id,
        None,
        points_to=points_to,
        date=date,
    )


def meaningful(text: str) -> bool:
    """Reject bare hesitations in a quote or a model's third-person restatement."""
    # Imported lazily because the profile store itself uses memory storage.
    from assistant.owner.extract import empty_thought

    phrase = " ".join(
        re.findall(r"\w+", text.casefold().replace("’", "").replace("'", ""))
    )
    phrase = re.sub(r"^(?:the )?user (?:says |said |reports )?", "", phrase)
    phrase = re.sub(r"^(?:doesnt|does not) ", "i do not ", phrase)
    phrase = re.sub(r"^(?:is|im) ", "i am ", phrase)
    return len(phrase.split()) > 1 and not empty_thought(phrase)


def consolidate(
    essence: str,
    *,
    evidence: str | None = None,
    observed_at: datetime,
    source_trace_id: str,
    lane: gateway.Lane = "foreground",
    path: Path = APP_DB_PATH,
) -> str:
    """Write one takeaway with memory-aware reconciliation, reusing the per-turn
    consolidation: shortlist the nearest existing essences and let the model decide
    ADD / UPDATE / NOOP, then write. This is what keeps the batch distiller (Step 3.2)
    from duplicating or contradicting what memory already holds. Returns the action.
    `lane` labels the model calls: the distiller, which nobody waits on, passes
    "background"."""
    essence = essence.strip()
    if not meaningful(essence) or (evidence is not None and not meaningful(evidence)):
        return "NOOP"
    vector = sqlite_vec.serialize_float32(
        embed([essence], "search_document", lane=lane)[0]
    )
    similar = _shortlist(path, vector)
    candidate = FactCandidate(
        text=essence, evidence=evidence or essence, status="confirmed"
    )
    decision = decide_write(candidate, similar, observed_at=observed_at, lane=lane)
    if decision.action == "ADD":
        wrote = _save(path, essence, vector, observed_at, source_trace_id, None)
        return "ADD" if wrote is not None else "NOOP"
    if decision.action == "UPDATE":
        target = next((r for r in similar if r.id == decision.target_id), None)
        if target is not None:
            # History retention: a superseding value does not erase the one it replaces.
            # Keep the old dated card and ADD the new value as its own dated card; the
            # reader resolves "current" vs "previous" by date. A previous value is just an
            # older-dated fact — one uniform shape, no separate "history" vocabulary. (The
            # in-place overwrite still exists for an explicit user edit via edit_memory.)
            wrote = _save(path, essence, vector, observed_at, source_trace_id, None)
            return "ADD" if wrote is not None else "NOOP"
    return "NOOP"


def index_document(
    doc_id: str,
    title: str,
    *,
    date: str | None = None,
    source_trace_id: str | None = None,
    expected_blob: str | None = None,
    path: Path = APP_DB_PATH,
) -> int | None:
    """Write an L2 pointer indexing a filed document: essence = its title, scope =
    {doc_id}. The shared 'a document is filed -> memory indexes it' step — uploads
    now, harvested conversation documents in Step 3.2. Smarter merging of pointers by
    subject is the distiller's reconciliation (3.2); here one document gets one
    pointer (a duplicate title no-ops on the unique-essence backstop)."""
    title = (title or "").strip()
    if not title:
        return None  # nothing to index on yet (titling produced no one-liner)
    vector = sqlite_vec.serialize_float32(
        embed([title], "search_document", lane="background")[0]
    )
    return _save(
        path,
        title,
        vector,
        datetime.now(UTC),
        source_trace_id or f"doc:{doc_id}",
        None,
        points_to={doc_id},
        date=date or None,
        expected_doc=(doc_id, expected_blob) if expected_blob else None,
    )


def extend_points_to(memory_id: int, doc_ids, *, path: Path = APP_DB_PATH) -> bool:
    """Union `doc_ids` into an entry's pointer scope (makes a self-contained entry a
    pointer, or grows an existing one). Pointer scopes merge rather than replace, so a
    second pointer for the same subject widens the first. Returns False if no such row."""
    with _connect(path) as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT points_to FROM memories WHERE id = ?", (memory_id,)
        ).fetchone()
        if row is None:
            return False
        current = json.loads(row["points_to"]) if row["points_to"] else []
        merged = _dump_points_to(set(current) | set(doc_ids))
        db.execute(
            "UPDATE memories SET points_to = ? WHERE id = ?", (merged, memory_id)
        )
        return True


def edit_memory(
    record: MemoryRecord, essence: str, *, path: Path = APP_DB_PATH
) -> bool:
    """Put `essence` in the memory's place, by hand. Its old words are overwritten in
    the database file (`_connect`); a write-ahead log the file keeps is the caller's to
    empty (`storage.empty_write_ahead_log`). The chat the memory came from is marked
    with the old words' vector, as an erase marks it, so that chat does not teach the
    old words again; the memory keeps its source, so a later erase or correction finds
    the same chat. Accepted with the mark:
    - that chat gets no write-up from then on (`conversations.distiller`);
    - its existing write-up, which holds the old words, is the caller's to erase;
    - a later takeaway of that chat near the old words is dropped, even one stating
      the corrected value."""
    essence = essence.strip()
    if not essence:
        raise ValueError("Memory text cannot be blank.")
    if essence == record.essence:
        return True
    observed_at = datetime.now(UTC)
    vector = sqlite_vec.serialize_float32(embed([essence], "search_document")[0])
    return (
        _save(
            path,
            essence,
            vector,
            observed_at,
            record.source_trace_id,
            record,
            mark=True,
        )
        is not None
    )


def _chat_of(source_trace_id: str) -> str | None:
    """The chat a memory came from, by its source (``thread:<id>``, as the distiller
    writes it); None for a source of any other form."""
    form, _, key = source_trace_id.partition(":")
    return key if form == "thread" and key else None


def _origin(db: sqlite3.Connection, source_trace_id: str) -> str | None:
    """The chat a memory or a note about the person came from, while either is there."""
    if not source_trace_id.startswith(OWNER):
        return _chat_of(source_trace_id)
    if not db.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'owner_notes'"
    ).fetchone():
        return None
    row = db.execute(
        "SELECT thread_id FROM owner_notes WHERE id = ?",
        (source_trace_id.removeprefix(OWNER),),
    ).fetchone()
    return None if row is None else row["thread_id"]


def mark_chat(db: sqlite3.Connection, chat: str | None, embedding: bytes) -> None:
    """Inside an erase's or a correction's transaction: a mark on the chat a memory
    came from, while that chat is one the person has (not deleted, not a job's): the
    chat's id, the vector of the words erased or replaced, and when."""
    if (
        chat is None
        or not db.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'conversations'"
        ).fetchone()
    ):
        return
    db.execute(
        "INSERT INTO erased_memories (thread_id, embedding, erased_at) "
        "SELECT ?, ?, ? WHERE EXISTS (SELECT 1 FROM conversations "
        "WHERE thread_id = ? AND status != 'deleted' AND job_id IS NULL)",
        (chat, embedding, datetime.now(UTC).isoformat(), chat),
    )


def _forget_offers_of(db: sqlite3.Connection, source_trace_id: str) -> None:
    if source_trace_id.startswith(OWNER):
        forget_offers(db, source_trace_id.removeprefix(OWNER))


def forget_offers(db: sqlite3.Connection, note_id: str) -> None:
    """Inside the transaction in which the person erases or corrects the note about them
    `note_id`: the lines that offered it in a chat (`assistant.still_open`) leave the
    record. They hold its words."""
    if db.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'thread_entries'"
    ).fetchone():
        db.execute(
            "DELETE FROM thread_entries WHERE kind = 'note' "
            "AND json_extract(payload, '$.data.offered') = ?",
            (note_id,),
        )


def _delete(
    memory_id: int, expected: StoredFact | None, path: Path, *, mark: bool
) -> bool:
    """Delete the memory (only while it is the version `expected`, when given), its
    words and vector overwritten in the file, and its links to the spaces it is filed
    in (`spaces.unlink`). In the same transaction the lines that offered it go
    (`forget_offers`), and with `mark` a mark is left on the chat it came from
    (`mark_chat`). A write-ahead log the file keeps is the caller's to
    empty (`storage.empty_write_ahead_log`)."""
    where, params = "id = ?", [memory_id]
    if expected is not None:
        where += " AND observed_at = ? AND essence = ?"
        params.extend(
            (
                expected.observed_at.astimezone(UTC).isoformat(timespec="microseconds"),
                expected.essence,
            )
        )
        if isinstance(expected, MemoryRecord):
            where += " AND source_trace_id = ?"
            params.append(expected.source_trace_id)
    with _connect(path) as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            f"SELECT source_trace_id, embedding FROM memories WHERE {where}", params
        ).fetchone()
        if row is None:
            return False
        chat = _origin(db, row["source_trace_id"])  # a note's goes with the memory
        db.execute("DELETE FROM memories WHERE id = ?", (memory_id,))
        spaces.unlink(db, "memory", [memory_id])
        _forget_offers_of(db, row["source_trace_id"])
        if mark:
            mark_chat(db, chat, row["embedding"])
    return True


def delete_memory(
    memory_id: int, *, expected: StoredFact | None = None, path: Path = APP_DB_PATH
) -> bool:
    """Forget a specific current memory when explicitly requested by the app, its words
    overwritten in the database file (`_delete`)."""
    return _delete(memory_id, expected, path, mark=False)


def erase_memory(
    memory_id: int, *, expected: StoredFact | None = None, path: Path = APP_DB_PATH
) -> bool:
    """The person erases a memory (the Knowledge app): it is deleted as
    `delete_memory` deletes it, and the chat it came from is marked, so that chat does
    not teach it again (`erased_near`). False when it is not there (or not the version
    `expected`)."""
    return _delete(memory_id, expected, path, mark=True)


def forget_pointers(doc_id: str, *, path: Path = APP_DB_PATH) -> int:
    """Delete every memory that points at the document `doc_id` alone, overwritten in
    the file as `delete_memory` overwrites, with its links to spaces. A pointer that
    also points at other documents keeps its other links and its source history.
    Returns how many went."""
    if not path.exists():
        return 0
    with _connect(path) as db:
        gone = [
            row["id"]
            for row in db.execute(
                "DELETE FROM memories WHERE points_to = ? RETURNING id",
                (_dump_points_to({doc_id}),),
            ).fetchall()
        ]
        shared = db.execute(
            "SELECT id, points_to FROM memories WHERE points_to IS NOT NULL "
            "AND EXISTS (SELECT 1 FROM json_each(points_to) WHERE value = ?)",
            (doc_id,),
        ).fetchall()
        for row in shared:
            remaining = set(json.loads(row["points_to"])) - {doc_id}
            db.execute(
                "UPDATE memories SET points_to = ? WHERE id = ?",
                (_dump_points_to(remaining), row["id"]),
            )
        spaces.unlink(db, "memory", gone)
    return len(gone)


def has_erased(thread_id: str, *, path: Path = APP_DB_PATH) -> bool:
    """Whether the person erased a memory that came from the chat `thread_id`."""
    return last_erasure(thread_id, path=path) != 0


def last_erasure(thread_id: str, *, path: Path = APP_DB_PATH) -> int:
    """Latest mark on this chat, including corrections. Zero if never marked."""
    if not path.exists():
        return 0
    with _connect(path) as db:
        return db.execute(
            "SELECT COALESCE(MAX(id), 0) FROM erased_memories WHERE thread_id = ?",
            (thread_id,),
        ).fetchone()[0]


# How near (cosine distance between two "search_document" vectors) a takeaway from a
# chat must be to a memory the person erased from that same chat to count as that
# memory said again. UNCALIBRATED: no deterministic "same fact" measure exists in the
# store (`consolidate` asks the model; `RECALL_MAX_DISTANCE` is a query-to-memory gate,
# too wide for two statements). Set from the one document-to-document "same thing"
# number in the code, `ingest.conflicts.NEAR_SIM` (0.88, same clause with a changed
# value, distance 0.12), a little wider so a rewording is caught. Too tight lets a
# reworded fact back in; too wide drops a different fact of that chat.
ERASED_NEAR_DISTANCE = 0.15


def erased_near(
    thread_id: str,
    essences: list[str],
    *,
    lane: gateway.Lane = "background",
    path: Path = APP_DB_PATH,
) -> list[bool]:
    """For each of `essences` (takeaways of the chat `thread_id`), whether it is within
    `ERASED_NEAR_DISTANCE` of a memory the person erased from that chat. The essences
    are embedded (one call, on `lane`) only when the chat has such a mark."""
    if not essences or not path.exists():
        return [False] * len(essences)
    with _connect(path) as db:
        marks = [
            np.frombuffer(row["embedding"], dtype=np.float32)
            for row in db.execute(
                "SELECT embedding FROM erased_memories WHERE thread_id = ?",
                (thread_id,),
            )
        ]
    marks = [each for each in marks if each.any()]  # a note may have had no vector
    if not marks:
        return [False] * len(essences)
    erased = np.stack(marks)
    erased = erased / np.linalg.norm(erased, axis=1, keepdims=True)
    near = []
    for vector in np.asarray(embed(essences, "search_document", lane=lane)):
        distances = 1.0 - erased @ (vector / np.linalg.norm(vector))
        near.append(bool(distances.min() <= ERASED_NEAR_DISTANCE))
    return near
