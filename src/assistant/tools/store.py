"""The tools' own tables: events (and the last event id given out, `new_event_id`),
reminders, the drafts — and the People tables, whose
schema is owned by `assistant.people` and created here so one database holds them all.

They live in the application database (data/assistant.db), with an empty local calendar by
default. ASSISTANT_DEMO_CALENDAR=1 imports sample events at calendar creation.
Agent evals give each task a fresh in-memory database (`temporary_database`).
The tables are made on the first tool call (`ensure_ready`),
not at import, so importing a tool has no side effect.
"""

import json
import os
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from contextvars import ContextVar
from pathlib import Path

from assistant import clock
from assistant.storage import APP_DB_PATH as DB_PATH

CALENDAR_SEED = Path("data/assets/persona/calendar.json")

_temporary_db: ContextVar[sqlite3.Connection | None] = ContextVar(
    "temporary_db", default=None
)


def in_memory() -> bool:
    """Whether this context uses an isolated database with no other processes."""
    return _temporary_db.get() is not None


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    """The tools' tables, as one transaction: the context's temporary database when
    there is one (`temporary_database`), the application database otherwise."""
    temporary = _temporary_db.get()
    if temporary is not None:
        with temporary:
            yield temporary
        return
    with closing(sqlite3.connect(DB_PATH)) as conn, conn:
        conn.row_factory = sqlite3.Row
        yield conn


@contextmanager
def temporary_database() -> Iterator[sqlite3.Connection]:
    """Give tool calls in this context a fresh, seeded SQLite database.

    check_same_thread=False lets a thread other than the one that opened the connection
    use it. Tool calls come one at a time, so that is safe."""
    with closing(sqlite3.connect(":memory:", check_same_thread=False)) as conn:
        conn.row_factory = sqlite3.Row
        token = _temporary_db.set(conn)
        try:
            init_db()
            yield conn
        finally:
            _temporary_db.reset(token)


EVENT_COLS = "id,title,start,end,location,participants,description,organizer"


def _event_rows(seed: dict) -> list[tuple]:
    """Map persona calendar JSON -> event table rows. One source of the column order,
    for demos and isolated evals (participants list -> comma string and an
    invitation's `organizer`, empty for the user's own event)."""
    return [
        (
            e["id"],
            e["title"],
            clock.shift_iso(
                e["start"]
            ),  # slide the persona calendar onto today()'s window
            clock.shift_iso(e["end"]),
            e.get("location", ""),
            ", ".join(e.get("participants", [])),
            e.get("description", ""),
            e.get("organizer", ""),
        )
        for e in seed["events"]
    ]


def _approval_versions(
    conn: sqlite3.Connection, table: str, columns: set[str], fields: str
) -> None:
    """One revision per row, renewed even on a delete/reinsert or edit/undo.

    SQLite owns the revision so hand edits, tools, send attempts and workers
    in other processes all invalidate prior cards. Background bookkeeping
    such as marking a draft 'asked' leaves the person's item unchanged.
    """
    if "approval_version" not in columns:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN approval_version TEXT")
        conn.execute(f"UPDATE {table} SET approval_version = hex(randomblob(16))")
    for event, clause in (("insert", "INSERT"), ("update", f"UPDATE OF id,{fields}")):
        conn.execute(
            f"CREATE TRIGGER IF NOT EXISTS {table}_version_on_{event} "
            f"AFTER {clause} ON {table} BEGIN "
            f"UPDATE {table} SET approval_version = hex(randomblob(16)) WHERE id=NEW.id; "
            "END"
        )


def init_db() -> None:
    """Initialize tool tables and migrate existing calendars without refilling them."""
    if _temporary_db.get() is None:
        DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with connect() as conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS reminders (
                id INTEGER PRIMARY KEY AUTOINCREMENT, text TEXT, date TEXT, time TEXT,
                done INTEGER DEFAULT 0, note TEXT);
            CREATE TABLE IF NOT EXISTS event_ids (last INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS drafts (
                id INTEGER PRIMARY KEY AUTOINCREMENT, recipient TEXT, subject TEXT,
                body TEXT, reply_to TEXT, changed TEXT, asked INTEGER DEFAULT 0,
                send_attempt TEXT);
        """)
        # Serialize schema checks with ALTER TABLE when two app processes start.
        conn.execute("BEGIN IMMEDIATE")
        _prepare_calendar(conn)
        # migrate a reminders table created before a reminder carried a note (none:
        # empty)
        reminder_cols = {r[1] for r in conn.execute("PRAGMA table_info(reminders)")}
        if "note" not in reminder_cols:
            conn.execute("ALTER TABLE reminders ADD COLUMN note TEXT")
        # migrate a drafts table created before the old-drafts sweep marked rows asked
        draft_cols = {r[1] for r in conn.execute("PRAGMA table_info(drafts)")}
        if "asked" not in draft_cols:
            conn.execute("ALTER TABLE drafts ADD COLUMN asked INTEGER DEFAULT 0")
        if "send_attempt" not in draft_cols:
            conn.execute("ALTER TABLE drafts ADD COLUMN send_attempt TEXT")
        _approval_versions(conn, "reminders", reminder_cols, "text,date,time,done,note")
        _approval_versions(
            conn,
            "drafts",
            draft_cols,
            "recipient,subject,body,reply_to,changed,send_attempt",
        )
        # The People tables (person, handles, notes, relations, proposals) live in the
        # same database; their schema is owned by `assistant.people`. The deferred import
        # keeps this module import-light and avoids an import cycle.
        from assistant.people import schema as people_schema

        people_schema.create(conn)


def _prepare_calendar(conn: sqlite3.Connection) -> None:
    """Create or migrate the calendar while holding the initial write lock.

    An existing events table, even an empty one, means setup already ran. The
    first import and ID counter must commit with creation, before the People
    schema's executescript can release the lock. Never infer older rows' origin.
    """
    have = {r[1] for r in conn.execute("PRAGMA table_info(events)")}
    if not have:
        conn.execute("""
            CREATE TABLE events (
                id TEXT PRIMARY KEY, title TEXT, start TEXT, end TEXT, location TEXT,
                participants TEXT, description TEXT, organizer TEXT,
                quotes INTEGER DEFAULT 0, origin TEXT)
        """)
        demo = in_memory() or os.environ.get("ASSISTANT_DEMO_CALENDAR") == "1"
        if demo and CALENDAR_SEED.is_file():
            seed = json.loads(CALENDAR_SEED.read_text())
            conn.executemany(
                f"INSERT INTO events ({EVENT_COLS},origin) VALUES (?,?,?,?,?,?,?,?,'demo')",
                _event_rows(seed),
            )
    else:
        for col in ("origin", "participants", "description", "organizer"):
            if col not in have:
                conn.execute(f"ALTER TABLE events ADD COLUMN {col} TEXT")
        if "quotes" not in have:
            conn.execute("ALTER TABLE events ADD COLUMN quotes INTEGER DEFAULT 0")
    if conn.execute("SELECT 1 FROM event_ids LIMIT 1").fetchone() is None:
        conn.execute(
            "INSERT INTO event_ids (last) VALUES (?)", (_largest_event_id(conn),)
        )


def _largest_event_id(conn: sqlite3.Connection) -> int:
    """The largest numeric event id in the table; 0 when it holds none."""
    (largest,) = conn.execute(
        "SELECT MAX(CAST(id AS INTEGER)) FROM events "
        "WHERE id GLOB '[0-9]*' AND id NOT GLOB '*[^0-9]*'"
    ).fetchone()
    return largest or 0


def new_event_id(conn: sqlite3.Connection) -> str:
    """The id of an event about to be stored with `conn`, inside its transaction: one
    more than the last given out (`event_ids`, kept from when the tables were made)
    and than the largest numeric id in the table, so an id is never given to a second
    event, even after the newest one was deleted. Read and moved on in one statement,
    which holds the database's write lock from before it reads: two adds at once are
    given two ids."""
    (given,) = conn.execute(
        "UPDATE event_ids SET last = MAX(last, ("
        "SELECT COALESCE(MAX(CAST(id AS INTEGER)), 0) FROM events "
        "WHERE id GLOB '[0-9]*' AND id NOT GLOB '*[^0-9]*')) + 1 RETURNING last"
    ).fetchone()
    return str(given)


_db_ready = False


def ensure_ready() -> None:
    """Set up the DB on first tool use (not at import, so importing this
    module stays side-effect-free — e.g. under pytest with no persona assets)."""
    global _db_ready
    if _temporary_db.get() is None and not _db_ready:
        init_db()
        _db_ready = True
