"""Durable store for chat threads + their messages, and the thread lifecycle.

Lives in the application DB beside the other operational registries (memory, the
ingestion queue, the documents registry). No embeddings here — a conversation is
plain text keyed by a stable `thread_id`; meaning is derived later, by the distiller.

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


@dataclass
class Message:
    id: int
    thread_id: str
    role: str  # user | assistant
    content: str
    created_at: str


@contextmanager
def _connect(path: Path) -> Iterator[sqlite3.Connection]:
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
                compacted_at    TEXT
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS conversation_messages (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                thread_id  TEXT NOT NULL,
                role       TEXT NOT NULL,
                content    TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
        """)
        db.execute(
            "CREATE INDEX IF NOT EXISTS idx_conv_messages_thread "
            "ON conversation_messages(thread_id, id)"
        )
        # A single-row cursor naming the 'current' thread the live chat appends to.
        # Server-side so the chat surface needn't thread a session id through its
        # streaming UI — this is a single-user local app (Unit 10 revisits for multi).
        db.execute("""
            CREATE TABLE IF NOT EXISTS conversation_cursor (
                id        INTEGER PRIMARY KEY CHECK (id = 1),
                thread_id TEXT
            )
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
    )


def _message(r: sqlite3.Row) -> Message:
    return Message(
        id=r["id"],
        thread_id=r["thread_id"],
        role=r["role"],
        content=r["content"],
        created_at=r["created_at"],
    )


# ---------- threads ----------


def create_thread(
    *, title: str = "", now: str | None = None, db_path: Path = APP_DB_PATH
) -> str:
    """Open a new thread and return its stable id."""
    thread_id = uuid.uuid4().hex[:12]
    stamp = now or _now()
    with _connect(db_path) as db:
        db.execute(
            "INSERT INTO conversations (thread_id, title, created_at, last_message_at) "
            "VALUES (?, ?, ?, ?)",
            (thread_id, title, stamp, stamp),
        )
    return thread_id


def get_thread(thread_id: str, *, db_path: Path = APP_DB_PATH) -> Thread | None:
    with _connect(db_path) as db:
        r = db.execute(
            "SELECT * FROM conversations WHERE thread_id = ?", (thread_id,)
        ).fetchone()
        return _thread(r) if r else None


def list_threads(
    *,
    statuses: tuple[str, ...] = ("active", "compacting", "compacted"),
    limit: int = 100,
    db_path: Path = APP_DB_PATH,
) -> list[Thread]:
    """Threads for the history rail, most-recently-active first. Pinned threads float
    to the top so they're easy to find (they're also the ones Step 3 won't delete)."""
    placeholders = ",".join("?" * len(statuses))
    with _connect(db_path) as db:
        rows = db.execute(
            f"SELECT * FROM conversations WHERE status IN ({placeholders}) "
            "ORDER BY pinned DESC, last_message_at DESC LIMIT ?",
            (*statuses, limit),
        ).fetchall()
        return [_thread(r) for r in rows]


def set_pinned(thread_id: str, pinned: bool, *, db_path: Path = APP_DB_PATH) -> bool:
    with _connect(db_path) as db:
        cur = db.execute(
            "UPDATE conversations SET pinned = ? WHERE thread_id = ?",
            (int(pinned), thread_id),
        )
        return cur.rowcount > 0


# ---------- messages ----------


def append_message(
    thread_id: str,
    role: str,
    content: str,
    *,
    now: str | None = None,
    db_path: Path = APP_DB_PATH,
) -> int:
    """Append one message and bump the thread's clock. Appending to a *compacted*
    thread reactivates it (the user returned) — its stored resume summary stays as the
    seed, and a later retirement re-summarises the whole, now-longer thread."""
    stamp = now or _now()
    with _connect(db_path) as db:
        return _write_message(db, thread_id, role, content, stamp)


def _write_message(db, thread_id: str, role: str, content: str, stamp: str) -> int:
    """Insert one message + bump the thread clock, on an ALREADY-OPEN connection — so a caller
    can batch both halves of a turn into one transaction (see append_turn_to)."""
    cur = db.execute(
        "INSERT INTO conversation_messages (thread_id, role, content, created_at) "
        "VALUES (?, ?, ?, ?)",
        (thread_id, role, content, stamp),
    )
    # Reactivate on return, and clear the extraction mark so the now-longer thread
    # is re-harvested after it next retires. Set a title from the first user
    # message if still blank. (SQLite evaluates each SET against the row's prior
    # values, so these CASEs all read the pre-update status.)
    db.execute(
        "UPDATE conversations SET last_message_at = ?, "
        "status = CASE WHEN status = 'compacted' THEN 'active' ELSE status END, "
        "extracted_at = CASE WHEN status = 'compacted' THEN NULL ELSE extracted_at END, "
        "title = CASE WHEN title = '' AND ? = 'user' THEN ? ELSE title END "
        "WHERE thread_id = ?",
        (stamp, role, content[:_TITLE_CHARS].strip(), thread_id),
    )
    return int(cur.lastrowid)


def messages_for(thread_id: str, *, db_path: Path = APP_DB_PATH) -> list[Message]:
    with _connect(db_path) as db:
        rows = db.execute(
            "SELECT * FROM conversation_messages WHERE thread_id = ? ORDER BY id",
            (thread_id,),
        ).fetchall()
        return [_message(r) for r in rows]


# ---------- the live-chat cursor (which thread new turns append to) ----------


def current_thread_id(*, db_path: Path = APP_DB_PATH) -> str | None:
    with _connect(db_path) as db:
        r = db.execute(
            "SELECT thread_id FROM conversation_cursor WHERE id = 1"
        ).fetchone()
        return r["thread_id"] if r else None


def set_current(thread_id: str | None, *, db_path: Path = APP_DB_PATH) -> None:
    with _connect(db_path) as db:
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


def append_turn_to(
    thread_id: str,
    user_msg: str,
    assistant_msg: str,
    *,
    now: str | None = None,
    db_path: Path = APP_DB_PATH,
) -> str:
    """Persist one completed turn (user + assistant) to `thread_id` ATOMICALLY — both messages
    in a single transaction, so a crash between them can't leave a user message with no reply.

    Binds the turn to the thread the caller passes — the one it captured when the turn STARTED
    — not whatever thread is 'current' at save time. A surface that records the originating
    thread at turn start and saves through this cannot misroute a completed turn into a thread
    the user switched to mid-stream. Recreates the thread id if it's gone. Returns it."""
    stamp = now or _now()
    with _connect(db_path) as db:
        exists = db.execute(
            "SELECT 1 FROM conversations WHERE thread_id = ?", (thread_id,)
        ).fetchone()
        if (
            not exists
        ):  # deleted/never-created since turn start: reopen under the same id
            db.execute(
                "INSERT INTO conversations (thread_id, title, created_at, last_message_at) "
                "VALUES (?, '', ?, ?)",
                (thread_id, stamp, stamp),
            )
        _write_message(db, thread_id, "user", user_msg, stamp)
        _write_message(db, thread_id, "assistant", assistant_msg, stamp)
    return thread_id


def ensure_current_thread(*, db_path: Path = APP_DB_PATH) -> str:
    """The current live thread id, opening one if none is set or the current one is gone. Call
    at turn START to capture the turn's ORIGINATING thread, then save through append_turn_to so
    a mid-turn thread switch can't misroute the result."""
    thread_id = current_thread_id(db_path=db_path)
    if thread_id is None or get_thread(thread_id, db_path=db_path) is None:
        thread_id = start_new(db_path=db_path)
    return thread_id


def append_current_turn(
    user_msg: str, assistant_msg: str, *, db_path: Path = APP_DB_PATH
) -> str:
    """Persist one completed chat turn to the current thread, opening one if none is set.
    Returns the thread id the turn landed in. A surface that can switch threads mid-turn
    should capture the thread at turn start (ensure_current_thread) and save through
    append_turn_to instead — this resolves 'current' at save time, the misroute to avoid."""
    return append_turn_to(
        ensure_current_thread(db_path=db_path), user_msg, assistant_msg, db_path=db_path
    )


# ---------- retirement lifecycle (driven by retirement.py) ----------


def idle_active_thread_ids(cutoff: str, *, db_path: Path = APP_DB_PATH) -> list[str]:
    """Active threads whose last message is older than `cutoff` and that actually have
    messages — the candidates the retirement sweep claims."""
    with _connect(db_path) as db:
        rows = db.execute(
            "SELECT c.thread_id FROM conversations c "
            "WHERE c.status = 'active' AND c.last_message_at < ? "
            "AND EXISTS (SELECT 1 FROM conversation_messages m "
            "            WHERE m.thread_id = c.thread_id) "
            "ORDER BY c.last_message_at",
            (cutoff,),
        ).fetchall()
        return [r["thread_id"] for r in rows]


def claim_for_compaction(thread_id: str, *, db_path: Path = APP_DB_PATH) -> bool:
    """Flip active -> compacting, guarded, so a thread is summarised exactly once even
    if two sweeps overlap. Returns True if this caller won the claim."""
    with _connect(db_path) as db:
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
    with _connect(db_path) as db:
        db.execute(
            "UPDATE conversations SET resume_summary = ?, status = 'compacted', "
            "compacted_at = ? WHERE thread_id = ?",
            (summary, stamp, thread_id),
        )


def recover_compacting(*, db_path: Path = APP_DB_PATH) -> int:
    """Reset any thread stuck in 'compacting' (a crash mid-summary) back to 'active' so
    the next sweep retries it. Returns how many were recovered."""
    with _connect(db_path) as db:
        cur = db.execute(
            "UPDATE conversations SET status = 'active' WHERE status = 'compacting'"
        )
        return cur.rowcount


# ---------- harvest lifecycle (driven by harvest.py — Step 3) ----------
# A retired thread that hasn't been harvested is `status='compacted'` with
# `extracted_at IS NULL`. That queryable state IS the harvest queue — no separate
# table. Claim/lease mirrors retirement: compacted -> extracting -> compacted (+ mark).


def harvestable_thread_ids(*, db_path: Path = APP_DB_PATH) -> list[str]:
    """Retired, not-yet-harvested threads (oldest first)."""
    with _connect(db_path) as db:
        rows = db.execute(
            "SELECT thread_id FROM conversations "
            "WHERE status = 'compacted' AND extracted_at IS NULL "
            "ORDER BY compacted_at, thread_id"
        ).fetchall()
        return [r["thread_id"] for r in rows]


def claim_for_extraction(thread_id: str, *, db_path: Path = APP_DB_PATH) -> bool:
    """Flip compacted -> extracting, guarded, so a thread is harvested exactly once."""
    with _connect(db_path) as db:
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
    with _connect(db_path) as db:
        db.execute(
            "UPDATE conversations SET status = 'compacted', extracted_at = ? "
            "WHERE thread_id = ?",
            (stamp, thread_id),
        )


def recover_extracting(*, db_path: Path = APP_DB_PATH) -> int:
    """Reset any thread stuck in 'extracting' (a crash mid-harvest) back to 'compacted'
    so the next harvest sweep retries it. Returns how many were recovered."""
    with _connect(db_path) as db:
        cur = db.execute(
            "UPDATE conversations SET status = 'compacted' WHERE status = 'extracting'"
        )
        return cur.rowcount


# ---------- the long-TTL delete (D4 — harvested threads only) ----------


def deletable_thread_ids(cutoff: str, *, db_path: Path = APP_DB_PATH) -> list[str]:
    """Threads whose raw content may be dropped: already harvested (extracted_at set),
    idle past the long TTL, and not pinned. A thread is NEVER deletable before its
    meaning is in memory — that is the D4 safety gate."""
    with _connect(db_path) as db:
        rows = db.execute(
            "SELECT thread_id FROM conversations "
            "WHERE extracted_at IS NOT NULL AND pinned = 0 AND status != 'deleted' "
            "AND last_message_at < ?",
            (cutoff,),
        ).fetchall()
        return [r["thread_id"] for r in rows]


def delete_thread_content(
    thread_id: str, *, cutoff: str, now: str | None = None, db_path: Path = APP_DB_PATH
) -> bool:
    """Drop a harvested thread's raw messages and its resume summary, leaving a light
    tombstone (status='deleted', title + dates kept) so citations that reference it
    ('from your chat …') still resolve.

    Eligibility is RE-CHECKED inside this transaction against `cutoff`, using the same D4
    predicate as `deletable_thread_ids`: a thread pinned, re-activated, given a new message,
    or already deleted since the sweep scanned it is left untouched. The guarded UPDATE is
    the gate — if it changes no row, nothing is deleted. Returns True iff it cleared the
    content."""
    stamp = now or _now()
    with _connect(db_path) as db:
        gated = db.execute(
            "UPDATE conversations SET status = 'deleted', resume_summary = NULL, "
            "compacted_at = COALESCE(compacted_at, ?) "
            "WHERE thread_id = ? AND extracted_at IS NOT NULL AND pinned = 0 "
            "AND status != 'deleted' AND last_message_at < ?",
            (stamp, thread_id, cutoff),
        )
        if gated.rowcount == 0:
            return False  # no longer eligible — content left intact
        db.execute(
            "DELETE FROM conversation_messages WHERE thread_id = ?", (thread_id,)
        )
        return True
