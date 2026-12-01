"""The index of threads and their lifecycle.

Lives in the application DB beside the other operational registries (memory, the
ingestion queue, the documents registry). No embeddings here — a conversation is
plain text keyed by a stable `thread_id`; meaning is derived later, by the distiller.

What was said is stored in one place only, the thread record (`record.py`). This module
keeps the row per thread (title, status, pin, the retirement recap, times) and the
live-chat cursor. The record keeps the row current as it is written
(`message_added`), and `connect` makes both modules' tables together.

Two kinds of thread share the index: a chat the user started (`job_id` NULL), and a
thread a background job started (`job_id` names the job). The chat lifecycle below
(retirement, harvest into memory, the long-TTL delete) is for chats only; a job thread
is listed apart (`list_threads(jobs=True)`) and deleted outright once it has been idle
for its own TTL (`expired_job_thread_ids`, `delete_job_thread`), also after the user
has replied in it.

Lifecycle status:  active -> compacting -> compacted  (-> deleted, in Step 3)
`compacting` is the claim/lease state: the retirement sweep flips active->compacting
before it summarises, so a crash mid-summary leaves a recoverable row (never a
half-written one, never double-summarised).
"""

import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from ..storage import APP_DB_PATH

# A short display title is derived from the thread's first user message.
_TITLE_CHARS = 60


@dataclass
class Thread:
    thread_id: str
    title: str
    status: str  # active | compacting | compacted | deleted
    pinned: bool
    resume_summary: str | None  # the whole-thread recap, written at retirement
    extracted_at: (
        str | None
    )  # set by Step 3 when its meaning is harvested (gates delete)
    created_at: str
    last_message_at: str
    compacted_at: str | None
    job_id: str | None = None  # the background job that started it; None for a chat


@dataclass
class Message:
    """One user message or reply text of a thread, as `record.messages` reads it."""

    id: int  # the record entry's id
    thread_id: str
    role: str  # user | assistant
    content: str
    created_at: str


@contextmanager
def connect(path: Path) -> Iterator[sqlite3.Connection]:
    """Open the conversations data, creating every table of it that is missing: the
    thread index (`conversations`), the live-chat cursor, and the thread record
    (`thread_entries`, whose rules live in `record.py`). One schema, made in one place,
    so a database opened through either module has all of it. The connection commits
    when the block ends and rolls back if it raises."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("""
            CREATE TABLE IF NOT EXISTS conversations (
                thread_id       TEXT PRIMARY KEY,
                title           TEXT NOT NULL DEFAULT '',
                status          TEXT NOT NULL DEFAULT 'active',
                pinned          INTEGER NOT NULL DEFAULT 0,
                resume_summary  TEXT,
                extracted_at    TEXT,
                created_at      TEXT NOT NULL,
                last_message_at TEXT NOT NULL,
                compacted_at    TEXT,
                job_id          TEXT
            )
        """)
        # A single-row cursor naming the 'current' thread the live chat appends to.
        # Server-side so the chat surface needn't thread a session id through its
        # streaming UI — this is a single-user local app (Unit 10 revisits for multi).
        db.execute("""
            CREATE TABLE IF NOT EXISTS conversation_cursor (
                id        INTEGER PRIMARY KEY CHECK (id = 1),
                thread_id TEXT
            )
        """)
        # The thread record: everything a turn did, in order (see record.py).
        db.execute("""
            CREATE TABLE IF NOT EXISTS thread_entries (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                thread_id  TEXT NOT NULL,
                turn_id    TEXT,
                kind       TEXT NOT NULL
                           CHECK (kind IN ('user', 'assistant', 'tool', 'note')),
                payload    TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
        """)
        db.execute(
            "CREATE INDEX IF NOT EXISTS idx_thread_entries_thread "
            "ON thread_entries(thread_id, id)"
        )
        # Append-only is enforced where the data lives, not only by record.py having
        # no update function: any UPDATE of this table fails, whoever sends it.
        db.execute("""
            CREATE TRIGGER IF NOT EXISTS thread_entries_append_only
            BEFORE UPDATE ON thread_entries
            BEGIN
                SELECT RAISE(ABORT, 'thread_entries is append-only');
            END
        """)
        yield db


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _thread(r: sqlite3.Row) -> Thread:
    return Thread(
        thread_id=r["thread_id"],
        title=r["title"],
        status=r["status"],
        pinned=bool(r["pinned"]),
        resume_summary=r["resume_summary"],
        extracted_at=r["extracted_at"],
        created_at=r["created_at"],
        last_message_at=r["last_message_at"],
        compacted_at=r["compacted_at"],
        job_id=r["job_id"],
    )


# ---------- threads ----------


def create_thread(
    *,
    title: str = "",
    job_id: str | None = None,
    now: str | None = None,
    db_path: Path = APP_DB_PATH,
) -> str:
    """Open a new thread and return its stable id. `job_id` names the background job
    that starts it; None for a chat."""
    thread_id = uuid.uuid4().hex[:12]
    stamp = now or _now()
    with connect(db_path) as db:
        db.execute(
            "INSERT INTO conversations "
            "(thread_id, title, job_id, created_at, last_message_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (thread_id, title, job_id, stamp, stamp),
        )
    return thread_id


def get_thread(thread_id: str, *, db_path: Path = APP_DB_PATH) -> Thread | None:
    with connect(db_path) as db:
        r = db.execute(
            "SELECT * FROM conversations WHERE thread_id = ?", (thread_id,)
        ).fetchone()
        return _thread(r) if r else None


def list_threads(
    *,
    statuses: tuple[str, ...] = ("active", "compacting", "compacted"),
    jobs: bool = False,
    limit: int = 100,
    db_path: Path = APP_DB_PATH,
) -> list[Thread]:
    """Chats for the history rail, most-recently-active first. Pinned threads float
    to the top so they're easy to find (they're also the ones Step 3 won't delete).
    With `jobs`, the threads background jobs started instead, newest first by their
    last activity."""
    placeholders = ",".join("?" * len(statuses))
    which, order = (
        ("job_id IS NOT NULL", "last_message_at DESC")
        if jobs
        else ("job_id IS NULL", "pinned DESC, last_message_at DESC")
    )
    with connect(db_path) as db:
        rows = db.execute(
            f"SELECT * FROM conversations WHERE status IN ({placeholders}) "
            f"AND {which} ORDER BY {order} LIMIT ?",
            (*statuses, limit),
        ).fetchall()
        return [_thread(r) for r in rows]


def set_pinned(thread_id: str, pinned: bool, *, db_path: Path = APP_DB_PATH) -> bool:
    with connect(db_path) as db:
        cur = db.execute(
            "UPDATE conversations SET pinned = ? WHERE thread_id = ?",
            (int(pinned), thread_id),
        )
        return cur.rowcount > 0


# ---------- the index follows the record ----------


def message_added(
    db: sqlite3.Connection, thread_id: str, role: str, text: str, stamp: str
) -> None:
    """Bring a thread's row up to date for a user message or a reply just added to the
    record, on the record's open connection, so the entry and this update are one
    transaction (`record.append_user`, `record.append_assistant`).

    The row is created if the thread has none (a turn saved to a thread deleted, or
    never created, since the turn started is kept under the same id). The thread's
    clock moves to `stamp`. A *compacted* thread is reactivated (the user returned) and
    its extraction mark cleared, so the now-longer thread is re-harvested after it next
    retires; its stored resume summary stays as the seed. So is a *deleted* one: its
    old text is gone for good, but what is said now is a live conversation again, and
    must be listed, retired, harvested and deleted in its turn (left as `deleted`, the
    new text would sit in the record unseen and never expire). A thread being compacted
    or harvested right now is left in that state. A blank title is set from a user
    message. Tool results and notes never come here."""
    db.execute(
        "INSERT INTO conversations (thread_id, title, created_at, last_message_at) "
        "VALUES (?, '', ?, ?) ON CONFLICT(thread_id) DO NOTHING",
        (thread_id, stamp, stamp),
    )
    # SQLite evaluates each SET against the row's prior values, so these CASEs all
    # read the pre-update status.
    db.execute(
        "UPDATE conversations SET last_message_at = ?, "
        "status = CASE WHEN status IN ('compacted', 'deleted') THEN 'active' "
        "ELSE status END, "
        "extracted_at = CASE WHEN status IN ('compacted', 'deleted') THEN NULL "
        "ELSE extracted_at END, "
        "title = CASE WHEN title = '' AND ? = 'user' THEN ? ELSE title END "
        "WHERE thread_id = ?",
        (stamp, role, text[:_TITLE_CHARS].strip(), thread_id),
    )


# ---------- the live-chat cursor (which thread new turns append to) ----------


def current_thread_id(*, db_path: Path = APP_DB_PATH) -> str | None:
    with connect(db_path) as db:
        r = db.execute(
            "SELECT thread_id FROM conversation_cursor WHERE id = 1"
        ).fetchone()
        return r["thread_id"] if r else None


def set_current(thread_id: str | None, *, db_path: Path = APP_DB_PATH) -> None:
    with connect(db_path) as db:
        db.execute(
            "INSERT INTO conversation_cursor (id, thread_id) VALUES (1, ?) "
            "ON CONFLICT(id) DO UPDATE SET thread_id = excluded.thread_id",
            (thread_id,),
        )


def start_new(*, db_path: Path = APP_DB_PATH) -> str:
    """Begin a fresh thread and make it current (the 'New chat' action)."""
    thread_id = create_thread(db_path=db_path)
    set_current(thread_id, db_path=db_path)
    return thread_id


def ensure_current_thread(*, db_path: Path = APP_DB_PATH) -> str:
    """The current live thread id, opening one if none is set or the current one is gone
    (missing, or deleted: its old text is gone, so it is not carried on).
    Call at turn START to capture the turn's ORIGINATING thread, and record the turn
    under that id, so a mid-turn thread switch can't misroute the result."""
    thread_id = current_thread_id(db_path=db_path)
    thread = None if thread_id is None else get_thread(thread_id, db_path=db_path)
    if thread is None or thread.status == "deleted":
        thread_id = start_new(db_path=db_path)
    return thread_id


# ---------- retirement lifecycle (driven by retirement.py) ----------


def idle_active_thread_ids(cutoff: str, *, db_path: Path = APP_DB_PATH) -> list[str]:
    """Active chats whose last message is older than `cutoff` and that actually have
    messages (a user message or a reply in the record) — the candidates the retirement
    sweep claims. A job thread is never one."""
    with connect(db_path) as db:
        rows = db.execute(
            "SELECT c.thread_id FROM conversations c "
            "WHERE c.status = 'active' AND c.job_id IS NULL "
            "AND c.last_message_at < ? "
            "AND EXISTS (SELECT 1 FROM thread_entries e "
            "            WHERE e.thread_id = c.thread_id "
            "            AND e.kind IN ('user', 'assistant')) "
            "ORDER BY c.last_message_at",
            (cutoff,),
        ).fetchall()
        return [r["thread_id"] for r in rows]


def claim_for_compaction(thread_id: str, *, db_path: Path = APP_DB_PATH) -> bool:
    """Flip active -> compacting, guarded, so a thread is summarised exactly once even
    if two sweeps overlap. Returns True if this caller won the claim."""
    with connect(db_path) as db:
        cur = db.execute(
            "UPDATE conversations SET status = 'compacting' "
            "WHERE thread_id = ? AND status = 'active'",
            (thread_id,),
        )
        return cur.rowcount > 0


def store_resume_summary(
    thread_id: str, summary: str, *, now: str | None = None, db_path: Path = APP_DB_PATH
) -> None:
    """Record the whole-thread recap and retire the thread (compacting -> compacted)."""
    stamp = now or _now()
    with connect(db_path) as db:
        db.execute(
            "UPDATE conversations SET resume_summary = ?, status = 'compacted', "
            "compacted_at = ? WHERE thread_id = ?",
            (summary, stamp, thread_id),
        )


def recover_compacting(*, db_path: Path = APP_DB_PATH) -> int:
    """Reset any thread stuck in 'compacting' (a crash mid-summary) back to 'active' so
    the next sweep retries it. Returns how many were recovered."""
    with connect(db_path) as db:
        cur = db.execute(
            "UPDATE conversations SET status = 'active' WHERE status = 'compacting'"
        )
        return cur.rowcount


# ---------- harvest lifecycle (driven by harvest.py — Step 3) ----------
# A retired thread that hasn't been harvested is `status='compacted'` with
# `extracted_at IS NULL`. That queryable state IS the harvest queue — no separate
# table. Claim/lease mirrors retirement: compacted -> extracting -> compacted (+ mark).


def harvestable_thread_ids(*, db_path: Path = APP_DB_PATH) -> list[str]:
    """Retired, not-yet-harvested chats (oldest first). A job thread is never one."""
    with connect(db_path) as db:
        rows = db.execute(
            "SELECT thread_id FROM conversations "
            "WHERE status = 'compacted' AND extracted_at IS NULL AND job_id IS NULL "
            "ORDER BY compacted_at, thread_id"
        ).fetchall()
        return [r["thread_id"] for r in rows]


def claim_for_extraction(thread_id: str, *, db_path: Path = APP_DB_PATH) -> bool:
    """Flip compacted -> extracting, guarded, so a thread is harvested exactly once."""
    with connect(db_path) as db:
        cur = db.execute(
            "UPDATE conversations SET status = 'extracting' "
            "WHERE thread_id = ? AND status = 'compacted' AND extracted_at IS NULL",
            (thread_id,),
        )
        return cur.rowcount > 0


def mark_extracted(
    thread_id: str, *, now: str | None = None, db_path: Path = APP_DB_PATH
) -> None:
    """Record that a thread's meaning has been harvested (extracting -> compacted,
    extracted_at set). Only now may the long-TTL delete ever touch its raw messages."""
    stamp = now or _now()
    with connect(db_path) as db:
        db.execute(
            "UPDATE conversations SET status = 'compacted', extracted_at = ? "
            "WHERE thread_id = ?",
            (stamp, thread_id),
        )


def recover_extracting(*, db_path: Path = APP_DB_PATH) -> int:
    """Reset any thread stuck in 'extracting' (a crash mid-harvest) back to 'compacted'
    so the next harvest sweep retries it. Returns how many were recovered."""
    with connect(db_path) as db:
        cur = db.execute(
            "UPDATE conversations SET status = 'compacted' WHERE status = 'extracting'"
        )
        return cur.rowcount


# ---------- the long-TTL delete (D4 — harvested threads only) ----------


def deletable_thread_ids(cutoff: str, *, db_path: Path = APP_DB_PATH) -> list[str]:
    """Chats whose raw content may be dropped: already harvested (extracted_at set),
    idle past the long TTL, and not pinned. A thread is NEVER deletable before its
    meaning is in memory — that is the D4 safety gate. A job thread is never one (see
    `expired_job_thread_ids`)."""
    with connect(db_path) as db:
        rows = db.execute(
            "SELECT thread_id FROM conversations "
            "WHERE extracted_at IS NOT NULL AND pinned = 0 AND status != 'deleted' "
            "AND job_id IS NULL AND last_message_at < ?",
            (cutoff,),
        ).fetchall()
        return [r["thread_id"] for r in rows]


def delete_thread_content(
    thread_id: str, *, cutoff: str, now: str | None = None, db_path: Path = APP_DB_PATH
) -> bool:
    """Drop a harvested thread's raw content and its resume summary, leaving a light
    tombstone (status='deleted', title + dates kept) so citations that reference it
    ('from your chat …') still resolve.

    The raw content is everything the thread record holds for it (messages, replies,
    tool results, notes): text the delete rule has expired must not survive anywhere.
    Row and record change in this one transaction.

    Eligibility is RE-CHECKED inside this transaction against `cutoff`, using the same D4
    predicate as `deletable_thread_ids`: a thread pinned, re-activated, given a new message,
    or already deleted since the sweep scanned it is left untouched. The guarded UPDATE is
    the gate — if it changes no row, nothing is deleted. Returns True iff it cleared the
    content."""
    stamp = now or _now()
    with connect(db_path) as db:
        gated = db.execute(
            "UPDATE conversations SET status = 'deleted', resume_summary = NULL, "
            "compacted_at = COALESCE(compacted_at, ?) "
            "WHERE thread_id = ? AND extracted_at IS NOT NULL AND pinned = 0 "
            "AND status != 'deleted' AND job_id IS NULL AND last_message_at < ?",
            (stamp, thread_id, cutoff),
        )
        if gated.rowcount == 0:
            return False  # no longer eligible — content left intact
        db.execute("DELETE FROM thread_entries WHERE thread_id = ?", (thread_id,))
        return True


# ---------- job threads: deleted outright once idle past their TTL ----------


def expired_job_thread_ids(cutoff: str, *, db_path: Path = APP_DB_PATH) -> list[str]:
    """Job threads whose last activity is older than `cutoff`, oldest first."""
    with connect(db_path) as db:
        rows = db.execute(
            "SELECT thread_id FROM conversations "
            "WHERE job_id IS NOT NULL AND last_message_at < ? "
            "ORDER BY last_message_at",
            (cutoff,),
        ).fetchall()
        return [r["thread_id"] for r in rows]


def delete_job_thread(
    thread_id: str, *, cutoff: str, db_path: Path = APP_DB_PATH
) -> bool:
    """Delete a job thread outright: its index row and every entry the record holds for
    it, in one transaction. No tombstone: nothing cites a job thread. Re-checked inside
    the transaction against `cutoff`, so a thread with new activity since the scan is
    left as it is. Returns True when it was deleted."""
    with connect(db_path) as db:
        gone = db.execute(
            "DELETE FROM conversations "
            "WHERE thread_id = ? AND job_id IS NOT NULL AND last_message_at < ?",
            (thread_id, cutoff),
        )
        if gone.rowcount == 0:
            return False
        db.execute("DELETE FROM thread_entries WHERE thread_id = ?", (thread_id,))
        return True
