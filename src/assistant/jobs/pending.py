"""The approval queue: writes a headless job proposed but could not run.

A background job runs with nobody to approve, so when its agent proposes a write
the loop stops and hands back the pending action plus the saved message `state`.
We persist that here as a row; the GUI Inbox lists these rows and, on approval,
feeds `state`/`name`/`args` back into `resume_agent` to finish the run.

Glue (tutor-written), mirroring the memory store's SQLite pattern. The one row
that matters conceptually is `state`: it is the whole resumable run, not a summary.
"""

import json
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from ..storage import APP_DB_PATH

# A write that has been 'executing' longer than this is almost certainly orphaned by a
# crash: our writes resolve in seconds and the resumed loop is wall-clock capped at ~2
# min, so a generous lease never falsely flags an in-flight write. (The sibling summary/
# harvest sweeps reset on EVERY pass because retrying them is safe; an approval-write is
# NOT safe to retry — see recover_pending_actions — so it needs a lease.)
PENDING_LEASE_SECONDS = 600


@dataclass
class PendingAction:
    id: int
    job_id: str
    title: str  # one-line label for the Inbox list ("Morning brief")
    prompt: str  # the full task we gave the job (detail / expand)
    name: str  # the write tool that is waiting
    args: dict  # its arguments (what will actually run on approval)
    state: list[dict]  # saved messages -> resume_agent continues from here
    tainted: bool  # did the run read untrusted content before pausing?
    trace_id: str  # the job run's trace, so the Inbox can link to it
    status: str  # pending | approved | denied
    created_at: str


@contextmanager
def _connect(path: Path) -> Iterator[sqlite3.Connection]:
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("""
            CREATE TABLE IF NOT EXISTS pending_actions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                job_id TEXT NOT NULL,
                title TEXT NOT NULL,
                prompt TEXT NOT NULL,
                name TEXT NOT NULL,
                args TEXT NOT NULL,
                state TEXT NOT NULL,
                tainted INTEGER NOT NULL,
                trace_id TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                created_at TEXT NOT NULL,
                resolved_at TEXT
            )
        """)
        # `claimed_at` marks when a row flipped to 'executing', so the recovery sweep can
        # tell a crash-orphaned row from one legitimately mid-write. Additive migration.
        cols = {r["name"] for r in db.execute("PRAGMA table_info(pending_actions)")}
        if "claimed_at" not in cols:
            db.execute("ALTER TABLE pending_actions ADD COLUMN claimed_at TEXT")
        yield db


def _row_to_action(row: sqlite3.Row) -> PendingAction:
    return PendingAction(
        id=row["id"],
        job_id=row["job_id"],
        title=row["title"],
        prompt=row["prompt"],
        name=row["name"],
        args=json.loads(row["args"]),
        state=json.loads(row["state"]),
        tainted=bool(row["tainted"]),
        trace_id=row["trace_id"],
        status=row["status"],
        created_at=row["created_at"],
    )


def queue_pending(
    job_id: str,
    title: str,
    prompt: str,
    name: str,
    args: dict,
    state: list[dict],
    tainted: bool,
    trace_id: str,
    *,
    path: Path = APP_DB_PATH,
) -> int:
    """Persist one proposed write as a pending item. Returns its row id.

    `title`/`prompt` describe the job that proposed the write, so the Inbox can
    show WHAT it was trying to do, not just the bare tool call."""
    with _connect(path) as db:
        cur = db.execute(
            """
            INSERT INTO pending_actions
                (job_id, title, prompt, name, args, state, tainted, trace_id,
                 status, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)
            """,
            (
                job_id,
                title,
                prompt,
                name,
                json.dumps(args),
                json.dumps(state),
                int(tainted),
                trace_id,
                datetime.now(UTC).isoformat(),
            ),
        )
        return int(cur.lastrowid)


def list_pending(*, path: Path = APP_DB_PATH) -> list[PendingAction]:
    """Every item still waiting for a decision, oldest first."""
    with _connect(path) as db:
        rows = db.execute(
            "SELECT * FROM pending_actions WHERE status = 'pending' ORDER BY id"
        )
        return [_row_to_action(r) for r in rows]


def get_pending(pending_id: int, *, path: Path = APP_DB_PATH) -> PendingAction | None:
    with _connect(path) as db:
        row = db.execute(
            "SELECT * FROM pending_actions WHERE id = ?", (pending_id,)
        ).fetchone()
        return _row_to_action(row) if row else None


def claim_pending(pending_id: int, *, path: Path = APP_DB_PATH) -> bool:
    """Atomically claim a pending item for execution: 'pending' -> 'executing'.

    Returns True only if THIS call won the claim (the row was still 'pending').
    This closes the execute-before-resolve double-write window: the caller runs the
    write ONLY after a won claim, so a crash between the write and the final
    'approved' leaves the row 'executing' (never 'pending'). An 'executing' row is
    not re-offered for approval, so the un-undoable write is never silently re-run
    on restart. Clearing an orphaned 'executing' row is a recovery concern (deny
    drops it), deliberately kept out of the normal approve path."""
    with _connect(path) as db:
        cur = db.execute(
            """
            UPDATE pending_actions
               SET status = 'executing', claimed_at = ?
             WHERE id = ? AND status = 'pending'
            """,
            (datetime.now(UTC).isoformat(), pending_id),
        )
        return cur.rowcount > 0


def resolve_pending(
    pending_id: int, approved: bool, *, path: Path = APP_DB_PATH
) -> bool:
    """Finalize an in-flight item as approved/denied. Acts on a row that is still
    'pending' (deny drops it without running) or 'executing' (approve finalizes it
    after the write ran), never one already resolved — so a double click can't
    resolve twice. Returns True if this call changed it. Executing the approved
    write itself is the Inbox's job via resume_agent, not this function."""
    with _connect(path) as db:
        cur = db.execute(
            """
            UPDATE pending_actions
               SET status = ?, resolved_at = ?
             WHERE id = ? AND status IN ('pending', 'executing')
            """,
            (
                "approved" if approved else "denied",
                datetime.now(UTC).isoformat(),
                pending_id,
            ),
        )
        return cur.rowcount > 0


def recover_pending_actions(
    *,
    lease_seconds: int = PENDING_LEASE_SECONDS,
    now: datetime | None = None,
    path: Path = APP_DB_PATH,
) -> list[int]:
    """Surface approval-writes orphaned by a crash. `claim_pending` flips a row to
    'executing' BEFORE its un-undoable write runs, so a crash in that window leaves it
    stuck 'executing' forever — invisible to the Inbox (which lists only 'pending') and
    never retried. Unlike the summary/harvest sweeps we must NOT reset it for retry: the
    write may already have completed, and re-running it would double-write. So a row
    'executing' past its lease is marked terminal 'orphaned' (never back to 'pending')
    for human review. Returns the ids moved. Idempotent; safe to run on a schedule."""
    cutoff = ((now or datetime.now(UTC)) - timedelta(seconds=lease_seconds)).isoformat()
    with _connect(path) as db:
        # claimed_at IS NULL => executing across the migration/an old build; treat as
        # stale (it has outlived at least one restart) rather than leaving it stuck.
        rows = db.execute(
            "SELECT id FROM pending_actions "
            "WHERE status = 'executing' AND (claimed_at IS NULL OR claimed_at < ?)",
            (cutoff,),
        ).fetchall()
        ids = [r["id"] for r in rows]
        if ids:
            placeholders = ",".join("?" * len(ids))
            db.execute(
                f"UPDATE pending_actions SET status = 'orphaned', resolved_at = ? "
                f"WHERE id IN ({placeholders})",
                (datetime.now(UTC).isoformat(), *ids),
            )
        return ids


def list_orphaned(*, path: Path = APP_DB_PATH) -> list[PendingAction]:
    """Approval-writes the recovery sweep flagged as interrupted mid-write — they may or
    may not have completed, so they are held for human review, never silently re-run and
    never re-offered for approval. (Rendering these in the Inbox is part of the Unit 10
    GUI rebuild; for now they are logged by the sweep and retrievable here.)"""
    with _connect(path) as db:
        rows = db.execute(
            "SELECT * FROM pending_actions WHERE status = 'orphaned' ORDER BY id"
        )
        return [_row_to_action(r) for r in rows]
