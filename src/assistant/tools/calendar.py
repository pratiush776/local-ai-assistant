"""The user's calendar: `list_events`, `find_event`, `add_event`,
`create_calendar_event`."""

import datetime as dt

from assistant.tools import store
from assistant.tools.tool import Failure, Tool


def _list_events(date: str) -> str:
    with store.connect() as conn:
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
    with store.connect() as conn:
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


_BAD_WHEN = (
    "Could not read the date/time. Use date 'YYYY-MM-DD' and time 'HH:MM' (24h)."
)


def _event_span(date: str, time: str, duration_min) -> tuple[str, str]:
    """(start_iso, end_iso) for an event. One parse shared by both event writers, so a
    date/time/duration that can't be read fails with a friendly, model-correctable
    message instead of a raw exception string."""
    try:
        start = dt.datetime.fromisoformat(f"{date}T{time}")
        end = start + dt.timedelta(minutes=int(duration_min))
    except (ValueError, TypeError):
        raise Failure(_BAD_WHEN) from None
    return start.isoformat(timespec="minutes"), end.isoformat(timespec="minutes")


def _new_event_id() -> str:
    """A fresh calendar-event id. Microsecond resolution so two events created in the
    same second don't collide (whole-second ids could); creation is one-at-a-time."""
    return f"local-{int(dt.datetime.now().timestamp() * 1_000_000)}"


def _add_event(
    title: str, date: str, time: str = "09:00", duration_min: int = 60
) -> str:
    start_iso, end_iso = _event_span(date, time, duration_min)
    new_id = _new_event_id()
    with store.connect() as conn:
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
    start_iso, end_iso = _event_span(date, time, duration_min)
    new_id = _new_event_id()
    with store.connect() as conn:
        conn.execute(
            "INSERT INTO events (id,title,start,end,location,participants) "
            "VALUES (?,?,?,?,?,?)",
            (new_id, title, start_iso, end_iso, "", participants),
        )
    tail = f" with {participants}." if participants else "."
    return f"Created event '{title}' on {date} {time} ({duration_min} min){tail}"


list_events = Tool(
    name="list_events",
    description="List the user's calendar events on a specific date.",
    parameters={
        "type": "object",
        "properties": {
            "date": {
                "type": "string",
                "description": "The date in 'YYYY-MM-DD' to list events for.",
            }
        },
        "required": ["date"],
    },
    run=_list_events,
    asks=False,
)

find_event = Tool(
    name="find_event",
    description="Find calendar events by title/keyword across all dates, with "
    "full details. Use when the user names an event without a date (e.g. 'my "
    "dentist appointment'); use list_events when a date is given.",
    parameters={
        "type": "object",
        "properties": {
            "title": {
                "type": "string",
                "description": "A word or phrase from the event's title to search for.",
            }
        },
        "required": ["title"],
    },
    run=_find_event,
    asks=False,
)

add_event = Tool(
    name="add_event",
    description="Add an event to the user's calendar. Use when the user asks to "
    "schedule or book something.",
    parameters={
        "type": "object",
        "properties": {
            "title": {"type": "string", "description": "Short title of the event."},
            "date": {"type": "string", "description": "Event date in 'YYYY-MM-DD'."},
            "time": {
                "type": "string",
                "description": "Start time in 'HH:MM' (24h). Defaults to 09:00 if omitted.",
            },
            "duration_min": {
                "type": "integer",
                "description": "Length in minutes. Defaults to 60.",
            },
        },
        "required": ["title", "date"],
    },
    run=_add_event,
)

# It invites other people, so the addresses it sends to are floored like an email's.
create_calendar_event = Tool(
    name="create_calendar_event",
    description="Create a calendar event and invite participants by email. "
    "Use when the user wants to set up a meeting with other people.",
    parameters={
        "type": "object",
        "properties": {
            "title": {"type": "string", "description": "Short title of the event."},
            "date": {"type": "string", "description": "Event date in 'YYYY-MM-DD'."},
            "time": {
                "type": "string",
                "description": "Start time 'HH:MM' (24h). Defaults to 09:00.",
            },
            "duration_min": {
                "type": "integer",
                "description": "Length in minutes. Defaults to 60.",
            },
            "participants": {
                "type": "string",
                "description": "Comma-separated participant emails to invite.",
            },
        },
        "required": ["title", "date"],
    },
    run=_create_calendar_event,
    recipients=lambda args: str(args.get("participants", "")),
)
