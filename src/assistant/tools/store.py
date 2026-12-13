"""The tools' own tables: events (and the last event id given out, `new_event_id`),
reminders, the drafts — and the People tables, whose
schema is owned by `assistant.people` and created here so one database holds them all.

They live in the application database (data/assistant.db), with the events seeded from
the persona calendar. Agent evals give each task a fresh in-memory database instead
(`temporary_database`). The tables are made on the first tool call (`ensure_ready`),
not at import, so importing a tool has no side effect.
"""

import json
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
    shared by init-seed and the eval's reset_db (participants list -> comma string; an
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


def init_db() -> None:
    """Create tables and seed events from the persona calendar (idempotent)."""
    if _temporary_db.get() is None:
        DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with connect() as conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS events (
                id TEXT PRIMARY KEY, title TEXT, start TEXT, end TEXT, location TEXT,
                participants TEXT, description TEXT, organizer TEXT,
                quotes INTEGER DEFAULT 0);
            CREATE TABLE IF NOT EXISTS reminders (
                id INTEGER PRIMARY KEY AUTOINCREMENT, text TEXT, date TEXT, time TEXT,
                done INTEGER DEFAULT 0, note TEXT);
            CREATE TABLE IF NOT EXISTS event_ids (last INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS drafts (
                id INTEGER PRIMARY KEY AUTOINCREMENT, recipient TEXT, subject TEXT,
                body TEXT, reply_to TEXT, changed TEXT, asked INTEGER DEFAULT 0);
        """)
        # migrate an events table created before participants/description existed, and
        # before an event said who invited (organizer) or that Splash wrote it after
        # reading someone else's text (quotes): its events are the user's own
        have = {r[1] for r in conn.execute("PRAGMA table_info(events)")}
        for col in ("participants", "description", "organizer"):
            if col not in have:
                conn.execute(f"ALTER TABLE events ADD COLUMN {col} TEXT")
        if "quotes" not in have:
            conn.execute("ALTER TABLE events ADD COLUMN quotes INTEGER DEFAULT 0")
        # migrate a reminders table created before a reminder carried a note (none:
        # empty)
        reminder_cols = {r[1] for r in conn.execute("PRAGMA table_info(reminders)")}
        if "note" not in reminder_cols:
            conn.execute("ALTER TABLE reminders ADD COLUMN note TEXT")
        # migrate a drafts table created before the old-drafts sweep marked rows asked
        draft_cols = {r[1] for r in conn.execute("PRAGMA table_info(drafts)")}
        if "asked" not in draft_cols:
            conn.execute("ALTER TABLE drafts ADD COLUMN asked INTEGER DEFAULT 0")
        # The People tables (person, handles, notes, relations, proposals) live in the
        # same database; their schema is owned by `assistant.people`. The deferred import
        # keeps this module import-light and avoids an import cycle.
        from assistant.people import schema as people_schema

        people_schema.create(conn)
        already = conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]
        if (
            not already and CALENDAR_SEED.exists()
        ):  # skip seeding if assets absent (e.g. CI)
            seed = json.loads(CALENDAR_SEED.read_text())
            conn.executemany(
                f"INSERT INTO events ({EVENT_COLS}) VALUES (?,?,?,?,?,?,?,?)",
                _event_rows(seed),
            )
        # the last event id given out starts at the largest the calendar holds
        if conn.execute("SELECT COUNT(*) FROM event_ids").fetchone()[0] == 0:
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
    """Set up + seed the DB on first tool use (not at import, so importing this
    module stays side-effect-free — e.g. under pytest with no persona assets)."""
    global _db_ready
    if _temporary_db.get() is None and not _db_ready:
        init_db()
        _db_ready = True
