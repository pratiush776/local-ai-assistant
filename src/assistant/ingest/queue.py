"""The durable ingestion queue (K0.1).

A purpose-built work queue for background ingestion — NOT the C8 agent-job spine
(that is prompt -> agent-loop -> approval, the wrong shape for a deterministic
function). The one pattern carried over from C8 is **claim/lease**: a worker flips a
row to 'processing' before touching it, guarded by `WHERE status='queued'`, so two
workers can never grab the same task and a crash mid-ingest leaves the row
'processing' (not silently re-run, not lost).

The schema is shaped for the *final* UI (lifecycle stage, progress, surfaced errors +
retry, dedup), even though today's prototype GUI shows only a sliver.

Lifecycle:  queued -> processing -> done
            processing -> failed  (retry resets it to queued)
"""

import hashlib
import json
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from ..storage import APP_DB_PATH

# the live statuses a dedup check must not collide with (a failed task may be retried
# by re-uploading, so it does NOT block a fresh enqueue of the same content)
_ACTIVE = ("queued", "processing", "done")


@dataclass
class IngestionTask:
    id: int
    source_kind: str  # 'file' (K0.1) | 'text' (later)
    source_ref: (
        str  # the file path the worker reads (blob seam formalises this in K0.2)
    )
    display_name: str  # for the UI list ('insurance.pdf')
    dedup_key: str  # content hash: re-uploading identical bytes reuses the task
    status: str  # queued | processing | done | failed
    stage: str | None  # parsing | embedding | storing | ... (progress detail)
    progress_done: int
    progress_total: int
    attempts: int
    error: str | None
    result: dict | None  # {inserted, deleted, total} on done
    created_at: str
    started_at: str | None
    finished_at: str | None


@contextmanager
def _connect(path: Path) -> Iterator[sqlite3.Connection]:
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("""
            CREATE TABLE IF NOT EXISTS ingestion_tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                source_kind TEXT NOT NULL,
                source_ref TEXT NOT NULL,
                display_name TEXT NOT NULL,
                dedup_key TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'queued',
                stage TEXT,
                progress_done INTEGER NOT NULL DEFAULT 0,
                progress_total INTEGER NOT NULL DEFAULT 0,
                attempts INTEGER NOT NULL DEFAULT 0,
                error TEXT,
                result TEXT,
                created_at TEXT NOT NULL,
                started_at TEXT,
                finished_at TEXT
            )
        """)
        yield db


def _row(r: sqlite3.Row) -> IngestionTask:
    return IngestionTask(
        id=r["id"],
        source_kind=r["source_kind"],
        source_ref=r["source_ref"],
        display_name=r["display_name"],
        dedup_key=r["dedup_key"],
        status=r["status"],
        stage=r["stage"],
        progress_done=r["progress_done"],
        progress_total=r["progress_total"],
        attempts=r["attempts"],
        error=r["error"],
        result=json.loads(r["result"]) if r["result"] else None,
        created_at=r["created_at"],
        started_at=r["started_at"],
        finished_at=r["finished_at"],
    )


def _now() -> str:
    return datetime.now(UTC).isoformat()


def file_dedup_key(path: str | Path) -> str:
    """Content hash of a file's bytes: identical content -> same key -> one task."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def enqueue_file(path: str | Path, *, db_path: Path = APP_DB_PATH) -> int:
    """Queue one file for background ingestion; return its task id.

    Dedup: if an active (queued/processing/done) task already exists for identical
    content, its id is returned instead of inserting a duplicate — re-dropping the
    same file is a no-op, not a second ingest."""
    p = Path(path)
    key = file_dedup_key(p)
    with _connect(db_path) as db:
        existing = db.execute(
            f"SELECT * FROM ingestion_tasks WHERE dedup_key = ? "
            f"AND status IN ({','.join('?' * len(_ACTIVE))}) ORDER BY id LIMIT 1",
            (key, *_ACTIVE),
        ).fetchone()
        if existing is not None:
            return int(existing["id"])
        cur = db.execute(
            """
            INSERT INTO ingestion_tasks
                (source_kind, source_ref, display_name, dedup_key, status, created_at)
            VALUES ('file', ?, ?, ?, 'queued', ?)
            """,
            (str(p), p.name, key, _now()),
        )
        return int(cur.lastrowid)


def claim_next(*, db_path: Path = APP_DB_PATH) -> IngestionTask | None:
    """Claim the oldest queued task for this worker: queued -> processing, guarded.

    Returns the claimed task, or None if the queue is empty. The guard means a second
    worker (or a re-entrant call) never claims the same row."""
    with _connect(db_path) as db:
        row = db.execute(
            "SELECT id FROM ingestion_tasks WHERE status='queued' ORDER BY id LIMIT 1"
        ).fetchone()
        if row is None:
            return None
        tid = int(row["id"])
        cur = db.execute(
            """
            UPDATE ingestion_tasks
               SET status='processing', started_at=?, attempts=attempts+1, error=NULL
             WHERE id=? AND status='queued'
            """,
            (_now(), tid),
        )
        if cur.rowcount == 0:  # lost the race to another claimer
            return None
        return _row(
            db.execute("SELECT * FROM ingestion_tasks WHERE id=?", (tid,)).fetchone()
        )


def update_progress(
    task_id: int, stage: str, done: int, total: int, *, db_path: Path = APP_DB_PATH
) -> None:
    with _connect(db_path) as db:
        db.execute(
            "UPDATE ingestion_tasks SET stage=?, progress_done=?, progress_total=? "
            "WHERE id=? AND status='processing'",
            (stage, done, total, task_id),
        )


def mark_done(task_id: int, result: dict, *, db_path: Path = APP_DB_PATH) -> None:
    with _connect(db_path) as db:
        db.execute(
            "UPDATE ingestion_tasks SET status='done', stage='done', result=?, "
            "progress_done=progress_total, finished_at=? WHERE id=?",
            (json.dumps(result), _now(), task_id),
        )


def mark_failed(task_id: int, error: str, *, db_path: Path = APP_DB_PATH) -> None:
    with _connect(db_path) as db:
        db.execute(
            "UPDATE ingestion_tasks SET status='failed', error=?, finished_at=? WHERE id=?",
            (error[:2000], _now(), task_id),
        )


def retry(task_id: int, *, db_path: Path = APP_DB_PATH) -> bool:
    """Requeue a failed task: failed -> queued. Returns True if it changed one."""
    with _connect(db_path) as db:
        cur = db.execute(
            "UPDATE ingestion_tasks SET status='queued', error=NULL, stage=NULL, "
            "started_at=NULL, finished_at=NULL WHERE id=? AND status='failed'",
            (task_id,),
        )
        return cur.rowcount > 0


def get_task(task_id: int, *, db_path: Path = APP_DB_PATH) -> IngestionTask | None:
    with _connect(db_path) as db:
        r = db.execute(
            "SELECT * FROM ingestion_tasks WHERE id=?", (task_id,)
        ).fetchone()
        return _row(r) if r else None


def list_tasks(
    *, statuses: tuple[str, ...] | None = None, db_path: Path = APP_DB_PATH
) -> list[IngestionTask]:
    """Tasks newest-first, optionally filtered to given statuses (for the UI list)."""
    with _connect(db_path) as db:
        if statuses:
            q = (
                f"SELECT * FROM ingestion_tasks WHERE status IN "
                f"({','.join('?' * len(statuses))}) ORDER BY id DESC"
            )
            rows = db.execute(q, statuses).fetchall()
        else:
            rows = db.execute(
                "SELECT * FROM ingestion_tasks ORDER BY id DESC"
            ).fetchall()
        return [_row(r) for r in rows]
