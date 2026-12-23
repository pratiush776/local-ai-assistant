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

Lifecycle status:  active -> retired. `extracting` is the harvest's claim state: a
retired thread being harvested right now (see the harvest lifecycle below). A deleted
thread leaves nothing behind (`delete_chat`): no row, no record, no files, no turn
records, no bytes in the database file. What was saved to memory from it stays. A row
an older version left with status ``deleted`` reads everywhere as no thread.
"""

import json
import logging
import sqlite3
import uuid
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from assistant import volatile

from ..media import jobs
from ..models import gateway
from ..storage import APP_DB_PATH, empty_write_ahead_log
from ..trace import recorder
from . import attachments

log = logging.getLogger(__name__)

# A short display title is derived from the thread's first user message.
_TITLE_CHARS = 60


@dataclass
class Thread:
    thread_id: str
    title: str
    status: str  # active | retired | extracting (deleted: a row an older version left)
    pinned: bool
    extracted_at: (
        str | None
    )  # set by Step 3 when its meaning is harvested (gates delete)
    created_at: str
    last_message_at: str
    retired_at: str | None
    job_id: str | None = None  # the background job that started it; None for a chat
    memory_paused: bool = False  # the automatic retry budget is exhausted
    meeting: bool = False  # only explicitly accepted owner notes may leave this chat


@dataclass
class Message:
    """One user message or reply text of a thread, as `record.messages` reads it."""

    id: int  # the record entry's id
    thread_id: str
    role: str  # user | assistant
    content: str
    created_at: str
    # What of a user message is the person's own words: `content` without the long texts
    # they pasted (`agent.notes.own_words`). For the assistant's, the same as `content`.
    own: str


@contextmanager
def connect(path: Path) -> Iterator[sqlite3.Connection]:
    """Open the conversations data, creating every table of it that is missing: the
    thread index (`conversations`), the live-chat cursor, and the thread record
    (`thread_entries`, whose rules live in `record.py`). One schema, made in one place,
    so a database opened through either module has all of it. The connection commits
    when the block ends and rolls back if it raises. What it deletes or overwrites is
    overwritten with zeros in the file (``secure_delete``), so a deleted chat's text is
    not left in the file's free space."""
    with volatile.connection(path) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA secure_delete = ON")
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
        # Kept separate so older databases need no table rewrite. The boundary
        # lasts for every turn, including after a restart or a change of title.
        db.execute(
            "CREATE TABLE IF NOT EXISTS meeting_threads (thread_id TEXT PRIMARY KEY)"
        )
        # The talk in which Splash gets to know the person (`assistant.meeting`): where it
        # stands, what the opening of each such chat was made from, and the lines on its
        # paper.
        db.execute("""
            CREATE TABLE IF NOT EXISTS first_meeting (
                id        INTEGER PRIMARY KEY CHECK (id = 1),
                state     TEXT NOT NULL,
                thread_id TEXT
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS meeting_openings (
                thread_id TEXT PRIMARY KEY,
                first     INTEGER NOT NULL,
                name      TEXT NOT NULL
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS meeting_lines (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                thread_id   TEXT NOT NULL,
                heading     TEXT NOT NULL,
                text        TEXT NOT NULL,
                turn_id     TEXT NOT NULL,
                observed_at TEXT NOT NULL
            )
        """)
        # The last message of each chat whose notes were taken (`assistant.notebook`).
        db.execute("""
            CREATE TABLE IF NOT EXISTS notes_read (
                thread_id TEXT PRIMARY KEY,
                entry     INTEGER NOT NULL
            )
        """)
        # Retry budget for a claimed or failed chat. No transcript or error text.
        # NULL means automatic attempts have paused until the input changes.
        db.execute("""
            CREATE TABLE IF NOT EXISTS harvest_retries (
                thread_id TEXT PRIMARY KEY,
                failures INTEGER NOT NULL,
                retry_at REAL
            )
        """)
        # No messages or media. The turn IDs let a retry find the model logs
        # even after the conversation record has been erased.
        db.execute("""
            CREATE TABLE IF NOT EXISTS pending_chat_cleanup (
                thread_id TEXT PRIMARY KEY,
                turn_ids TEXT NOT NULL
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


# Include the retry state in the same query for a chat and the whole chat list.
_THREAD_SELECT = (
    "SELECT conversations.*, conversations.thread_id IN (SELECT thread_id FROM meeting_threads) AS meeting, "
    "(r.thread_id IS NOT NULL AND r.retry_at IS NULL) AS memory_paused "
    "FROM conversations LEFT JOIN harvest_retries r USING (thread_id) "
)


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
        memory_paused=bool(r["memory_paused"]),
        meeting=bool(r["meeting"]),
    )


# ---------- threads ----------


def create_thread(
    *,
    title: str = "",
    meeting: bool = False,
    job_id: str | None = None,
    now: str | None = None,
    db_path: Path = APP_DB_PATH,
) -> str:
    """Open a new thread and return its stable id. `job_id` names the background job
    that starts it; None for a chat. `meeting` marks a talk about the person: it stays out
    of memory for its whole life (`meeting_threads`)."""
    with connect(db_path) as db:
        return create_in(db, title=title, meeting=meeting, job_id=job_id, now=now)


def create_in(
    db: sqlite3.Connection,
    *,
    title: str = "",
    meeting: bool = False,
    job_id: str | None = None,
    now: str | None = None,
) -> str:
    """`create_thread`, on an open connection."""
    thread_id = uuid.uuid4().hex[:12]
    stamp = now or _now()
    db.execute(
        "INSERT INTO conversations "
        "(thread_id, title, job_id, created_at, last_message_at) "
        "VALUES (?, ?, ?, ?, ?)",
        (thread_id, title, job_id, stamp, stamp),
    )
    if meeting:
        db.execute("INSERT INTO meeting_threads VALUES (?)", (thread_id,))
    return thread_id


def get_thread(thread_id: str, *, db_path: Path = APP_DB_PATH) -> Thread | None:
    with connect(db_path) as db:
        r = db.execute(_THREAD_SELECT + "WHERE thread_id = ?", (thread_id,)).fetchone()
        return _thread(r) if r else None


def list_threads(
    *,
    statuses: tuple[str, ...] = ("active", "retired", "extracting"),
    jobs: bool = False,
    with_message: bool = False,
    limit: int | None = 100,
    db_path: Path = APP_DB_PATH,
) -> list[Thread]:
    """Chats for the history rail, most-recently-active first. Pinned threads float
    to the top so they're easy to find (they're also the ones Step 3 won't delete).
    With `jobs`, the threads background jobs started instead, newest first by their
    last activity. With `with_message`, only the threads whose record holds a message
    from the user (a reply, or what code recorded for a click on the screen, is not
    one), before the `limit` is applied. Pass None to list all matches."""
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
            _THREAD_SELECT + f"WHERE status IN ({placeholders}) "
            f"AND {which} ORDER BY {order} LIMIT ?",
            (*statuses, -1 if limit is None else limit),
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
    """Give a thread the name written for it (`titles.py`). A thread that is gone (no
    row, or a row an older version left ``deleted``) gets none. True when it was
    written."""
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


def memory_with_message(thread: Thread) -> str:
    """The list already checked for a user message, so it needs no second query."""
    return (
        "none"
        if thread.meeting
        else _memory(thread.status, thread.extracted_at, said=True)
    )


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
        thread.thread_id: "none"
        if thread.meeting
        else _memory(thread.status, thread.extracted_at, thread.thread_id in said)
        for thread in threads
    }


def delete_chat(thread_id: str, *, discard: bool, db_path: Path = APP_DB_PATH) -> str:
    """The user deletes a chat, in one transaction. Whether it may follows the chat's
    `memory`, read inside the same transaction: a chat whose memory is ``none`` or
    ``saved``, or ``pending`` with `discard`, is deleted, its row and its record erased
    outright. What was saved to memory from it stays; nothing else of it does: once the
    transaction is in, the rest of it is erased too (`_erase_remains`).

    A chat with no row at all is one already deleted: what may be left of it (by a
    delete whose erase failed) is erased again, and it is ``"missing"``. That finds its
    files, its picture jobs and the turn records that carry its id. A retry
    finds its model-call records via the turn ids kept until cleanup succeeds.

    Returns ``"deleted"``; ``"leftovers"`` when the chat is deleted but something of it
    could not be erased (logged as an error); or why
    nothing was deleted: ``"not_saved"`` (``pending`` without `discard`: what was said
    would be lost), ``"saving"`` (the harvest holds it), ``"missing"`` (no such chat:
    none, already deleted, or a job thread)."""
    outcome, turn_ids = _delete_chat(thread_id, discard=discard, db_path=db_path)
    if turn_ids is not None and not _erase_remains(
        thread_id, turn_ids, db_path=db_path
    ):
        return "leftovers"
    return outcome


def _has_table(db: sqlite3.Connection, name: str) -> bool:
    return (
        db.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)
        ).fetchone()
        is not None
    )


def _erase(db: sqlite3.Connection, thread_id: str) -> set[str]:
    """Inside a delete's transaction: the ids of the thread's turns, collected from its
    record and from its picture jobs (`media_jobs`, once the database has that table)
    before the record is erased; then its record erased, the marks of the memories
    erased or corrected from it (`erased_memories`, once the database has that table:
    what keeps it from teaching their words again, `memory.store.mark_chat`) erased, the
    live-chat cursor taken off it, and the paper of a meeting there with it
    (`meeting.deleted`). Returns those ids."""
    from .. import meeting  # it imports this module: not at import

    rows = db.execute(
        "SELECT DISTINCT turn_id FROM thread_entries "
        "WHERE thread_id = ? AND turn_id IS NOT NULL",
        (thread_id,),
    ).fetchall()
    turn_ids = {row["turn_id"] for row in rows}
    if _has_table(db, "media_jobs"):
        rows = db.execute(
            "SELECT DISTINCT turn_id FROM media_jobs WHERE thread_id = ?", (thread_id,)
        ).fetchall()
        turn_ids |= {row["turn_id"] for row in rows}
    db.execute("DELETE FROM harvest_retries WHERE thread_id = ?", (thread_id,))
    pending = db.execute(
        "SELECT turn_ids FROM pending_chat_cleanup WHERE thread_id = ?", (thread_id,)
    ).fetchone()
    if pending is not None:
        turn_ids.update(json.loads(pending["turn_ids"]))
    if turn_ids:
        db.execute(
            "INSERT OR REPLACE INTO pending_chat_cleanup VALUES (?, ?)",
            (thread_id, json.dumps(sorted(turn_ids))),
        )
    meeting.deleted(db, thread_id)
    db.execute("DELETE FROM thread_entries WHERE thread_id = ?", (thread_id,))
    if _has_table(db, "erased_memories"):
        db.execute("DELETE FROM erased_memories WHERE thread_id = ?", (thread_id,))
    db.execute(
        "UPDATE conversation_cursor SET thread_id = NULL WHERE thread_id = ?",
        (thread_id,),
    )
    return turn_ids


def _drop_origin(db_path: Path, thread_id: str) -> None:
    """The notes about the person the chat gave stay, without where they came from."""
    from assistant import owner

    owner.dropped(db_path, thread_id)
    with connect(db_path) as db:
        db.execute("DELETE FROM meeting_threads WHERE thread_id=?", (thread_id,))


def _forget_texts(thread_id: str) -> None:
    from ..agent import snapshot  # it imports this module: not at import

    snapshot.forget(thread_id)


def _erase_remains(thread_id: str, turn_ids: set[str], *, db_path: Path) -> bool:
    """Once a delete's transaction is in, the rest of the thread erased: what its screens
    were read as, kept in memory (`agent.snapshot.forget`), its picture
    jobs (`jobs.forget`: one waiting is never taken, one working is stopped), the files
    its messages carried and the pictures made for it (`attachments`), the turn records
    of it (`recorder.erase_chat`) and the records of its turns' model calls
    (`gateway.erase_calls`), then the database's write-ahead log, when it has one, so
    the deleted rows' old pages are not left in it (`empty_write_ahead_log`). Every
    delete that erases a thread's record calls it, with the thread's turn ids
    (`_erase`).

    Each step is tried even when one before it failed. The delete stands when one
    fails: that is logged as an error, and False is returned."""
    steps = (
        ("the texts of the screens", lambda: _forget_texts(thread_id)),
        ("the origin of its notes", lambda: _drop_origin(db_path, thread_id)),
        ("the picture jobs", lambda: jobs.forget(thread_id, db_path=db_path)),
        ("the files", lambda: attachments.remove(thread_id, db_path=db_path)),
        ("the turn records", lambda: recorder.erase_chat(thread_id, turn_ids)),
        ("the model-call records", lambda: gateway.erase_calls(turn_ids)),
    )
    erased = True
    for what, step in steps:
        try:
            step()
        except Exception:
            log.exception(
                "%s of deleted thread %s could not be erased", what, thread_id
            )
            erased = False
    try:
        # Remove the last identifiers before emptying the log so neither
        # SQLite file keeps a copy of them after a successful cleanup.
        if erased and turn_ids:
            with connect(db_path) as db:
                db.execute(
                    "DELETE FROM pending_chat_cleanup WHERE thread_id = ?", (thread_id,)
                )
        empty_write_ahead_log(db_path)
    except Exception:
        log.exception(
            "the write-ahead log of deleted thread %s could not be erased", thread_id
        )
        erased = False
    return erased


def retry_chat_cleanup(*, db_path: Path = APP_DB_PATH) -> None:
    """Retry an interrupted erase at the regular deletion sweep, including jobs."""
    with connect(db_path) as db:
        pending = db.execute(
            "SELECT thread_id, turn_ids FROM pending_chat_cleanup "
            "WHERE thread_id NOT IN (SELECT thread_id FROM conversations)"
        ).fetchall()
    for row in pending:
        _erase_remains(
            row["thread_id"], set(json.loads(row["turn_ids"])), db_path=db_path
        )


def _delete_chat(
    thread_id: str, *, discard: bool, db_path: Path
) -> tuple[str, set[str] | None]:
    """`delete_chat`'s transaction: its outcome, and the turn ids of what it erased
    (None when it erased nothing)."""
    with connect(db_path) as db:
        db.execute("BEGIN IMMEDIATE")  # read the state and delete as one step
        row = db.execute(
            "SELECT status, extracted_at, job_id FROM conversations "
            "WHERE thread_id = ?",
            (thread_id,),
        ).fetchone()
        if row is None:
            return "missing", _erase(db, thread_id)
        if row["status"] == "deleted" or row["job_id"] is not None:
            return "missing", None
        said = db.execute(
            f"SELECT 1 FROM thread_entries WHERE thread_id = ? AND {_SAID} LIMIT 1",
            (thread_id,),
        ).fetchone()
        memory = _memory(row["status"], row["extracted_at"], said is not None)
        if memory == "saving":
            return "saving", None
        if (
            memory == "pending"
            and not discard
            and not db.execute(
                "SELECT 1 FROM meeting_threads WHERE thread_id=?", (thread_id,)
            ).fetchone()
        ):
            return "not_saved", None
        db.execute("DELETE FROM conversations WHERE thread_id = ?", (thread_id,))
        return "deleted", _erase(db, thread_id)


# ---------- the screen state an older version kept with each chat ----------

# The notes an older version kept of each chat's own screen (its app view, the view a
# reply was written from, the rows on the person's screen, a click's line), and the
# note that marked a turn code made for a list asked for on the screen.
_SCREEN_NOTES = ("app_view", "app_view_seen", "app_window", "screen_event")
_SCREEN_CALL = "screen_call"
# The clean-ups done once in a database, by name (`ONCE`): the mark that one was done.
ONCE = "CREATE TABLE IF NOT EXISTS done_once (name TEXT PRIMARY KEY, done_at TEXT)"
_SCREEN_STATE = "screen_state_dropped"


def drop_screen_state(*, db_path: Path = APP_DB_PATH) -> tuple[int, int]:
    """Once in a database's life (its ``done_once`` mark): the page owns the screen,
    so what an older version kept of each chat's own screen goes. In one transaction,
    every entry of a turn code made for a list asked for on the screen (its
    ``screen_call`` note) and every note of `_SCREEN_NOTES` are dropped; then every
    hidden draft (empty, outside meetings and the live chat) is deleted via `delete_chat`;
    then the mark is kept. Once marked it does nothing, so a chat of this version that
    holds no message yet (a picture not sent) is never taken for a hidden draft.
    Returns how many entries and drafts went."""
    marks = ",".join("?" * len(_SCREEN_NOTES))
    with connect(db_path) as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute(ONCE)
        done = db.execute(
            "SELECT 1 FROM done_once WHERE name = ?", (_SCREEN_STATE,)
        ).fetchone()
        if done is not None:
            return 0, 0
        dropped = db.execute(
            "DELETE FROM thread_entries WHERE turn_id IN ("
            "SELECT turn_id FROM thread_entries WHERE kind = 'note' "
            "AND json_extract(payload, '$.what') = ? AND turn_id IS NOT NULL)",
            (_SCREEN_CALL,),
        ).rowcount
        dropped += db.execute(
            "DELETE FROM thread_entries WHERE kind = 'note' "
            f"AND json_extract(payload, '$.what') IN ({marks})",
            _SCREEN_NOTES,
        ).rowcount
        drafts = [
            row["thread_id"]
            for row in db.execute(
                "SELECT thread_id FROM conversations c WHERE job_id IS NULL "
                "AND thread_id NOT IN (SELECT thread_id FROM meeting_threads) "
                "AND status != 'deleted' AND NOT EXISTS (SELECT 1 FROM thread_entries "
                f"e WHERE e.thread_id = c.thread_id AND e.{_SAID}) "
                "AND thread_id IS NOT (SELECT thread_id FROM conversation_cursor "
                "WHERE id = 1)"
            ).fetchall()
        ]
    deleted = sum(
        delete_chat(thread_id, discard=True, db_path=db_path) == "deleted"
        for thread_id in drafts
    )
    with connect(db_path) as db:
        db.execute(ONCE)
        db.execute(
            "INSERT OR IGNORE INTO done_once (name, done_at) VALUES (?, ?)",
            (_SCREEN_STATE, _now()),
        )
    if dropped:
        empty_write_ahead_log(db_path)
    return dropped, deleted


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
    retires. So is a row an older version left *deleted*: its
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
    # Reset the retry budget only when the transcript changes, in the same
    # transaction as the new message. Renames and bookkeeping notes leave it alone.
    db.execute("DELETE FROM harvest_retries WHERE thread_id = ?", (thread_id,))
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
    (missing, or a row an older version left deleted: its old text is gone, so it is
    not carried on).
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
            "AND thread_id NOT IN (SELECT thread_id FROM meeting_threads) "
            "ORDER BY retired_at, thread_id"
        ).fetchall()
        return [r["thread_id"] for r in rows]


def claim_for_extraction(
    thread_id: str, *, scheduled_at: datetime | None = None, db_path: Path = APP_DB_PATH
) -> bool:
    """Claim a retired thread. A manual save may retry even while a sweep must wait."""
    at = scheduled_at.timestamp() if scheduled_at is not None else None
    with connect(db_path) as db:
        cur = db.execute(
            "UPDATE conversations SET status = 'extracting' "
            "WHERE thread_id = ? AND status = 'retired' AND extracted_at IS NULL "
            "AND thread_id NOT IN (SELECT thread_id FROM meeting_threads) "
            "AND (? IS NULL OR NOT EXISTS ("
            "  SELECT 1 FROM harvest_retries WHERE thread_id = conversations.thread_id "
            "  AND (retry_at IS NULL OR retry_at > ?)))",
            (thread_id, at, at),
        )
        if not cur.rowcount:
            return False
        # message_added deletes this row when the input changes, even if two
        # messages have identical timestamps. Never replace a prior failure count.
        db.execute(
            "INSERT OR IGNORE INTO harvest_retries (thread_id, failures, retry_at) "
            "VALUES (?, 0, 0)",
            (thread_id,),
        )
        return True


def _reopen_changed(db: sqlite3.Connection, thread_id: str) -> bool:
    """Release an outdated claim without counting the old work against new input."""
    return bool(
        db.execute(
            "UPDATE conversations SET status = 'active' "
            "WHERE thread_id = ? AND status = 'extracting' AND NOT EXISTS "
            "(SELECT 1 FROM harvest_retries WHERE thread_id = conversations.thread_id)",
            (thread_id,),
        ).rowcount
    )


def extraction_failed(
    thread_id: str,
    now: datetime,
    delays: Sequence[timedelta],
    *,
    db_path: Path = APP_DB_PATH,
) -> None:
    """Release just this claim and persist its next retry in one transaction."""
    with connect(db_path) as db:
        if _reopen_changed(db, thread_id):
            return
        released = db.execute(
            "UPDATE conversations SET status = 'retired' "
            "WHERE thread_id = ? AND status = 'extracting'",
            (thread_id,),
        )
        if not released.rowcount:
            return
        count = db.execute(
            "SELECT failures FROM harvest_retries WHERE thread_id = ?", (thread_id,)
        ).fetchone()["failures"]
        retry_at = (now + delays[count]).timestamp() if count < len(delays) else None
        db.execute(
            "UPDATE harvest_retries SET failures = ?, retry_at = ? WHERE thread_id = ?",
            (count + 1, retry_at, thread_id),
        )


def mark_extracted(
    thread_id: str, *, now: str | None = None, db_path: Path = APP_DB_PATH
) -> bool:
    """Mark a chat saved only if the claim still covers all its messages.
    Only then can the long-TTL delete touch its raw messages."""
    stamp = now or _now()
    with connect(db_path) as db:
        if _reopen_changed(db, thread_id):
            return False
        saved = db.execute(
            "UPDATE conversations SET status = 'retired', extracted_at = ? "
            "WHERE thread_id = ?",
            (stamp, thread_id),
        )
        db.execute("DELETE FROM harvest_retries WHERE thread_id = ?", (thread_id,))
        return saved.rowcount > 0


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
        if _reopen_changed(db, thread_id):
            return True
        db.execute(
            "DELETE FROM harvest_retries WHERE thread_id = ? AND failures = 0",
            (thread_id,),
        )
        cur = db.execute(
            "UPDATE conversations SET status = 'retired' "
            "WHERE thread_id = ? AND status = 'extracting'",
            (thread_id,),
        )
        return cur.rowcount > 0


# ---------- long-TTL cleanup after learning or independent note review ----------


def deletable_thread_ids(cutoff: str, *, db_path: Path = APP_DB_PATH) -> list[str]:
    """Expiry requires a harvested chat or a meeting chat with independent
    approved notes. Both respect pins and the ordinary inactivity limit."""
    with connect(db_path) as db:
        rows = db.execute(
            "SELECT thread_id FROM conversations "
            "WHERE (extracted_at IS NOT NULL OR thread_id IN (SELECT thread_id FROM meeting_threads)) "
            "AND pinned = 0 AND status != 'deleted' "
            "AND job_id IS NULL AND last_message_at < ?",
            (cutoff,),
        ).fetchall()
        return [r["thread_id"] for r in rows]


def delete_thread_content(
    thread_id: str, *, cutoff: str, db_path: Path = APP_DB_PATH
) -> bool:
    """Delete an eligible chat whose time is up, as the user's delete does
    (`delete_chat`): its row and everything the thread record holds for it (messages,
    replies, tool results, notes) in this one transaction, then the rest of it once it
    is in (`_erase_remains`, whose failure is logged as an error). Text the delete rule
    has expired must not survive anywhere; what was saved to memory from it stays.

    Eligibility is RE-CHECKED inside this transaction against `cutoff`, using the same D4
    predicate as `deletable_thread_ids`: a thread pinned, re-activated, given a new message,
    or already deleted since the sweep scanned it is left untouched. The guarded DELETE is
    the gate — if it removes no row, nothing is deleted. Returns True iff it deleted
    the chat."""
    with connect(db_path) as db:
        gated = db.execute(
            "DELETE FROM conversations "
            "WHERE thread_id = ? AND (extracted_at IS NOT NULL OR thread_id IN "
            "(SELECT thread_id FROM meeting_threads)) AND pinned = 0 "
            "AND status != 'deleted' AND job_id IS NULL AND last_message_at < ?",
            (thread_id, cutoff),
        )
        if gated.rowcount == 0:
            return False  # no longer eligible — content left intact
        turn_ids = _erase(db, thread_id)
    _erase_remains(thread_id, turn_ids, db_path=db_path)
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
    it, in one transaction, then the rest of it once it is in (`_erase_remains`, whose
    failure is logged as an error). Re-checked inside the transaction against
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
        turn_ids = _erase(db, thread_id)
    _erase_remains(thread_id, turn_ids, db_path=db_path)
    return True
