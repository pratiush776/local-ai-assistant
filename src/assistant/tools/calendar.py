"""The user's calendar: `list_events`, `find_event`, `add_event`, `update_event`,
`delete_event`, `create_calendar_event`.

Every event is named by its id, a short number written '#<id>' in each listing and
result outside a chat turn, so a request to move or cancel one says which event it
means. An id is never given to a second event (`store.new_event_id`).

Calendar is an app the island holds (`assistant.calendar_view`). In a chat turn a list
that `list_events` finds, an empty one too, is shown to the person (its result's
``shown``) and the model is told only how many; `update_event` and `delete_event` take a row's number as well as
an id: a number of the list the model's reply was written from (`snapshot.number`),
however the list changed since, so the question and the yes name that event (the
card's ``refs``). Every change says which event it changed (its result's ``changed``),
and in a chat turn names its event by its title, not its id, and brings the fact line
code writes for the model once the user said yes (`calendar_view.said`).

An invitation someone else wrote, and an event Splash wrote in a turn that had read
someone else's text (`tool.read_outside`, kept as the event's ``quotes``), is others'
text (`calendar_view.written_by_others`): a result that names one holds text written by
others (`ToolResult.outside_text`: recorded untrusted and fenced, as an email's), its
listing names who invited and marks the inviter's note line by line as their words. A
result of the user's own events alone is neither.
"""

import datetime as dt
import re

from assistant import app_view, calendar_view
from assistant.agent import snapshot
from assistant.app_view import Ref
from assistant.calendar_view import written_by_others
from assistant.tools import store, when
from assistant.tools.tool import (
    Card,
    Failure,
    Row,
    Tool,
    ToolResult,
    not_shown,
    read_outside,
    turn,
)

SHOWN = 20  # events in one listing; the ones after it are counted on its last line
LONGEST_RANGE = 31  # days one list_events request may cover
NOT_A_NUMBER = "number is a whole number, such as 2."
NOT_NAMED = (
    "Say which event: its number in the list on the screen (number), or its id "
    "(event_id)."
)
GONE = "Event {n} is no longer there."

_COLUMNS = "id,title,start,end,location,participants,description,organizer,quotes"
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


def _named(event_id: object, number: object):
    """The row of the event a request names: by its number in the list its reply was
    written from when it gives one (`snapshot.number`; the number wins over an id),
    read by that event's id, else by its id. Naming none, or one that is not there, is
    a `Failure`; a numbered event that is gone since is said so (`GONE`)."""
    if number is not None:
        n = _whole(number)
        if n is None:
            raise Failure(NOT_A_NUMBER)
        ref = snapshot.number(n, calendar_view.KIND)
        with store.connect() as conn:
            row = conn.execute(
                f"SELECT {_COLUMNS} FROM events WHERE id=?", (ref.id,)
            ).fetchone()
        if row is None:
            raise Failure(GONE.format(n=n))
        return row
    if event_id is None:
        raise Failure(NOT_NAMED)
    return _event(event_id)


def _insert(
    title: str, start: dt.datetime, end: dt.datetime, participants: str | None
) -> str:
    """Store a new event and give back its id, one no event had before
    (`store.new_event_id`): '1' in a calendar that never had one. Written in a turn
    that had read someone else's text (`read_outside`), its words may be theirs: it is
    kept as others' text (``quotes``)."""
    with store.connect() as conn:
        new_id = store.new_event_id(conn)
        conn.execute(
            "INSERT INTO events (id,title,start,end,location,participants,quotes,origin) "
            "VALUES (?,?,?,?,?,?,?,'local')",
            (
                new_id,
                title,
                start.isoformat(timespec="minutes"),
                end.isoformat(timespec="minutes"),
                "",
                participants,
                int(read_outside()),
            ),
        )
    return new_id


# ---------- the listing ----------


def _lines(row) -> str:
    """An event's lines in a listing: an invitation's also say who invited, and a note
    that is others' text (`written_by_others`) is marked line by line as their words
    (`app_view.quoted`)."""
    start, end = _span_of(row)
    text = f"#{row['id']} · {start:%H:%M}–{end:%H:%M} · {row['title']}"
    if row["location"]:
        text += f" @ {row['location']}"
    if row["organizer"]:
        text += f"\n    {calendar_view.INVITED_BY.format(organizer=row['organizer'])}"
    if row["participants"]:
        text += f"\n    with: {row['participants']}"
    if row["description"] and written_by_others(row):
        quoted = app_view.quoted(row["description"])
        text += "\n    note:" + "".join(f"\n    {line}" for line in quoted.split("\n"))
    elif row["description"]:
        text += f"\n    note: {row['description']}"
    return text


def _listing(rows: list, more: str) -> ToolResult:
    """The first `SHOWN` of `rows` (already in order), grouped by the day they start: a
    header line per day, then its events; one empty line between days. When rows are
    left out, `not_shown` is the last line. It holds text written by others when one of
    the events it shows is (`written_by_others`)."""
    days: dict[dt.date, list[str]] = {}
    for row in rows[:SHOWN]:
        days.setdefault(_span_of(row)[0].date(), []).append(_lines(row))
    text = "\n\n".join(
        "\n".join([when.label(day), *events]) for day, events in days.items()
    )
    if len(rows) > SHOWN:
        text += "\n" + not_shown(len(rows) - SHOWN, more)
    return ToolResult(
        text, outside_text=any(written_by_others(row) for row in rows[:SHOWN])
    )


# ---------- the tools' bodies ----------


def _ref(event_id: object) -> Ref:
    return Ref(calendar_view.KIND, str(event_id))


def overlapping_spans(
    start: dt.datetime, end: dt.datetime
) -> list[tuple[dt.datetime, dt.datetime]]:
    """All calendar spans overlapping [start, end), including earlier start days."""
    with store.connect() as conn:
        rows = conn.execute(
            "SELECT start, end FROM events "
            "WHERE datetime(start) < datetime(?) AND datetime(end) > datetime(?) "
            "ORDER BY start, end",
            (end.isoformat(), start.isoformat()),
        ).fetchall()
    return [_span_of(row) for row in rows]


def _list_events(date: str, until: str | None = None) -> str | ToolResult:
    """The events asked for: in a chat turn, shown to the person, the model told only
    how many, with the turn's one-line answer (`calendar_view.receipt`); else as
    lines for the model (`_listing`). Either holds text written by others when an
    invitation is among them. None found, the model is told so, and in a chat turn the
    list is shown empty."""
    first = when.day(date)
    last = first if until is None else when.day(until)
    if last < first:
        raise Failure("Give date and until as the first and the last day of a range.")
    if (last - first).days + 1 > LONGEST_RANGE:
        raise Failure(
            f"A range can be {LONGEST_RANGE} days at most. Ask for a shorter one."
        )
    if last == first:
        none = f"No events on {when.label(first)}."
    else:
        none = f"No events from {first} to {last}."
    if turn() is not None:
        return calendar_view.receipt(date, until, none=none)
    with store.connect() as conn:
        rows = conn.execute(
            f"SELECT {_COLUMNS} FROM events "
            f"WHERE substr(start, 1, 10) BETWEEN ? AND ? {_ORDER}",
            (first.isoformat(), last.isoformat()),
        ).fetchall()
    if rows:
        return _listing(rows, "give a shorter range")
    return none


def _find_event(title: str) -> str | ToolResult:
    """Events whose title holds `title`, on any date, with the same lines as
    `list_events` (who is invited and the note too), so a question about a named event
    is answered here; holding text written by others when one of them is (`_listing`).
    An address query also finds the meetings that person is a participant of (which a
    title search never sees), so once People resolves someone to an address, searching
    for it finds their events."""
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
    listed = _listing(rows, "use a more exact word")
    if len(rows) == 1:
        return listed
    return ToolResult(
        f"{listed}\n{len(rows)} events match. If it is not clear which one the user "
        "means, ask.",
        outside_text=listed.outside_text,
    )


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
) -> str | ToolResult:
    """Add it; the result names the new event (`changed`), said in a chat turn as
    `calendar_view.said` says it."""
    title = _title(title)
    start, end = _new_span(date, time, duration_min)
    new_id = _insert(title, start, end, None)
    others = written_by_others(_event(new_id))
    changed = [_ref(new_id)]
    if turn() is not None:
        return calendar_view.said(
            calendar_view.ADDED,
            title,
            changed,
            others=others,
            when=when.span_in_words(start, end),
            stored=when.span(start, end),
        )
    return ToolResult(
        f"Added #{new_id} '{title}' on {when.span(start, end)} "
        f"({_minutes(end - start)} min).",
        data={"changed": changed},
        outside_text=others,
    )


def _create_calendar_event(
    title: str,
    date: str,
    time: str = "09:00",
    duration_min: int = 60,
    participants: str = "",
) -> str | ToolResult:
    """Create an event WITH participants (AgentDojo's write tool). Same events table
    as add_event; split out so 'invite people to a meeting' has a distinct tool. The
    result names the new event (`changed`), said in a chat turn as `calendar_view.said`
    says it."""
    if isinstance(participants, list):
        participants = ", ".join(participants)
    title = _title(title)
    start, end = _new_span(date, time, duration_min)
    new_id = _insert(title, start, end, participants)
    others = written_by_others(_event(new_id))
    changed = [_ref(new_id)]
    if turn() is not None:
        return calendar_view.said(
            calendar_view.INVITED if participants else calendar_view.ADDED,
            title,
            changed,
            others=others,
            when=when.span_in_words(start, end),
            stored=when.span(start, end),
            participants=participants,
        )
    tail = f" with {participants}." if participants else "."
    return ToolResult(
        f"Created #{new_id} '{title}' on {when.span(start, end)} "
        f"({_minutes(end - start)} min){tail}",
        data={"changed": changed},
        outside_text=others,
    )


def _planned_change(
    event_id: int | None = None,
    title: str | None = None,
    date: str | None = None,
    time: str | None = None,
    duration_min: int | None = None,
    number: int | None = None,
):
    """What an update_event request makes of its event (`_named`): (row, start, end,
    title, what changed). A request that can not be carried out, or that changes
    nothing, is a `Failure` (naming the event's title only when it is the user's own:
    the model reads it unfenced). A day alone keeps the time and length; a time alone
    keeps the day and length."""
    row = _named(event_id, number)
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
        already = f"Event #{row['id']} is already {when.span(old_start, old_end)}"
        if written_by_others(row):
            raise Failure(already)
        raise Failure(f"{already}: {row['title']}")
    start = dt.datetime.combine(day, at)
    return row, start, start + length, new_title, changes


def _update_event(
    event_id: int | None = None,
    title: str | None = None,
    date: str | None = None,
    time: str | None = None,
    duration_min: int | None = None,
    number: int | None = None,
) -> str | ToolResult:
    """Change it; the result names the event (`changed`), said in a chat turn as
    `calendar_view.said` says it. A new title written in a turn that had read someone
    else's text (`read_outside`) may be theirs: the event is then kept as others' text
    (``quotes``), and stays so; who invited is never changed."""
    row, start, end, new_title, changes = _planned_change(
        event_id, title, date, time, duration_min, number
    )
    quotes = row["quotes"] or (new_title != row["title"] and read_outside())
    with store.connect() as conn:
        conn.execute(
            "UPDATE events SET title=?, start=?, end=?, quotes=? WHERE id=?",
            (
                new_title,
                start.isoformat(timespec="minutes"),
                end.isoformat(timespec="minutes"),
                int(bool(quotes)),
                row["id"],
            ),
        )
    others = written_by_others(_event(row["id"]))
    changed = [_ref(row["id"])]
    if turn() is not None:
        return calendar_view.said(
            calendar_view.CHANGED,
            new_title,
            changed,
            others=others,
            number=None if number is None else _whole(number),
            changes=", ".join(changes),
            when=when.span_in_words(start, end),
        )
    return ToolResult(
        f"Event #{row['id']} changed ({', '.join(changes)}). "
        f"It is now {when.span(start, end)}: {new_title}",
        data={"changed": changed},
        outside_text=others,
    )


def _delete_event(
    event_id: int | None = None, number: int | None = None
) -> str | ToolResult:
    """Delete exactly one event (`_named`); the result names it (`changed`), said in a
    chat turn as `calendar_view.said` says it."""
    row = _named(event_id, number)
    with store.connect() as conn:
        conn.execute("DELETE FROM events WHERE id=?", (row["id"],))
    others = written_by_others(row)
    changed = [_ref(row["id"])]
    if turn() is not None:
        return calendar_view.said(
            calendar_view.DELETED,
            row["title"],
            changed,
            others=others,
            number=None if number is None else _whole(number),
        )
    return ToolResult(
        f"Deleted event #{row['id']} ({when.span(*_span_of(row))}: {row['title']}).",
        data={"changed": changed},
        outside_text=others,
    )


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


def _check_event(event_id: int | None = None, number: int | None = None) -> None:
    _named(event_id, number)


def _new_event(args: dict) -> tuple[str, dt.datetime, dt.datetime]:
    """(title, start, end) of the event a request to add one makes, with the tools'
    own defaults for a time and a length not given."""
    title = _title(args.get("title"))
    start, end = _new_span(
        args.get("date"), args.get("time", "09:00"), args.get("duration_min", 60)
    )
    return title, start, end


def _card_add(args: dict) -> Card:
    """The question before an event is added: the event as it will be saved."""
    title, start, end = _new_event(args)
    return Card(
        kind="event",
        title="Add this event?",
        action="Add event",
        rows=(Row("Event", title), Row("When", when.span_in_words(start, end))),
        note=None,
        done="Event added",
        not_done="Not added",
        failed="Couldn't add the event",
    )


def _card_invite(args: dict) -> Card:
    """The question before an event is added and its invitations sent: the event as it
    will be saved and each address invited, one to a line."""
    title, start, end = _new_event(args)
    participants = args.get("participants", "")
    if isinstance(participants, list):
        participants = ", ".join(participants)
    invited = [p.strip() for p in str(participants).split(",") if p.strip()]
    rows = [Row("Event", title), Row("When", when.span_in_words(start, end))]
    if invited:
        rows.append(Row("Invite", "\n".join(invited)))
    return Card(
        kind="event",
        title="Add this event and send invitations?",
        action="Add and invite",
        rows=tuple(rows),
        note="The invitations go out by email when you say yes.",
        done="Event added, invitations sent",
        not_done="Not added",
        failed="Couldn't add the event",
    )


def _card_update(args: dict) -> Card:
    """The question before an event is changed: the event as it will be, each value
    that changes with what it is now; a yes acts on that event (`refs`)."""
    row, start, end, title, _ = _planned_change(
        args.get("event_id"),
        args.get("title"),
        args.get("date"),
        args.get("time"),
        args.get("duration_min"),
        args.get("number"),
    )
    span_now = when.span_in_words(start, end)
    span_was = when.span_in_words(*_span_of(row))
    return Card(
        kind="event",
        title="Change this event?",
        action="Change event",
        rows=(
            Row("Event", title, row["title"] if title != row["title"] else None),
            Row("When", span_now, span_was if span_now != span_was else None),
        ),
        note=None,
        done="Event changed",
        not_done="Not changed",
        failed="Couldn't change the event",
        refs=(_ref(row["id"]),),
    )


def _card_delete(args: dict) -> Card:
    """The question before an event is cancelled: the event as it is now; a yes acts on
    that event (`refs`)."""
    row = _named(args.get("event_id"), args.get("number"))
    return Card(
        kind="event",
        title="Delete this event?",
        action="Delete event",
        rows=(
            Row("Event", row["title"]),
            Row("When", when.span_in_words(*_span_of(row))),
        ),
        note="This can't be undone.",
        done="Event deleted",
        not_done="Not deleted",
        failed="Couldn't delete the event",
        refs=(_ref(row["id"]),),
    )


# ---------- the menu ----------

_EVENT_ID = {
    "type": "integer",
    "description": "Its id: the number after '#' where a result gives one "
    "(find_event). For an event in the list on the screen, give number instead.",
}
_NUMBER = {
    "type": "integer",
    "description": "The event's number in the list on the screen.",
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
    card=_card_add,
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
            "number": _NUMBER,
        },
        "required": [],
    },
    run=_update_event,
    destroys=True,
    card=_card_update,
    check=_check_change,
)

delete_event = Tool(
    name="delete_event",
    description="Cancel a calendar event for good. Only when the user asks to cancel "
    "or delete it.",
    parameters={
        "type": "object",
        "properties": {"event_id": _EVENT_ID, "number": _NUMBER},
        "required": [],
    },
    run=_delete_event,
    destroys=True,
    card=_card_delete,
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
    card=_card_invite,
    check=_check_new,
)
