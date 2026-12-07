"""The index of threads and their lifecycle.

Lives in the application DB beside the other operational registries (memory, the
ingestion queue, the documents registry). No embeddings here — a conversation is
plain text keyed by a stable `thread_id`; meaning is derived later, by the distiller.

What was said is stored in one place only, the thread record (`record.py`). This module
keeps the row per thread (title, status, pin, times) and the
live-chat cursor. The record keeps the row current as it is written
(`message_added`), and `connect` makes both modules' tables together.

Two kinds of thread share the index: a chat the user started (`job_id` NULL), and a
thread a background job started (`job_id` names the job). The chat lifecycle below
(retirement, harvest into memory, the long-TTL delete, the user's own delete with
`delete_chat`) is for chats only; a job thread
is listed apart (`list_threads(jobs=True)`) and deleted outright once it has been idle
for its own TTL (`expired_job_thread_ids`, `delete_job_thread`), also after the user
has replied in it.

Lifecycle status:  active -> retired -> deleted. `extracting` is the harvest's claim
state: a retired thread being harvested right now (see the harvest lifecycle below).
"""

import logging
import sqlite3
import uuid
from collections.abc import Iterator, Sequence
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from ..media import jobs
from ..storage import APP_DB_PATH
from . import attachments

log = logging.getLogger(__name__)

# A short display title is derived from the thread's first user message.
_TITLE_CHARS = 60


@dataclass
class Thread:
    thread_id: str
    title: str
    status: str  # active | retired | extracting | deleted
    pinned: bool
    extracted_at: (
        str | None
    )  # set by Step 3 when its meaning is harvested (gates delete)
    created_at: str
    last_message_at: str
    retired_at: str | None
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
                extracted_at    TEXT,
                created_at      TEXT NOT NULL,
                last_message_at TEXT NOT NULL,
                retired_at      TEXT,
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
        extracted_at=r["extracted_at"],
        created_at=r["created_at"],
        last_message_at=r["last_message_at"],
        retired_at=r["retired_at"],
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
    statuses: tuple[str, ...] = ("active", "retired", "extracting"),
    jobs: bool = False,
    with_message: bool = False,
    limit: int = 100,
    db_path: Path = APP_DB_PATH,
) -> list[Thread]:
    """Chats for the history rail, most-recently-active first. Pinned threads float
    to the top so they're easy to find (they're also the ones Step 3 won't delete).
    With `jobs`, the threads background jobs started instead, newest first by their
    last activity. With `with_message`, only the threads whose record holds a message
    from the user (a reply, or what code recorded for a click on the screen, is not
    one), before the `limit` is applied."""
    placeholders = ",".join("?" * len(statuses))
    which, order = (
        ("job_id IS NOT NULL", "last_message_at DESC")
        if jobs
        else ("job_id IS NULL", "pinned DESC, last_message_at DESC")
    )
    if with_message:
        which += (
            " AND EXISTS (SELECT 1 FROM thread_entries WHERE "
            "thread_entries.thread_id = conversations.thread_id AND kind = 'user')"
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


def set_title(thread_id: str, title: str, *, db_path: Path = APP_DB_PATH) -> bool:
    """Give a thread the name written for it (`titles.py`). A deleted thread keeps the
    title it has. True when it was written."""
    with connect(db_path) as db:
        cur = db.execute(
            "UPDATE conversations SET title = ? "
            "WHERE thread_id = ? AND status != 'deleted'",
            (title, thread_id),
        )
        return cur.rowcount > 0


# ---------- is a chat saved to memory ----------

# What a chat's `memory` is (web/API.md): "saving" while the harvest holds it, "saved"
# once its meaning is in memory, "pending" when something was said in it since, "none"
# when nothing was ever said in it.
_SAID = "kind IN ('user', 'assistant')"


def _memory(status: str, extracted_at: str | None, said: bool) -> str:
    if status == "extracting":
        return "saving"
    if extracted_at is not None:
        return "saved"
    return "pending" if said else "none"


def memory_states(
    threads: Sequence[Thread], *, db_path: Path = APP_DB_PATH
) -> dict[str, str]:
    """Each thread's `memory`, by id: from its row, and from one query over the record
    for all of them (which ones hold a user message or a reply)."""
    ids = [thread.thread_id for thread in threads]
    said: set[str] = set()
    if ids:
        with connect(db_path) as db:
            rows = db.execute(
                "SELECT DISTINCT thread_id FROM thread_entries "
                f"WHERE {_SAID} AND thread_id IN ({','.join('?' * len(ids))})",
                ids,
            ).fetchall()
        said = {row["thread_id"] for row in rows}
    return {
        thread.thread_id: _memory(
            thread.status, thread.extracted_at, thread.thread_id in said
        )
        for thread in threads
    }


def delete_chat(
    thread_id: str,
    *,
    discard: bool,
    now: str | None = None,
    db_path: Path = APP_DB_PATH,
) -> str:
    """The user deletes a chat, in one transaction. What it does follows the chat's
    `memory`, read inside the same transaction:

    - ``saved``: its record is erased and the row stays as the tombstone memory's
      citations resolve to (status ``deleted``, `retired_at` kept or set), as the
      long-TTL delete leaves it (`delete_thread_content`), whatever its age or pin.
    - ``none``, or ``pending`` with `discard`: the row and the record are erased
      outright. Nothing cites a chat that was never harvested.

    Either way its files go too (`_remove_files`), once the transaction is in.

    Returns ``"deleted"``, or why nothing was deleted: ``"not_saved"`` (``pending``
    without `discard`: what was said would be lost), ``"saving"`` (the harvest holds
    it), ``"missing"`` (no such chat: none, already deleted, or a job thread)."""
    outcome = _delete_chat(thread_id, discard=discard, now=now, db_path=db_path)
    if outcome == "deleted":
        _remove_files(thread_id, db_path=db_path)
    return outcome


def _remove_files(thread_id: str, *, db_path: Path) -> None:
    """The picture jobs of a deleted thread (`jobs.forget`: one waiting is never
    taken, one working is stopped), then the files its messages carried and the
    pictures made for it (`attachments`), removed. Every delete that erases a thread's
    record calls it once its transaction is in, so a file never outlives the record
    that names it. The delete stands even when the removal fails: that is logged, and
    the jobs or the files are left."""
    try:
        jobs.forget(thread_id, db_path=db_path)
    except sqlite3.Error:
        log.warning(
            "the picture jobs of deleted thread %s could not be removed", thread_id
        )
    try:
        attachments.remove(thread_id, db_path=db_path)
    except OSError:
        log.warning("the files of deleted thread %s could not be removed", thread_id)


def _delete_chat(
    thread_id: str, *, discard: bool, now: str | None, db_path: Path
) -> str:
    """`delete_chat`'s transaction."""
    stamp = now or _now()
    with connect(db_path) as db:
        db.execute("BEGIN IMMEDIATE")  # read the state and delete as one step
        row = db.execute(
            "SELECT status, extracted_at, job_id FROM conversations "
            "WHERE thread_id = ?",
            (thread_id,),
        ).fetchone()
        if row is None or row["status"] == "deleted" or row["job_id"] is not None:
            return "missing"
        said = db.execute(
            f"SELECT 1 FROM thread_entries WHERE thread_id = ? AND {_SAID} LIMIT 1",
            (thread_id,),
        ).fetchone()
        memory = _memory(row["status"], row["extracted_at"], said is not None)
        if memory == "saving":
            return "saving"
        if memory == "pending" and not discard:
            return "not_saved"
        if memory == "saved":
            db.execute(
                "UPDATE conversations SET status = 'deleted', "
                "retired_at = COALESCE(retired_at, ?) WHERE thread_id = ?",
                (stamp, thread_id),
            )
        else:
            db.execute("DELETE FROM conversations WHERE thread_id = ?", (thread_id,))
        db.execute("DELETE FROM thread_entries WHERE thread_id = ?", (thread_id,))
        return "deleted"


# ---------- the index follows the record ----------


def message_added(
    db: sqlite3.Connection, thread_id: str, role: str, text: str, stamp: str
) -> None:
    """Bring a thread's row up to date for a user message or a reply just added to the
    record, on the record's open connection, so the entry and this update are one
    transaction (`record.append_user`, `record.append_assistant`).

    The row is created if the thread has none (a turn saved to a thread deleted, or
    never created, since the turn started is kept under the same id). The thread's
    clock moves to `stamp`. A *retired* thread is reactivated (the user returned) and
    its extraction mark cleared, so the now-longer thread is re-harvested after it next
    retires. So is a *deleted* one: its
    old text is gone for good, but what is said now is a live conversation again, and
    must be listed, retired, harvested and deleted in its turn (left as `deleted`, the
    new text would sit in the record unseen and never expire). A thread being harvested
    right now is left in that state. A blank title is set from a user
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
        "status = CASE WHEN status IN ('retired', 'deleted') THEN 'active' "
        "ELSE status END, "
        "extracted_at = CASE WHEN status IN ('retired', 'deleted') THEN NULL "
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


def retire_idle(cutoff: str, now: str, *, db_path: Path = APP_DB_PATH) -> list[str]:
    """Retire the active chats whose last message is older than `cutoff` and that
    actually have messages (a user message or a reply in the record): status becomes
    `retired`, `retired_at` becomes `now`. Returns exactly the ids changed. It is one
    statement, so two sweeps at once never retire the same thread. A job thread is
    never retired."""
    with connect(db_path) as db:
        rows = db.execute(
            "UPDATE conversations SET status = 'retired', retired_at = ? "
            "WHERE status = 'active' AND job_id IS NULL AND last_message_at < ? "
            "AND EXISTS (SELECT 1 FROM thread_entries e "
            "            WHERE e.thread_id = conversations.thread_id "
            "            AND e.kind IN ('user', 'assistant')) "
            "RETURNING thread_id",
            (now, cutoff),
        ).fetchall()
    return [r["thread_id"] for r in rows]


def retire_chat(thread_id: str, now: str, *, db_path: Path = APP_DB_PATH) -> bool:
    """Retire one chat now, whatever its idle time, so it can be harvested at once (a
    chat the user saves before deleting it): guarded as `retire_idle` is, on an active
    chat with messages. True when it was retired."""
    with connect(db_path) as db:
        cur = db.execute(
            "UPDATE conversations SET status = 'retired', retired_at = ? "
            "WHERE thread_id = ? AND status = 'active' AND job_id IS NULL "
            "AND EXISTS (SELECT 1 FROM thread_entries e "
            "            WHERE e.thread_id = conversations.thread_id "
            "            AND e.kind IN ('user', 'assistant'))",
            (now, thread_id),
        )
        return cur.rowcount > 0


# ---------- harvest lifecycle (driven by harvest.py — Step 3) ----------
# A retired thread that hasn't been harvested is `status='retired'` with
# `extracted_at IS NULL`. That queryable state IS the harvest queue — no separate
# table. Claim/lease: retired -> extracting -> retired (+ mark).


def harvestable_thread_ids(*, db_path: Path = APP_DB_PATH) -> list[str]:
    """Retired, not-yet-harvested chats (oldest first). A job thread is never one."""
    with connect(db_path) as db:
        rows = db.execute(
            "SELECT thread_id FROM conversations "
            "WHERE status = 'retired' AND extracted_at IS NULL AND job_id IS NULL "
            "ORDER BY retired_at, thread_id"
        ).fetchall()
        return [r["thread_id"] for r in rows]


def claim_for_extraction(thread_id: str, *, db_path: Path = APP_DB_PATH) -> bool:
    """Flip retired -> extracting, guarded, so a thread is harvested exactly once."""
    with connect(db_path) as db:
        cur = db.execute(
            "UPDATE conversations SET status = 'extracting' "
            "WHERE thread_id = ? AND status = 'retired' AND extracted_at IS NULL",
            (thread_id,),
        )
        return cur.rowcount > 0


def mark_extracted(
    thread_id: str, *, now: str | None = None, db_path: Path = APP_DB_PATH
) -> None:
    """Record that a thread's meaning has been harvested (extracting -> retired,
    extracted_at set). Only now may the long-TTL delete ever touch its raw messages."""
    stamp = now or _now()
    with connect(db_path) as db:
        db.execute(
            "UPDATE conversations SET status = 'retired', extracted_at = ? "
            "WHERE thread_id = ?",
            (stamp, thread_id),
        )


def recover_extracting(*, db_path: Path = APP_DB_PATH) -> int:
    """Reset any thread stuck in 'extracting' (a crash mid-harvest) back to 'retired'
    so the next harvest sweep retries it. Returns how many were recovered."""
    with connect(db_path) as db:
        cur = db.execute(
            "UPDATE conversations SET status = 'retired' WHERE status = 'extracting'"
        )
        return cur.rowcount


def release_claim(thread_id: str, *, db_path: Path = APP_DB_PATH) -> bool:
    """Give back one thread's harvest claim (extracting -> retired), leaving every
    other thread's as it is: its harvest failed and a later one retries it. True when
    it held one."""
    with connect(db_path) as db:
        cur = db.execute(
            "UPDATE conversations SET status = 'retired' "
            "WHERE thread_id = ? AND status = 'extracting'",
            (thread_id,),
        )
        return cur.rowcount > 0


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
    """Drop a harvested thread's raw content, leaving a light
    tombstone (status='deleted', title + dates kept) so citations that reference it
    ('from your chat …') still resolve.

    The raw content is everything the thread record holds for it (messages, replies,
    tool results, notes): text the delete rule has expired must not survive anywhere.
    Row and record change in this one transaction; the files its messages carried go
    once it is in (`_remove_files`).

    Eligibility is RE-CHECKED inside this transaction against `cutoff`, using the same D4
    predicate as `deletable_thread_ids`: a thread pinned, re-activated, given a new message,
    or already deleted since the sweep scanned it is left untouched. The guarded UPDATE is
    the gate — if it changes no row, nothing is deleted. Returns True iff it cleared the
    content."""
    stamp = now or _now()
    with connect(db_path) as db:
        gated = db.execute(
            "UPDATE conversations SET status = 'deleted', "
            "retired_at = COALESCE(retired_at, ?) "
            "WHERE thread_id = ? AND extracted_at IS NOT NULL AND pinned = 0 "
            "AND status != 'deleted' AND job_id IS NULL AND last_message_at < ?",
            (stamp, thread_id, cutoff),
        )
        if gated.rowcount == 0:
            return False  # no longer eligible — content left intact
        db.execute("DELETE FROM thread_entries WHERE thread_id = ?", (thread_id,))
    _remove_files(thread_id, db_path=db_path)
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
    it, in one transaction, then the files its messages carried (`_remove_files`). No
    tombstone: nothing cites a job thread. Re-checked inside the transaction against
    `cutoff`, so a thread with new activity since the scan is left as it is. Returns
    True when it was deleted."""
    with connect(db_path) as db:
        gone = db.execute(
            "DELETE FROM conversations "
            "WHERE thread_id = ? AND job_id IS NOT NULL AND last_message_at < ?",
            (thread_id, cutoff),
        )
        if gone.rowcount == 0:
            return False
        db.execute("DELETE FROM thread_entries WHERE thread_id = ?", (thread_id,))
    _remove_files(thread_id, db_path=db_path)
    return True
