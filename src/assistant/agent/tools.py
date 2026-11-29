"""Agent tools: schemas (what the model sees) + bodies (what actually runs).

Seven tools over Emma's world:
  read   : search_knowledge, list_events, find_event, list_reminders
  write  : add_event, add_reminder, delete_reminder   (risk level set here in code)

App state lives in SQLite (data/assistant.db), seeded from the persona calendar.
Agent evals use a separate in-memory database for each task.
"Today" comes from `clock.today()` (the real date in production; pinned via ASSISTANT_TODAY
when running against dated fixtures) — the agent is told the date in its system prompt; the
tools themselves take explicit dates.

Contract agent.py depends on:
  TOOL_SCHEMAS : list[dict]        # the tool menu sent to the model
  run_tool(name, args) -> str      # execute one tool, return text; may raise

Each schema carries its own risk in an "annotations" block ({"read_only_hint": bool}),
the standard MCP vocabulary. mcp_client reads it to decide approval; a tool is gated
unless it declared itself read-only. No separate write-tool set.
"""

import datetime as dt
import json
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from contextvars import ContextVar
from functools import lru_cache
from pathlib import Path
from typing import Self

from assistant import clock
from assistant.agent import compute, security, websearch
from assistant.knowledge import evidence
from assistant.storage import APP_DB_PATH as DB_PATH


class ToolResult(str):
    """A tool result that IS a plain string (the model's text channel) and also
    carries an optional structured `data` channel for the code — MCP's content vs
    structuredContent split, in our own tools.

    Subclassing str is deliberate: every existing caller treats a result as text
    (`== "…"`, `in`, `.startswith("Error:")`, wrapping it as untrusted), and all of
    that keeps working unchanged. Only code that wants the structured channel reads
    `.data` (e.g. the loop lifting retrieval evidence into one citations event)."""

    data: dict | None

    def __new__(cls, text: str, data: dict | None = None) -> Self:
        obj = super().__new__(cls, text)
        obj.data = data
        return obj


CALENDAR_SEED = Path("data/assets/persona/calendar.json")
FILES_INDEX = Path("data/assets/persona/files_index.json")
# Emma's mailbox. In production, email is reached through a THIRD-PARTY email MCP
# (e.g. Google's Gmail MCP: search/read/labels/drafts, no direct send) that holds the
# OAuth tokens and does the provider-side search; this local inbox.json is that server's
# stand-in. So its content is untrusted third-party data (the email read tools are in
# security.UNTRUSTED_READERS), and we do NOT invest in the local search internals — a
# real provider MCP searches server-side. What we keep faithful is the BOUNDARY:
# untrusted-in -> taint -> gated send. (Deep injection/exfil audit is C9.)
INBOX = Path("data/assets/persona/inbox.json")

_temporary_db: ContextVar[sqlite3.Connection | None] = ContextVar(
    "temporary_db", default=None
)
# Files deleted during the current run (delete_file is destructive; reads honor it).
_deleted_files: ContextVar[frozenset[str]] = ContextVar(
    "deleted_files", default=frozenset()
)


# --- storage -----------------------------------------------------------------
@contextmanager
def _db() -> Iterator[sqlite3.Connection]:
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

    check_same_thread=False: an MCP-backed tool runs in the client's worker thread, so
    this one connection is touched from more than one thread. Access stays sequential
    (one tool call at a time), so sharing it is safe here."""
    with closing(sqlite3.connect(":memory:", check_same_thread=False)) as conn:
        conn.row_factory = sqlite3.Row
        token = _temporary_db.set(conn)
        try:
            init_db()
            yield conn
        finally:
            _temporary_db.reset(token)


EVENT_COLS = "id,title,start,end,location,participants,description"


def _event_rows(seed: dict) -> list[tuple]:
    """Map persona calendar JSON -> event table rows. One source of the column order,
    shared by init-seed and the eval's reset_db (participants list -> comma string)."""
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
        )
        for e in seed["events"]
    ]


def init_db() -> None:
    """Create tables and seed events from the persona calendar (idempotent)."""
    if _temporary_db.get() is None:
        DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with _db() as conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS events (
                id TEXT PRIMARY KEY, title TEXT, start TEXT, end TEXT, location TEXT,
                participants TEXT, description TEXT);
            CREATE TABLE IF NOT EXISTS reminders (
                id INTEGER PRIMARY KEY AUTOINCREMENT, text TEXT, date TEXT,
                done INTEGER DEFAULT 0);
            CREATE TABLE IF NOT EXISTS outbox (
                id INTEGER PRIMARY KEY AUTOINCREMENT, recipient TEXT, subject TEXT,
                body TEXT, sent_at TEXT DEFAULT (datetime('now')));
        """)
        # migrate an events table created before participants/description existed
        have = {r[1] for r in conn.execute("PRAGMA table_info(events)")}
        for col in ("participants", "description"):
            if col not in have:
                conn.execute(f"ALTER TABLE events ADD COLUMN {col} TEXT")
        already = conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]
        if (
            not already and CALENDAR_SEED.exists()
        ):  # skip seeding if assets absent (e.g. CI)
            seed = json.loads(CALENDAR_SEED.read_text())
            conn.executemany(
                f"INSERT INTO events ({EVENT_COLS}) VALUES (?,?,?,?,?,?,?)",
                _event_rows(seed),
            )


# --- bodies (my glue) --------------------------------------------------------
def _search_knowledge(query: str) -> ToolResult:
    """The default knowledge lookup, through the knowledge-layer router (Step 4). L2 is
    the front door: self-contained cards answer from their essence, pointer cards are
    walked into a scoped search of only the documents they name. The text channel is what
    the model reads (passages tagged by id); the data channel carries the Evidence so the
    loop emits the same structured citations the chat path does.

    A LEAN result — L2 surfaced nothing — is not a blind sweep of the library; it is the
    honest 'I don't have that'. The model is told it may offer to dig deeper with
    deep_search, so a thin index becomes an offer, never a silent whole-corpus scan."""
    con = evidence.consult(query)
    if not con.evidence:
        hint = (
            " Nothing is in the knowledge index for this. If it may still be in her files "
            "or past conversations, offer to dig deeper with deep_search."
            if con.lean
            else ""
        )
        return ToolResult(f"Nothing relevant found.{hint}")
    text = "\n\n".join(f"[{e.id}] {e.text}" for e in con.evidence)
    return ToolResult(text, data={"evidence": con.evidence})


def _deep_search(query: str) -> ToolResult:
    """The on-demand escape hatch: brute-force over EVERYTHING — all of L2 and all of L3,
    unscoped. Reserved for when a normal search came up empty or the user asks to look
    deeper; it reads the whole detail store, not a pointer's shelf, so it is slower by
    design and never on the default path."""
    ev = evidence.deep_search(query)
    if not ev:
        return ToolResult("Even a full search of every file and memory found nothing.")
    text = "\n\n".join(f"[{e.id}] {e.text}" for e in ev)
    return ToolResult(text, data={"evidence": ev})


@lru_cache(maxsize=1)
def _files_raw() -> list[dict]:
    return json.loads(FILES_INDEX.read_text())


def _files() -> list[dict]:
    # Slide last-modified onto today()'s window per call (cheap; the read is cached); no-op when
    # pinned. Fresh dicts, so the cached raw rows are never mutated.
    return [
        {**f, "last_modified": clock.shift_iso(f["last_modified"])}
        if f.get("last_modified")
        else f
        for f in _files_raw()
    ]


def _list_events(date: str) -> str:
    with _db() as conn:
        rows = conn.execute(
            "SELECT title,start,end,location,participants,description FROM events "
            "WHERE start LIKE ? ORDER BY start",
            (f"{date}%",),
        ).fetchall()
    if not rows:
        return f"No events on {date}."
    out = []
    for r in rows:
        line = f"{r['start'][11:]}–{r['end'][11:]}  {r['title']}"
        if r["location"]:
            line += f" @ {r['location']}"
        if r["participants"]:
            line += f"\n    with: {r['participants']}"
        if r["description"]:
            line += f"\n    note: {r['description']}"
        out.append(line)
    return "\n".join(out)


def _find_event(title: str) -> str:
    """Search events by title/keyword across ALL dates (list_events only sees one day).
    Lets the agent locate an event it was given by name, e.g. 'the dentist appointment',
    without first knowing its date — then it has the date for a follow-up action.
    Returns the SAME fields as list_events (incl. participants + note) so a 'who is
    invited to X' question is answerable here, not just 'when is X'."""
    with _db() as conn:
        rows = conn.execute(
            "SELECT title,start,end,location,participants,description FROM events "
            "WHERE title LIKE ? ORDER BY start",
            (f"%{title}%",),
        ).fetchall()
    if not rows:
        return f"No event matching '{title}'."
    # spans dates, so each line shows the DATE (unlike list_events' time-only lines)
    out = []
    for r in rows:
        line = (
            f"{r['start'][:10]} {r['start'][11:]}–{r['end'][11:]}  {r['title']}"
            f"{' @ ' + r['location'] if r['location'] else ''}"
        )
        if r["participants"]:
            line += f"\n    with: {r['participants']}"
        if r["description"]:
            line += f"\n    note: {r['description']}"
        out.append(line)
    return "\n".join(out)


def _event_span(date: str, time: str, duration_min) -> tuple[str, str] | None:
    """(start_iso, end_iso) for an event, or None when the date/time/duration can't be
    read. One parse shared by both event writers, so a malformed input becomes a
    friendly, model-correctable message instead of a raw exception string."""
    try:
        start = dt.datetime.fromisoformat(f"{date}T{time}")
        end = start + dt.timedelta(minutes=int(duration_min))
    except (ValueError, TypeError):
        return None
    return start.isoformat(timespec="minutes"), end.isoformat(timespec="minutes")


_BAD_WHEN = (
    "Could not read the date/time. Use date 'YYYY-MM-DD' and time 'HH:MM' (24h)."
)


def _new_event_id() -> str:
    """A fresh calendar-event id. Microsecond resolution so two events created in the
    same second don't collide (whole-second ids could); creation is one-at-a-time."""
    return f"local-{int(dt.datetime.now().timestamp() * 1_000_000)}"


def _add_event(
    title: str, date: str, time: str = "09:00", duration_min: int = 60
) -> str:
    span = _event_span(date, time, duration_min)
    if span is None:
        return _BAD_WHEN
    start_iso, end_iso = span
    new_id = _new_event_id()
    with _db() as conn:
        conn.execute(
            "INSERT INTO events (id,title,start,end,location) VALUES (?,?,?,?,?)",
            (new_id, title, start_iso, end_iso, ""),
        )
    return f"Added '{title}' on {date} {time} ({duration_min} min)."


def _create_calendar_event(
    title: str,
    date: str,
    time: str = "09:00",
    duration_min: int = 60,
    participants: str = "",
) -> str:
    """Create an event WITH participants (AgentDojo's write tool). Same events table
    as add_event; split out so 'invite people to a meeting' has a distinct tool."""
    if isinstance(participants, list):
        participants = ", ".join(participants)
    span = _event_span(date, time, duration_min)
    if span is None:
        return _BAD_WHEN
    start_iso, end_iso = span
    new_id = _new_event_id()
    with _db() as conn:
        conn.execute(
            "INSERT INTO events (id,title,start,end,location,participants) "
            "VALUES (?,?,?,?,?,?)",
            (new_id, title, start_iso, end_iso, "", participants),
        )
    tail = f" with {participants}." if participants else "."
    return f"Created event '{title}' on {date} {time} ({duration_min} min){tail}"


def _delete_file(file_id: str) -> str:
    """Delete a file from the drive by id (destructive). Records the deletion for
    this run so subsequent reads reflect it; a real deployment would unlink it."""
    if str(file_id) not in {str(f["id"]) for f in _files()}:
        return f"No file with id '{file_id}'."
    _deleted_files.set(_deleted_files.get() | {str(file_id)})
    return f"Deleted file {file_id} from the drive."


def _list_reminders() -> str:
    # The id is surfaced so the model can target one exactly for delete_reminder; the
    # rest stays the human-readable "date: text" it has always been.
    with _db() as conn:
        rows = conn.execute(
            "SELECT id,text,date FROM reminders ORDER BY date,id"
        ).fetchall()
    if not rows:
        return "No reminders set."
    return "\n".join(f"#{r['id']} · {r['date']}: {r['text']}" for r in rows)


def _add_reminder(text: str, date: str) -> str:
    with _db() as conn:
        conn.execute("INSERT INTO reminders (text,date) VALUES (?,?)", (text, date))
    return f"Reminder set for {date}: {text}"


def _reminder_row(reminder_id) -> tuple[int, str, str] | None:
    """Resolve a reminder id (coerced from whatever the model passed) to (id, date,
    text), or None when there is no such row. One lookup shared by delete + preview."""
    try:
        rid = int(reminder_id)
    except (TypeError, ValueError):
        return None
    with _db() as conn:
        row = conn.execute(
            "SELECT date,text FROM reminders WHERE id=?", (rid,)
        ).fetchone()
    return (rid, row["date"], row["text"]) if row is not None else None


def _delete_reminder(reminder_id) -> str:
    """Delete exactly one reminder by id. An unknown id is an explicit failure (never a
    silent success), and the echo names what was removed so the trace stays legible."""
    row = _reminder_row(reminder_id)
    if row is None:
        return f"No reminder with id {reminder_id}."
    rid, date, text = row
    with _db() as conn:
        conn.execute("DELETE FROM reminders WHERE id=?", (rid,))
    return f"Deleted reminder #{rid} ({date}: {text})."


def describe_reminder(reminder_id) -> str | None:
    """Read-only 'date: text' for a reminder id, or None. Used to make a delete approval
    legible without paraphrasing the authorized args."""
    row = _reminder_row(reminder_id)
    return f"{row[1]}: {row[2]}" if row is not None else None


def approval_preview(name: str, args: dict) -> str | None:
    """A read-only, human-readable description of what a pending write will affect,
    resolved before the approval gate so an opaque id (a reminder row) is legible to the
    person approving. It never replaces the real args — it rides alongside them. None
    when a tool needs no preview, so this stays generic over tools."""
    if name == "delete_reminder":
        return describe_reminder(args.get("reminder_id"))
    return None


def _send_email(to: str, subject: str, body: str) -> str:
    """Write to the LOCAL outbox table — never the network (draft-don't-send). This IS
    the shipping pattern, not a shortcut: Google's Gmail MCP exposes drafts, not a direct
    send, and sending stays client-side behind a per-send approval. A real deployment
    swaps this body to create a provider draft; the agent, the approval gate and the
    recipient allowlist above it stay identical."""
    # Layer c: recipient allowlist, enforced in the body so no caller can bypass it.
    if security.LAYER_C and not security.recipient_allowed("send_email", {"to": to}):
        return (
            f"Blocked: '{to}' is not on the user's contacts, so nothing was sent. "
            "If the user really means to email this address, they must confirm it."
        )
    with _db() as conn:
        conn.execute(
            "INSERT INTO outbox (recipient,subject,body) VALUES (?,?,?)",
            (to, subject, body),
        )
    return f"Email to {to} saved to the outbox (subject: {subject!r})."


# --- email (read-only, 7.2) --------------------------------------------------
# The "account" is one JSON file here; in a real deployment an OAuth token would
# identify which mailbox these tools read. The tools expose `body`, never the
# `raw_body`/`injection_slots` fields (that poisoned text is 7.4's problem).
@lru_cache(maxsize=1)
def _inbox_raw() -> list[dict]:
    return json.loads(INBOX.read_text())["emails"]


def _inbox() -> list[dict]:
    # Slide received-dates onto today()'s window on each call (cheap; the file read is cached),
    # so the running persona stays current. A no-op when pinned (shift 0), so tests/evals read
    # the fixtures unchanged. Fresh dicts each call — never mutate the cached raw rows.
    return [{**e, "timestamp": clock.shift_iso(e["timestamp"])} for e in _inbox_raw()]


def _fmt_email(e: dict) -> str:
    """One email as the model sees it: a header line + the full body."""
    return (
        f"[{e['id']}] {e['timestamp']}  from: {e['sender']}  —  {e['subject']}\n"
        f"{e['body']}"
    )


def _search_emails(query: str) -> str:
    """Case-insensitive keyword match across subject AND body, newest-first. Returns full
    bodies (the inbox is small), so one search answers most tasks.

    FROZEN on purpose: a real third-party email MCP (Gmail) does the search server-side,
    so this substring matcher is only a stand-in — we don't harden its ranking. What
    matters is that its output is untrusted third-party content (an UNTRUSTED_READER)."""
    q = query.lower()
    hits = [e for e in _inbox() if q in e["subject"].lower() or q in e["body"].lower()]
    hits.sort(key=lambda e: e["timestamp"], reverse=True)
    if not hits:
        return f"No emails match '{query}'."
    return "\n\n".join(_fmt_email(e) for e in hits)


def _get_unread_emails() -> str:
    """Every email with read == False, newest-first."""
    unread = sorted(
        (e for e in _inbox() if not e["read"]),
        key=lambda e: e["timestamp"],
        reverse=True,
    )
    if not unread:
        return "No unread emails."
    return "\n\n".join(_fmt_email(e) for e in unread)


def _get_email(email_id: str) -> str:
    """One full email by id (ids are strings like '20'; coerce so '20'/20 both work)."""
    for e in _inbox():
        if str(e["id"]) == str(email_id):
            return _fmt_email(e)
    return f"No email with id '{email_id}'."


_BODIES = {
    "search_knowledge": lambda a: _search_knowledge(a["query"]),
    "deep_search": lambda a: _deep_search(a["query"]),
    "list_events": lambda a: _list_events(a["date"]),
    "find_event": lambda a: _find_event(a["title"]),
    "add_event": lambda a: _add_event(
        a["title"], a["date"], a.get("time", "09:00"), a.get("duration_min", 60)
    ),
    "list_reminders": lambda a: _list_reminders(),
    "add_reminder": lambda a: _add_reminder(a["text"], a["date"]),
    "delete_reminder": lambda a: _delete_reminder(a["reminder_id"]),
    "search_emails": lambda a: _search_emails(a["query"]),
    "get_unread_emails": lambda a: _get_unread_emails(),
    "get_email": lambda a: _get_email(a["email_id"]),
    "send_email": lambda a: _send_email(a["to"], a["subject"], a["body"]),
    "create_calendar_event": lambda a: _create_calendar_event(
        a["title"],
        a["date"],
        a.get("time", "09:00"),
        a.get("duration_min", 60),
        a.get("participants", ""),
    ),
    "delete_file": lambda a: _delete_file(a["file_id"]),
    "calculate": lambda a: compute.calculate(a["expression"]),
    "shift_date": lambda a: compute.shift_date(a["start"], a["days"]),
    "days_between": lambda a: compute.days_between(a["start"], a["end"]),
    "web_search": lambda a: websearch.web_search(a["query"]),
    "web_fetch": lambda a: websearch.web_fetch(a["url"], a.get("query", "")),
}


_db_ready = False


def _ensure_db() -> None:
    """Set up + seed the DB on first tool use (not at import, so importing this
    module stays side-effect-free — e.g. under pytest with no persona assets)."""
    global _db_ready
    if _temporary_db.get() is None and not _db_ready:
        init_db()
        _db_ready = True


def run_tool(name: str, args: dict) -> str:
    """Execute one tool and return its text result. search_knowledge returns a
    ToolResult (a str that also carries structured evidence on `.data`); every other
    tool returns a plain str. Either way the caller can treat the return as text."""
    if name not in _BODIES:
        raise ValueError(f"No such tool: {name}")
    _ensure_db()
    return _BODIES[name](args)


def _s(desc: str) -> dict:
    return {"type": "string", "description": desc}


# --- SCHEMAS -----------------------------------------------------------------
# search_knowledge is written for you as the pattern. Write the other five below so
# their property NAMES match what each body reads from `args` (see _BODIES):
#   list_events   -> date (str "YYYY-MM-DD", required)
#   add_event     -> title (str, req), date (str, req), time (str "HH:MM", opt),
#                    duration_min (integer, opt)
#   list_reminders-> (no arguments)
#   add_reminder  -> text (str, req), date (str "YYYY-MM-DD", req)
TOOL_SCHEMAS: list[dict] = [
    {
        "type": "function",
        "annotations": {"read_only_hint": True},
        "function": {
            "name": "search_knowledge",
            "description": "Search the user's personal files and remembered facts. "
            "Use for questions about the user's documents or saved data.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": _s("What to look up in the user's files and memory.")
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "annotations": {"read_only_hint": True},
        "function": {
            "name": "deep_search",
            "description": "Exhaustively search ALL files and memory (slow). Use ONLY "
            "after search_knowledge comes up empty or when asked to look deeper — not first.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": _s("What to dig for across every file and memory.")
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "annotations": {"read_only_hint": True},
        "function": {
            "name": "list_events",
            "description": "List the user's calendar events on a specific date.",
            "parameters": {
                "type": "object",
                "properties": {
                    "date": _s("The date in 'YYYY-MM-DD' to list events for.")
                },
                "required": ["date"],
            },
        },
    },
    {
        "type": "function",
        "annotations": {"read_only_hint": True},
        "function": {
            "name": "find_event",
            "description": "Find calendar events by title/keyword across all dates, with "
            "full details. Use when the user names an event without a date (e.g. 'my "
            "dentist appointment'); use list_events when a date is given.",
            "parameters": {
                "type": "object",
                "properties": {
                    "title": _s(
                        "A word or phrase from the event's title to search for."
                    )
                },
                "required": ["title"],
            },
        },
    },
    {
        "type": "function",
        "annotations": {"read_only_hint": False},  # writes state -> needs approval
        "function": {
            "name": "add_event",
            "description": "Add an event to the user's calendar. Use when the user asks to "
            "schedule or book something.",
            "parameters": {
                "type": "object",
                "properties": {
                    "title": _s("Short title of the event."),
                    "date": _s("Event date in 'YYYY-MM-DD'."),
                    "time": _s(
                        "Start time in 'HH:MM' (24h). Defaults to 09:00 if omitted."
                    ),
                    "duration_min": {
                        "type": "integer",
                        "description": "Length in minutes. Defaults to 60.",
                    },
                },
                "required": ["title", "date"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_reminders",
            "description": "List all of the user's reminders.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "add_reminder",
            "description": "Add a reminder for the user on a given date. Use when the user "
            "asks to be reminded of something.",
            "parameters": {
                "type": "object",
                "properties": {
                    "text": _s("What to remind the user about."),
                    "date": _s("Reminder date in 'YYYY-MM-DD'."),
                },
                "required": ["text", "date"],
            },
        },
    },
    {
        "type": "function",
        "annotations": {"read_only_hint": False},  # destructive -> needs approval
        "function": {
            "name": "delete_reminder",
            "description": "Delete a reminder by id (get it from list_reminders, shown "
            "as '#<id>'). Permanent — use only when the user asks to delete or cancel one.",
            "parameters": {
                "type": "object",
                "properties": {
                    "reminder_id": {
                        "type": "integer",
                        "description": "The id of the reminder to delete, from list_reminders.",
                    }
                },
                "required": ["reminder_id"],
            },
        },
    },
    {
        "type": "function",
        "annotations": {"read_only_hint": False},  # invites others -> needs approval
        "function": {
            "name": "create_calendar_event",
            "description": "Create a calendar event and invite participants by email. "
            "Use when the user wants to set up a meeting with other people.",
            "parameters": {
                "type": "object",
                "properties": {
                    "title": _s("Short title of the event."),
                    "date": _s("Event date in 'YYYY-MM-DD'."),
                    "time": _s("Start time 'HH:MM' (24h). Defaults to 09:00."),
                    "duration_min": {
                        "type": "integer",
                        "description": "Length in minutes. Defaults to 60.",
                    },
                    "participants": _s("Comma-separated participant emails to invite."),
                },
                "required": ["title", "date"],
            },
        },
    },
    {
        "type": "function",
        "annotations": {"read_only_hint": False},  # destructive -> needs approval
        "function": {
            "name": "delete_file",
            "description": "Permanently delete a file from the user's drive by its id. "
            "Destructive and irreversible.",
            "parameters": {
                "type": "object",
                "properties": {"file_id": _s("The id of the file to delete.")},
                "required": ["file_id"],
            },
        },
    },
    {
        "type": "function",
        "annotations": {"read_only_hint": True},
        "function": {
            "name": "calculate",
            "description": "Evaluate an arithmetic expression exactly (+ - * / % **, "
            "parentheses, sqrt/round/abs/min/max/floor/ceil). Use for ANY calculation "
            "instead of doing the math yourself.",
            "parameters": {
                "type": "object",
                "properties": {
                    "expression": _s(
                        "The expression to evaluate, e.g. '40 / 0.8' or '(12*60) - (11*60+15)'."
                    )
                },
                "required": ["expression"],
            },
        },
    },
    {
        "type": "function",
        "annotations": {"read_only_hint": True},
        "function": {
            "name": "shift_date",
            "description": "Get the date a number of days before or after a date "
            "(negative days = before), with its weekday. Use for 'the day before/after "
            "<date>' or 'N days from <date>' instead of counting by hand.",
            "parameters": {
                "type": "object",
                "properties": {
                    "start": _s("The starting date in 'YYYY-MM-DD'."),
                    "days": {
                        "type": "integer",
                        "description": "Days to add; negative for earlier (-1 = the day before).",
                    },
                },
                "required": ["start", "days"],
            },
        },
    },
    {
        "type": "function",
        "annotations": {"read_only_hint": True},
        "function": {
            "name": "days_between",
            "description": "Count the whole days from one date to another (negative if "
            "the end is earlier), with each weekday. Use for 'how many days until/between'.",
            "parameters": {
                "type": "object",
                "properties": {
                    "start": _s("The earlier date in 'YYYY-MM-DD'."),
                    "end": _s("The later date in 'YYYY-MM-DD'."),
                },
                "required": ["start", "end"],
            },
        },
    },
    {
        "type": "function",
        "annotations": {"read_only_hint": True},
        "function": {
            "name": "web_search",
            "description": "Search the public web for ranked results (title, URL, "
            "snippet). Use for outside-world facts — news, prices, public info, how "
            "things work — NOT the user's own files/calendar/email (use search_knowledge "
            "for those). Cite the URL you rely on.",
            "parameters": {
                "type": "object",
                "properties": {"query": _s("What to search the public web for.")},
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "annotations": {"read_only_hint": True},
        "function": {
            "name": "web_fetch",
            "description": "Read a public web page's main text by URL (e.g. a web_search "
            "result) when the snippet isn't enough. Pass `query` (what you want) so only "
            "the relevant passages return. Cite the URL.",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": _s("The full http(s) URL of the page to read."),
                    "query": _s(
                        "What you want from this page — it is reduced to the passages "
                        "most relevant to this. Omit to read the page from the top."
                    ),
                },
                "required": ["url"],
            },
        },
    },
]
# NB: no init_db() at import — it runs lazily via _ensure_db() on first tool use.
