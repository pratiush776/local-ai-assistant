"""Document-conflict detection + the review queue (KC step 2).

The hazard: an updated document re-uploaded under a new name becomes a *second*
document, so both versions are retrievable and the model can serve the stale value.

Detection is a **tripwire, not a classifier** — there is no deterministic way to know
"update" vs. "distinct sibling", so we detect *similarity* (deterministic, over chunk
embeddings) and surface it for a human to classify. The embedding signal TRIPS; the
model-written title (recorded as `title_sim`) VERIFIES / gives the human evidence. A
flagged upload is HELD (never written to the retrievable store), so the invariant —
no stale version silently live — holds by construction.

Thresholds are **provisional and generous** (err toward asking); final calibration is
K6 (calibration is terminal — don't freeze a number on a pipeline still changing).
The detector is signal-shaped so K1's `doc_type` can join as a third signal later.
"""

import sqlite3
from collections import defaultdict
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

from ..storage import APP_DB_PATH

# --- provisional thresholds (K6 calibrates) ---
EXACT_SIM = 0.995  # near-identical chunk (an unchanged section)
NEAR_SIM = 0.88  # same clause, changed value (the dangerous case) — not novel
CAND_CENTROID_SIM = 0.90  # doc-level similarity that trips review (generous)
CAND_OVERLAP_FRAC = 0.50  # or this fraction of the new doc overlaps an existing one


@dataclass
class ConflictCandidate:
    matched_doc_id: str
    centroid_sim: float
    exact: int  # new chunks identical to one in the matched doc
    near: int  # new chunks that are near-duplicates (same topic, changed value)
    novel: int  # new chunks with no close match


def _unit(v: np.ndarray) -> np.ndarray:
    n = np.linalg.norm(v)
    return v / n if n else v


def detect(
    new_vecs, new_doc_id: str, existing: list[tuple[str, str, np.ndarray]]
) -> list[ConflictCandidate]:
    """Flag existing documents the new one resembles, strongest first. Embedding-only
    (deterministic); the title signal is attached as evidence at record time."""
    new = np.asarray(new_vecs, dtype=np.float32)
    if new.ndim == 1:
        new = new[None, :]
    if len(new) == 0:
        return []
    new = new / np.clip(np.linalg.norm(new, axis=1, keepdims=True), 1e-12, None)

    by_doc: dict[str, list[np.ndarray]] = defaultdict(list)
    for doc_id, _cid, vec in existing:
        if doc_id != new_doc_id:  # never compare a (retried) doc against itself
            by_doc[doc_id].append(np.asarray(vec, dtype=np.float32))

    new_centroid = _unit(new.mean(axis=0))
    out: list[ConflictCandidate] = []
    for doc_id, vecs in by_doc.items():
        m = np.vstack(vecs)
        m = m / np.clip(np.linalg.norm(m, axis=1, keepdims=True), 1e-12, None)
        centroid_sim = float(new_centroid @ _unit(m.mean(axis=0)))
        best = (new @ m.T).max(axis=1)  # each new chunk's nearest existing chunk
        exact = int((best >= EXACT_SIM).sum())
        near = int(((best >= NEAR_SIM) & (best < EXACT_SIM)).sum())
        novel = int((best < NEAR_SIM).sum())
        overlap = (exact + near) / len(new)
        if centroid_sim >= CAND_CENTROID_SIM or overlap >= CAND_OVERLAP_FRAC:
            out.append(ConflictCandidate(doc_id, centroid_sim, exact, near, novel))
    out.sort(key=lambda c: (c.exact + c.near, c.centroid_sim), reverse=True)
    return out


# ---- the review queue ----
@dataclass
class Conflict:
    id: int
    pending_doc_id: str  # the held upload awaiting a decision
    matched_doc_id: str  # the existing doc it resembles
    centroid_sim: float
    exact: int
    near: int
    novel: int
    title_sim: float | None  # the verify signal (None if a title was missing)
    status: str  # open | resolved
    created_at: str


@contextmanager
def _connect(path: Path) -> Iterator[sqlite3.Connection]:
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("""
            CREATE TABLE IF NOT EXISTS document_conflicts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                pending_doc_id TEXT NOT NULL,
                matched_doc_id TEXT NOT NULL,
                centroid_sim REAL NOT NULL,
                exact INTEGER NOT NULL,
                near INTEGER NOT NULL,
                novel INTEGER NOT NULL,
                title_sim REAL,
                status TEXT NOT NULL DEFAULT 'open',
                created_at TEXT NOT NULL
            )
        """)
        yield db


def _row(r: sqlite3.Row) -> Conflict:
    return Conflict(
        id=r["id"],
        pending_doc_id=r["pending_doc_id"],
        matched_doc_id=r["matched_doc_id"],
        centroid_sim=r["centroid_sim"],
        exact=r["exact"],
        near=r["near"],
        novel=r["novel"],
        title_sim=r["title_sim"],
        status=r["status"],
        created_at=r["created_at"],
    )


def record(
    pending_doc_id: str,
    cand: ConflictCandidate,
    title_sim: float | None,
    *,
    db_path: Path = APP_DB_PATH,
) -> int:
    with _connect(db_path) as db:
        cur = db.execute(
            "INSERT INTO document_conflicts (pending_doc_id, matched_doc_id, "
            "centroid_sim, exact, near, novel, title_sim, status, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, 'open', ?)",
            (
                pending_doc_id,
                cand.matched_doc_id,
                cand.centroid_sim,
                cand.exact,
                cand.near,
                cand.novel,
                title_sim,
                datetime.now(UTC).isoformat(),
            ),
        )
        return int(cur.lastrowid)


def list_open(*, db_path: Path = APP_DB_PATH) -> list[Conflict]:
    with _connect(db_path) as db:
        rows = db.execute(
            "SELECT * FROM document_conflicts WHERE status='open' ORDER BY id"
        ).fetchall()
        return [_row(r) for r in rows]


def get(conflict_id: int, *, db_path: Path = APP_DB_PATH) -> Conflict | None:
    with _connect(db_path) as db:
        r = db.execute(
            "SELECT * FROM document_conflicts WHERE id=?", (conflict_id,)
        ).fetchone()
        return _row(r) if r else None


def open_pending_ids(*, db_path: Path = APP_DB_PATH) -> list[str]:
    """The held documents that still have an open conflict — one entry per pending doc,
    most recent first — so the Review panel groups a doc's matches under one choice."""
    with _connect(db_path) as db:
        rows = db.execute(
            "SELECT pending_doc_id FROM document_conflicts WHERE status='open' "
            "GROUP BY pending_doc_id ORDER BY MAX(id) DESC"
        ).fetchall()
        return [r[0] for r in rows]


def open_for_pending(
    pending_doc_id: str, *, db_path: Path = APP_DB_PATH
) -> list[Conflict]:
    """Every existing doc a held upload resembles, strongest overlap first. A near-dup
    can trip against several docs (prior versions / shared template); resolution acts on
    the whole group so no stale copy is left live."""
    with _connect(db_path) as db:
        rows = db.execute(
            "SELECT * FROM document_conflicts WHERE pending_doc_id=? AND status='open' "
            "ORDER BY (exact + near) DESC, centroid_sim DESC",
            (pending_doc_id,),
        ).fetchall()
        return [_row(r) for r in rows]


def resolve_pending(pending_doc_id: str, *, db_path: Path = APP_DB_PATH) -> int:
    """Close all of a held doc's open conflicts at once; returns how many were closed."""
    with _connect(db_path) as db:
        cur = db.execute(
            "UPDATE document_conflicts SET status='resolved' "
            "WHERE pending_doc_id=? AND status='open'",
            (pending_doc_id,),
        )
        return cur.rowcount


def resolve(conflict_id: int, *, db_path: Path = APP_DB_PATH) -> bool:
    """Mark a conflict resolved (only a still-open one, so a double-click is a no-op)."""
    with _connect(db_path) as db:
        cur = db.execute(
            "UPDATE document_conflicts SET status='resolved' WHERE id=? AND status='open'",
            (conflict_id,),
        )
        return cur.rowcount > 0
