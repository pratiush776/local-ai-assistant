"""The user's calendar: `list_events`, `find_event`, `add_event`, `update_event`,
`delete_event`, `create_calendar_event`.

Every event is named by its id, a short number written '#<id>' in each listing and
result, so a request to move or cancel one says which event it means.
"""

import datetime as dt
import re

from assistant.tools import store, when
from assistant.tools.tool import Failure, Tool, not_shown

SHOWN = 20  # events in one listing; the ones after it are counted on its last line
LONGEST_RANGE = 31  # days one list_events request may cover

_COLUMNS = "id,title,start,end,location,participants,description"
# By start, then by id as a number (#9 before #10).
_ORDER = "ORDER BY start, CAST(id AS INTEGER), id"


# ---------- reading the request ----------


def _whole(value: object) -> int | None:
    """`value` as a whole number, or None: an integer, a float with nothing after the
    point, or a string of digits."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str) and re.fullmatch(r"[0-9]+", value.strip()):
        return int(value)
    return None


def _title(value: object) -> str:
    """An event's title, with the spaces at its ends cut. An empty one is a `Failure`."""
    title = str(value).strip()
    if not title:
        raise Failure("An event needs a title.")
    return title


def _length(value: object) -> dt.timedelta:
    minutes = _whole(value)
    if minutes is None or minutes <= 0:
        raise Failure("The length must be a whole number of minutes above zero.")
    return dt.timedelta(minutes=minutes)


def _at(day: object, time: object) -> dt.datetime:
    """The moment a request's day and time of day name (`when` reads both)."""
    return dt.datetime.combine(
        when.day(day), dt.time.fromisoformat(when.time_of_day(time))
    )


def _new_span(
    date: object, time: object, duration_min: object
) -> tuple[dt.datetime, dt.datetime]:
    """(start, end) of an event a request adds."""
    start = _at(date, time)
    return start, start + _length(duration_min)


def _minutes(length: dt.timedelta) -> int:
    return int(length.total_seconds() // 60)


# ---------- the table ----------


def _span_of(row) -> tuple[dt.datetime, dt.datetime]:
    return (
        dt.datetime.fromisoformat(row["start"]),
        dt.datetime.fromisoformat(row["end"]),
    )


def _stored(event_id: object):
    """The row of the event `event_id` names, or None."""
    number = _whole(event_id)
    if number is None:
        return None
    with store.connect() as conn:
        return conn.execute(
            f"SELECT {_COLUMNS} FROM events WHERE id=?", (str(number),)
        ).fetchone()


def _event(event_id: object):
    """The row of the event `event_id` names; no such event is a `Failure`."""
    row = _stored(event_id)
    if row is None:
        raise Failure(f"No event with id {event_id}.")
    return row


def _insert(
    title: str, start: dt.datetime, end: dt.datetime, participants: str | None
) -> str:
    """Store a new event and give back its id: one more than the largest numeric id in
    the table, '1' in an empty one."""
    with store.connect() as conn:
        (largest,) = conn.execute(
            "SELECT MAX(CAST(id AS INTEGER)) FROM events "
            "WHERE id GLOB '[0-9]*' AND id NOT GLOB '*[^0-9]*'"
        ).fetchone()
        new_id = str((largest or 0) + 1)
        conn.execute(
            "INSERT INTO events (id,title,start,end,location,participants) "
            "VALUES (?,?,?,?,?,?)",
            (
                new_id,
                title,
                start.isoformat(timespec="minutes"),
                end.isoformat(timespec="minutes"),
                "",
                participants,
            ),
        )
    return new_id


# ---------- the listing ----------


def _lines(row) -> str:
    start, end = _span_of(row)
    text = f"#{row['id']} · {start:%H:%M}–{end:%H:%M} · {row['title']}"
    if row["location"]:
        text += f" @ {row['location']}"
    if row["participants"]:
        text += f"\n    with: {row['participants']}"
    if row["description"]:
        text += f"\n    note: {row['description']}"
    return text


def _listing(rows: list, more: str) -> str:
    """The first `SHOWN` of `rows` (already in order), grouped by the day they start: a
    header line per day, then its events; one empty line between days. When rows are
    left out, `not_shown` is the last line."""
    days: dict[dt.date, list[str]] = {}
    for row in rows[:SHOWN]:
        days.setdefault(_span_of(row)[0].date(), []).append(_lines(row))
    text = "\n\n".join(
        "\n".join([when.label(day), *events]) for day, events in days.items()
    )
    if len(rows) > SHOWN:
        text += "\n" + not_shown(len(rows) - SHOWN, more)
    return text


def _participants(row) -> int:
    return sum(1 for p in (row["participants"] or "").split(",") if p.strip())


def _as_it_is(row) -> str:
    """'#12 2024-05-18 (Saturday) 09:00–10:00: Dentist' and how many are invited."""
    text = f"#{row['id']} {when.span(*_span_of(row))}: {row['title']}"
    invited = _participants(row)
    if not invited:
        return text
    return f"{text} (with {invited} participant{'' if invited == 1 else 's'})"


# ---------- the tools' bodies ----------


def _list_events(date: str, until: str | None = None) -> str:
    first = when.day(date)
    last = first if until is None else when.day(until)
    if last < first:
        raise Failure("Give date and until as the first and the last day of a range.")
    if (last - first).days + 1 > LONGEST_RANGE:
        raise Failure(
            f"A range can be {LONGEST_RANGE} days at most. Ask for a shorter one."
        )
    with store.connect() as conn:
        rows = conn.execute(
            f"SELECT {_COLUMNS} FROM events "
            f"WHERE substr(start, 1, 10) BETWEEN ? AND ? {_ORDER}",
            (first.isoformat(), last.isoformat()),
        ).fetchall()
    if rows:
        return _listing(rows, "give a shorter range")
    if last == first:
        return f"No events on {when.label(first)}."
    return f"No events from {first} to {last}."


def _find_event(title: str) -> str:
    """Events whose title holds `title`, on any date, with the same lines as
    `list_events` (who is invited and the note too), so a question about a named event
    is answered here. An address query also finds the meetings that person is a
    participant of (which a title search never sees), so once People resolves someone to
    an address, searching for it finds their events."""
    with store.connect() as conn:
        rows = conn.execute(
            f"SELECT {_COLUMNS} FROM events WHERE title LIKE ? {_ORDER}",
            (f"%{title}%",),
        ).fetchall()
    rows = list(rows)
    if "@" in title:
        seen = {r["id"] for r in rows}
        rows += [r for r in events_with_participant(title) if r["id"] not in seen]
        rows.sort(
            key=lambda r: (
                r["start"],
                int(r["id"]) if str(r["id"]).isdigit() else 0,
                str(r["id"]),
            )
        )
    if not rows:
        return f"No event matching '{title}'."
    text = _listing(rows, "use a more exact word")
    if len(rows) > 1:
        text += (
            f"\n{len(rows)} events match. If it is not clear which one the user "
            "means, ask."
        )
    return text


def events_with_participant(address: str) -> list:
    """Events `address` is a participant of, in calendar order. People resolves a saved
    person to this address, then this finds their meetings; `find_event` reads only the
    title, so a participant search needs its own path."""
    key = address.strip().lower()
    with store.connect() as conn:
        rows = conn.execute(f"SELECT {_COLUMNS} FROM events {_ORDER}").fetchall()
    return [
        r
        for r in rows
        if key
        in {
            p.strip().lower() for p in (r["participants"] or "").split(",") if p.strip()
        }
    ]


def _add_event(
    title: str, date: str, time: str = "09:00", duration_min: int = 60
) -> str:
    title = _title(title)
    start, end = _new_span(date, time, duration_min)
    new_id = _insert(title, start, end, None)
    return (
        f"Added #{new_id} '{title}' on {when.span(start, end)} "
        f"({_minutes(end - start)} min)."
    )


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
    title = _title(title)
    start, end = _new_span(date, time, duration_min)
    new_id = _insert(title, start, end, participants)
    tail = f" with {participants}." if participants else "."
    return (
        f"Created #{new_id} '{title}' on {when.span(start, end)} "
        f"({_minutes(end - start)} min){tail}"
    )


def _planned_change(
    event_id: int,
    title: str | None = None,
    date: str | None = None,
    time: str | None = None,
    duration_min: int | None = None,
):
    """What an update_event request makes of its event: (row, start, end, title, what
    changed). A request that can not be carried out, or that changes nothing, is a
    `Failure`. A day alone keeps the time and length; a time alone keeps the day and
    length."""
    row = _event(event_id)
    if title is None and date is None and time is None and duration_min is None:
        raise Failure(
            "Nothing to change: give a new date, time, duration_min or title."
        )
    old_start, old_end = _span_of(row)
    old_length = old_end - old_start
    day = old_start.date() if date is None else when.day(date)
    at = (
        old_start.time()
        if time is None
        else dt.time.fromisoformat(when.time_of_day(time))
    )
    length = old_length if duration_min is None else _length(duration_min)
    new_title = row["title"] if title is None else _title(title)

    changes = []
    if day != old_start.date():
        changes.append(f"day {old_start.date()} → {day}")
    if at != old_start.time():
        changes.append(f"time {old_start:%H:%M} → {at:%H:%M}")
    if length != old_length:
        changes.append(f"length {_minutes(old_length)} → {_minutes(length)} min")
    if new_title != row["title"]:
        changes.append("title changed")
    if not changes:
        raise Failure(
            f"Event #{row['id']} is already {when.span(old_start, old_end)}: "
            f"{row['title']}"
        )
    start = dt.datetime.combine(day, at)
    return row, start, start + length, new_title, changes


def _update_event(
    event_id: int,
    title: str | None = None,
    date: str | None = None,
    time: str | None = None,
    duration_min: int | None = None,
) -> str:
    row, start, end, new_title, changes = _planned_change(
        event_id, title, date, time, duration_min
    )
    with store.connect() as conn:
        conn.execute(
            "UPDATE events SET title=?, start=?, end=? WHERE id=?",
            (
                new_title,
                start.isoformat(timespec="minutes"),
                end.isoformat(timespec="minutes"),
                row["id"],
            ),
        )
    return (
        f"Event #{row['id']} changed ({', '.join(changes)}). "
        f"It is now {when.span(start, end)}: {new_title}"
    )


def _delete_event(event_id: int) -> str:
    row = _event(event_id)
    with store.connect() as conn:
        conn.execute("DELETE FROM events WHERE id=?", (row["id"],))
    return f"Deleted event #{row['id']} ({when.span(*_span_of(row))}: {row['title']})."


# ---------- before anybody is asked ----------


def _check_new(
    title: str,
    date: str,
    time: str = "09:00",
    duration_min: int = 60,
    participants: str = "",
) -> None:
    _title(title)
    _new_span(date, time, duration_min)


def _check_change(**request) -> None:
    _planned_change(**request)


def _check_event(event_id: int) -> None:
    _event(event_id)


def _new_preview(args: dict) -> str | None:
    """The span a request to add an event works out to (its weekday and end), or None
    when its day, time or length can not be read."""
    try:
        start, end = _new_span(
            args.get("date"), args.get("time", "09:00"), args.get("duration_min", 60)
        )
    except Failure:
        return None
    return when.span(start, end)


def _event_preview(args: dict) -> str | None:
    """The event a request to change or cancel names, as it is now, or None when there
    is no such event."""
    row = _stored(args.get("event_id"))
    return _as_it_is(row) if row is not None else None


# ---------- the menu ----------

_EVENT_ID = {
    "type": "integer",
    "description": "Its id: the number after '#' in list_events or find_event.",
}

# "(appointments, meetings)" is measured: asked "How many appointments do I have today?"
# the model took `list_reminders` first in 20 of 40 tries once that tool had a `date`
# too, and `list_events` in 30 of 30 with these two words here.
list_events = Tool(
    name="list_events",
    description="List the user's calendar events (appointments, meetings) on a day, "
    "or on each day from date to until.",
    parameters={
        "type": "object",
        "properties": {
            "date": {"type": "string", "description": "'YYYY-MM-DD'"},
            "until": {"type": "string", "description": "Last day of a range."},
        },
        "required": ["date"],
    },
    run=_list_events,
    asks=False,
)

find_event = Tool(
    name="find_event",
    description="Find calendar events by a word from their title, or by a participant's "
    "email address, whatever their date. Use when the user names an event without its "
    "date, or asks what is coming up with a person (by their address).",
    parameters={
        "type": "object",
        "properties": {
            "title": {
                "type": "string",
                "description": "A word from the title, or a participant's email address.",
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
    preview=_new_preview,
    check=_check_new,
)

# Destroys: the event's old day, time or title is gone once it is changed.
update_event = Tool(
    name="update_event",
    description="Move or change a calendar event: its day, time, length or title. "
    "Give only what changes.",
    parameters={
        "type": "object",
        "properties": {
            "event_id": _EVENT_ID,
            "title": {"type": "string", "description": "New title."},
            "date": {"type": "string", "description": "New day, 'YYYY-MM-DD'."},
            "time": {"type": "string", "description": "New start, 'HH:MM' (24h)."},
            "duration_min": {
                "type": "integer",
                "description": "New length in minutes.",
            },
        },
        "required": ["event_id"],
    },
    run=_update_event,
    destroys=True,
    preview=_event_preview,
    check=_check_change,
)

delete_event = Tool(
    name="delete_event",
    description="Cancel a calendar event for good. Only when the user asks to cancel "
    "or delete it.",
    parameters={
        "type": "object",
        "properties": {"event_id": _EVENT_ID},
        "required": ["event_id"],
    },
    run=_delete_event,
    destroys=True,
    preview=_event_preview,
    check=_check_event,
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
    preview=_new_preview,
    check=_check_new,
)
