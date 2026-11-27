"""Store knowledge in the unified shape and shortlist existing rows for consolidation.

Every entry is `id · essence(one-line) · date · points_to?`. The only structural
distinction is self-contained (no `points_to`) vs. a pointer (`points_to` names a
stable set of document ids where the detail lives). Pointers aim at documents, never
passages, so they survive re-ingestion/versioning.
"""

import json
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path

import sqlite_vec
from pydantic import Field, field_validator

from ..knowledge.rag import embed
from ..storage import APP_DB_PATH
from .memory import FactCandidate, StoredFact, decide_write, extract_facts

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
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.row_factory = sqlite3.Row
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
        yield db


def _shortlist(path: Path, embedding: bytes) -> list[StoredFact]:
    with _connect(path) as db:
        rows = db.execute(
            """
            SELECT id, essence, observed_at FROM memories
            ORDER BY vec_distance_cosine(embedding, ?), id LIMIT ?
            """,
            (embedding, MATCH_LIMIT),
        )
        return [StoredFact.model_validate(dict(row)) for row in rows]


def rank_memories(user_msg: str, *, path: Path = APP_DB_PATH) -> list[MemoryMatch]:
    """Return the three nearest rows, including their distances and provenance."""
    if not user_msg.strip() or not path.exists():
        return []

    with _connect(path) as db:
        if db.execute("SELECT 1 FROM memories LIMIT 1").fetchone() is None:
            return []

        vector = embed([user_msg], "search_query")[0]
        query_embedding = sqlite_vec.serialize_float32(vector)
        rows = db.execute(
            """
            SELECT id, essence, observed_at, source_trace_id, date, points_to,
                   vec_distance_cosine(embedding, ?) AS distance
            FROM memories
            ORDER BY distance, id LIMIT ?
            """,
            (query_embedding, RECALL_LIMIT),
        ).fetchall()
    return [MemoryMatch.model_validate(dict(row)) for row in rows]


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
) -> int | None:
    now = datetime.now(UTC).isoformat(timespec="microseconds")
    source_time = observed_at.astimezone(UTC).isoformat(timespec="microseconds")
    entry_date = date or source_time  # default: the date it was observed
    with _connect(path) as db:
        if target is None:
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

        # A consolidation/edit UPDATE refreshes the essence + date; a pointer's scope is
        # merged separately (extend_points_to), never clobbered here.
        expected = target.observed_at.astimezone(UTC).isoformat(timespec="microseconds")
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
        return target.id if cursor.rowcount else None


def add_entry(
    essence: str,
    *,
    points_to=None,
    date: str | None = None,
    observed_at: datetime,
    source_trace_id: str,
    path: Path = APP_DB_PATH,
) -> int | None:
    """Store one unified knowledge entry — self-contained, or a pointer when
    `points_to` (a set of stable document ids) is given. This is the write Step 3's
    distiller and ingestion will call. Returns the new row id, or None if an entry with
    this essence already exists."""
    essence = essence.strip()
    if not essence:
        raise ValueError("Essence cannot be blank.")
    if observed_at.utcoffset() is None:
        raise ValueError("The source observation time must include a timezone.")
    vector = sqlite_vec.serialize_float32(embed([essence], "search_document")[0])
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


def consolidate(
    essence: str,
    *,
    evidence: str | None = None,
    observed_at: datetime,
    source_trace_id: str,
    model: str,
    path: Path = APP_DB_PATH,
) -> str:
    """Write one takeaway with memory-aware reconciliation, reusing the per-turn
    consolidation: shortlist the nearest existing essences and let the model decide
    ADD / UPDATE / NOOP, then write. This is what keeps the batch distiller (Step 3.2)
    from duplicating or contradicting what memory already holds. Returns the action."""
    essence = essence.strip()
    if not essence:
        return "NOOP"
    vector = sqlite_vec.serialize_float32(embed([essence], "search_document")[0])
    similar = _shortlist(path, vector)
    candidate = FactCandidate(
        text=essence, evidence=evidence or essence, status="confirmed"
    )
    decision = decide_write(candidate, similar, observed_at=observed_at, model=model)
    if decision.action == "ADD":
        _save(path, essence, vector, observed_at, source_trace_id, None)
        return "ADD"
    if decision.action == "UPDATE":
        target = next((r for r in similar if r.id == decision.target_id), None)
        if target is not None:
            _save(path, essence, vector, observed_at, source_trace_id, target)
            return "UPDATE"
    return "NOOP"


def index_document(
    doc_id: str,
    title: str,
    *,
    date: str | None = None,
    source_trace_id: str | None = None,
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
    return add_entry(
        title,
        points_to={doc_id},
        date=date or None,
        observed_at=datetime.now(UTC),
        source_trace_id=source_trace_id or f"doc:{doc_id}",
        path=path,
    )


def extend_points_to(memory_id: int, doc_ids, *, path: Path = APP_DB_PATH) -> bool:
    """Union `doc_ids` into an entry's pointer scope (makes a self-contained entry a
    pointer, or grows an existing one). Pointer scopes merge rather than replace, so a
    second pointer for the same subject widens the first. Returns False if no such row."""
    with _connect(path) as db:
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


def store_turn(
    turn: str,
    *,
    observed_at: datetime,
    source_trace_id: str,
    model: str,
    path: Path = APP_DB_PATH,
) -> Iterator[dict]:
    """Yield each committed write (or NOOP) as the turn is consolidated."""
    if observed_at.utcoffset() is None:
        raise ValueError("The source observation time must include a timezone.")
    facts = extract_facts(turn, model=model)
    if not facts:
        return
    vectors = embed([fact.text for fact in facts], "search_document")
    for fact, vector in zip(facts, vectors, strict=True):
        embedding = sqlite_vec.serialize_float32(vector)
        similar = _shortlist(path, embedding)
        decision = decide_write(fact, similar, observed_at=observed_at, model=model)
        row_id = None
        target = None
        if decision.action in ("ADD", "UPDATE"):
            target = next(
                (row for row in similar if row.id == decision.target_id), None
            )
            if decision.action == "ADD" or target is not None:
                row_id = _save(
                    path, fact.text, embedding, observed_at, source_trace_id, target
                )
        yield {
            "action": decision.action if row_id is not None else "NOOP",
            "id": row_id,
            "candidate": fact.text,
            "evidence": fact.evidence,
            "previous": target.essence
            if row_id is not None and target is not None
            else None,
            "reason": (
                "The row changed or the value already exists."
                if decision.action in ("ADD", "UPDATE") and row_id is None
                else None
            ),
        }


def edit_memory(
    record: MemoryRecord, essence: str, *, path: Path = APP_DB_PATH
) -> bool:
    essence = essence.strip()
    if not essence:
        raise ValueError("Memory text cannot be blank.")
    if essence == record.essence:
        return True
    observed_at = datetime.now(UTC)
    vector = sqlite_vec.serialize_float32(embed([essence], "search_document")[0])
    return (
        _save(path, essence, vector, observed_at, record.source_trace_id, record)
        is not None
    )


def delete_memory(
    memory_id: int, *, expected: StoredFact | None = None, path: Path = APP_DB_PATH
) -> bool:
    """Forget a specific current memory when explicitly requested by the app."""
    with _connect(path) as db:
        if expected is not None:
            version = expected.observed_at.astimezone(UTC).isoformat(
                timespec="microseconds"
            )
            return bool(
                db.execute(
                    "DELETE FROM memories WHERE id = ? AND observed_at = ?",
                    (memory_id, version),
                ).rowcount
            )
        return bool(
            db.execute("DELETE FROM memories WHERE id = ?", (memory_id,)).rowcount
        )
