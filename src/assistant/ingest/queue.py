"""The durable ingestion work queue (K0.1, re-homed for K0.2).

A purpose-built work queue for background ingestion — NOT the C8 agent-job spine
(that is prompt -> agent-loop -> approval, the wrong shape for a deterministic
function). The one pattern carried over from C8 is **claim/lease**: a worker flips a
row to 'processing' before touching it, guarded by `WHERE status='queued'`, so two
workers can never grab the same task and a crash mid-ingest leaves the row
'processing' (not silently re-run, not lost).

A task is a unit of WORK ("ingest the bytes at `blob_path` under `doc_id`"). Document
IDENTITY + whole-file dedup live one layer up (documents.py); the queue just carries
the doc_id the work is for.

Lifecycle:  queued -> processing -> done
            processing -> failed  (retry resets it to queued)
            processing -> queued  (`release`: the model went to a person's call)
            any -> erasing -> removed  (keep version paths until unlink succeeds)
"""

import json
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from ..storage import APP_DB_PATH


@dataclass
class IngestionTask:
    id: int
    doc_id: str  # the document this task ingests (identity lives in documents.py)
    blob_path: str  # where the worker reads the bytes (the content-addressed blob)
    display_name: str  # for the UI list ('insurance.pdf')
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
    detect: bool = True  # run conflict detection? (False for a human-resolved commit)


@contextmanager
def _connect(path: Path) -> Iterator[sqlite3.Connection]:
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA secure_delete = ON")  # a task deleted is overwritten
        db.execute("""
            CREATE TABLE IF NOT EXISTS ingestion_tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                doc_id TEXT NOT NULL,
                blob_path TEXT NOT NULL,
                display_name TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'queued',
                stage TEXT,
                progress_done INTEGER NOT NULL DEFAULT 0,
                progress_total INTEGER NOT NULL DEFAULT 0,
                attempts INTEGER NOT NULL DEFAULT 0,
                error TEXT,
                result TEXT,
                detect INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                started_at TEXT,
                finished_at TEXT
            )
        """)
        cols = {r[1] for r in db.execute("PRAGMA table_info(ingestion_tasks)")}
        if "detect" not in cols:  # additive migration (no backcompat, just no crash)
            db.execute(
                "ALTER TABLE ingestion_tasks ADD COLUMN detect INTEGER NOT NULL DEFAULT 1"
            )
        yield db


def _row(r: sqlite3.Row) -> IngestionTask:
    return IngestionTask(
        id=r["id"],
        doc_id=r["doc_id"],
        blob_path=r["blob_path"],
        display_name=r["display_name"],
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
        detect=bool(r["detect"]),
    )


def _now() -> str:
    return datetime.now(UTC).isoformat()


def enqueue(
    doc_id: str,
    blob_path: str,
    display_name: str,
    *,
    detect: bool = True,
    db_path: Path = APP_DB_PATH,
) -> int:
    """Queue one ingestion job; return its task id. Dedup is the caller's job
    (documents.get_or_create). `detect=False` commits without conflict detection —
    used when a human has already resolved a conflict (Replace / Keep both)."""
    with _connect(db_path) as db:
        cur = db.execute(
            "INSERT INTO ingestion_tasks (doc_id, blob_path, display_name, status, "
            "detect, created_at) VALUES (?, ?, ?, 'queued', ?, ?)",
            (doc_id, blob_path, display_name, int(detect), _now()),
        )
        return int(cur.lastrowid)


def task_for_doc(
    doc_id: str,
    *,
    statuses: tuple[str, ...] = ("queued", "processing"),
    db_path: Path = APP_DB_PATH,
) -> IngestionTask | None:
    """The latest task for this doc in any of `statuses`. Used for dedup: an in-flight
    (queued/processing) or already-`done` task means no new work; a prior `failed`
    attempt is NOT a match, so re-dropping the file retries it."""
    with _connect(db_path) as db:
        placeholders = ",".join("?" * len(statuses))
        r = db.execute(
            f"SELECT * FROM ingestion_tasks WHERE doc_id = ? AND status IN "
            f"({placeholders}) ORDER BY id DESC LIMIT 1",
            (doc_id, *statuses),
        ).fetchone()
        return _row(r) if r else None


def claim_next(*, db_path: Path = APP_DB_PATH) -> IngestionTask | None:
    """Claim the oldest queued task: queued -> processing, guarded, so a second worker
    (or a re-entrant call) never claims the same row."""
    with _connect(db_path) as db:
        row = db.execute(
            "SELECT id FROM ingestion_tasks WHERE status='queued' ORDER BY id LIMIT 1"
        ).fetchone()
        if row is None:
            return None
        tid = int(row["id"])
        cur = db.execute(
            "UPDATE ingestion_tasks SET status='processing', started_at=?, "
            "attempts=attempts+1, error=NULL WHERE id=? AND status='queued'",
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
            "progress_done=progress_total, finished_at=? WHERE id=? AND status!='erasing'",
            (json.dumps(result), _now(), task_id),
        )


def mark_failed(task_id: int, error: str, *, db_path: Path = APP_DB_PATH) -> None:
    with _connect(db_path) as db:
        db.execute(
            "UPDATE ingestion_tasks SET status='failed', error=?, finished_at=? "
            "WHERE id=? AND status!='erasing'",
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


def release(task_id: int, *, db_path: Path = APP_DB_PATH) -> bool:
    """Give back a claimed task as if it had not been claimed: processing -> queued,
    its claim not counted among its attempts, its progress cleared. For a task whose
    model call gave the model to a person's call: it is not a failure, and a later claim
    does it whole. Returns True if it changed one."""
    with _connect(db_path) as db:
        cur = db.execute(
            "UPDATE ingestion_tasks SET status='queued', attempts=MAX(attempts-1, 0), "
            "stage=NULL, progress_done=0, progress_total=0, started_at=NULL "
            "WHERE id=? AND status='processing'",
            (task_id,),
        )
        return cur.rowcount > 0


MAX_ATTEMPTS = (
    3  # a task whose worker crashed this many times is abandoned, not re-queued
)


def reclaim_orphaned(
    *, max_attempts: int = MAX_ATTEMPTS, db_path: Path = APP_DB_PATH
) -> int:
    """Recover tasks a crash stranded in 'processing'. The worker flips a row to 'processing'
    before touching it, and a CAUGHT error marks it 'failed' — so a row only stays 'processing'
    when the process itself died (OOM/kill) mid-ingest. Such a row is otherwise stuck forever:
    dedup keeps returning it and `retry` refuses it (it only acts on 'failed'). Requeue each
    for another attempt, or abandon it as 'failed' once it has burned `max_attempts` claims
    (so a file that reliably crashes the worker can't loop). Call at worker start — a fresh
    process has no live 'processing' work, so every such row is an orphan. Returns the count."""
    with _connect(db_path) as db:
        cur = db.execute(
            "UPDATE ingestion_tasks SET "
            "status = CASE WHEN attempts >= ? THEN 'failed' ELSE 'queued' END, "
            "error = CASE WHEN attempts >= ? THEN 'abandoned: worker crashed repeatedly' "
            "ELSE NULL END, "
            "stage = NULL, started_at = NULL "
            "WHERE status = 'processing'",
            (max_attempts, max_attempts),
        )
        return cur.rowcount


def forget_doc(doc_id: str, *, db_path: Path = APP_DB_PATH) -> list[str]:
    """Delete every task of the document `doc_id` (a document erased whole), whatever
    its status, so a queued one is never claimed. Returns the blob paths they named,
    one per version of the document that was queued."""
    with _connect(db_path) as db:
        rows = db.execute(
            "DELETE FROM ingestion_tasks WHERE doc_id = ? RETURNING blob_path",
            (doc_id,),
        ).fetchall()
        return [row["blob_path"] for row in rows]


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
            placeholders = ",".join("?" * len(statuses))
            rows = db.execute(
                f"SELECT * FROM ingestion_tasks WHERE status IN ({placeholders}) "
                "ORDER BY id DESC",
                statuses,
            ).fetchall()
        else:
            rows = db.execute(
                "SELECT * FROM ingestion_tasks ORDER BY id DESC"
            ).fetchall()
        return [_row(r) for r in rows]
