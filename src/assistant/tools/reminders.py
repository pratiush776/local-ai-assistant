"""The user's reminders: `list_reminders`, `add_reminder`, `update_reminder`,
`delete_reminder`.

A reminder is a text, a day ('YYYY-MM-DD'), an optional time of day ('HH:MM'), an
optional note (its extra details; none is stored empty) and whether it is done. A note
is stored as the request gives it, not marked as written after text by others was read.
Every value a request gives is read the way `when` reads days and times, and the same
reading is the tools' `check`, so a request that can not be carried
out is refused before the user is asked to approve it. A reminder some minutes from now
(`add_reminder_from_now`) is turned into the `add_reminder` at that day and time once,
when the request is received (its `settle`), so the card shows and the yes saves the
same moment. A change aimed at no stored reminder while an `add_reminder` waits on its
card is settled the same way, into the `add_reminder` that corrects that card.

Reminders is an app the island holds (`assistant.reminders_view`). In a chat turn a
list that `list_reminders` finds, an empty one too, is shown to the person (its
result's ``shown``) and the model is told only how many; `update_reminder` and `delete_reminder` take a row's
number as well as an id: a number of the list the model's reply was written from
(`snapshot.number`; Clock's rows are reminders too), however the list changed since,
so the question and the yes name that reminder (the card's ``refs``). Every change
says which reminder it changed (its result's ``changed``), and in a chat turn names
its reminder by its text, not its id, and brings the fact line code writes for the
model once the user said yes (`reminders_view.said`).
"""

import re
import sqlite3
from datetime import date as Day
from datetime import timedelta
from typing import NoReturn

from assistant import clock, reminders_view
from assistant.agent import snapshot
from assistant.app_view import one_line
from assistant.tools import approval_guard, store, when, which
from assistant.tools.tool import (
    Card,
    Failure,
    Row,
    Tool,
    ToolResult,
    listing,
    turn,
)

SHOWN = 20  # the longest list given back whole
NOT_A_RANGE = "Give date and until as the first and the last day of a range."
NOT_A_NUMBER = "A reminder's number is a whole number, such as 2."
NOT_NAMED = (
    "Say which reminder: words of its text, or its number in the list on the screen."
)
NOT_MINUTES = "The minutes from now must be a whole number above zero."
TOO_FAR = "That is too far ahead."
NOT_SETTLED = (
    "Error: a reminder some minutes from now was not turned into one at a date and "
    "time when the request was received."
)
GONE = "Reminder {n} is no longer there."
NOTES = "Notes"  # a reminder's note, as the page and a question call it


def _when(day: str, time: str | None) -> str:
    """The stored day and time as the tools write them: '2024-05-16 (Thursday) at 17:00'."""
    return when.label(Day.fromisoformat(day), time)


def _in_words(day: str, time: str | None) -> str:
    """The stored day and time as the user reads them: 'Thursday, May 16 at 5:00 PM'."""
    return when.in_words(Day.fromisoformat(day), time)


def _when_row(day: str, time: str | None, was: str | None = None) -> Row:
    """The row of a card that says when the reminder is (`was`: when it was before)."""
    said = when.spoken(Day.fromisoformat(day), time)
    return Row("When", _in_words(day, time), was, said=said)


def _text(value: object) -> str:
    """A reminder's text, on one line. An empty one is a `Failure`."""
    text = one_line(str(value))
    if not text:
        raise Failure("A reminder needs a text.")
    return text


def _time(value: object) -> str | None:
    """A time of day as stored: 'HH:MM', or None for an empty value (no time)."""
    if str(value).strip() == "":
        return None
    return when.time_of_day(value)


def _note(value: object) -> str | None:
    """A note as stored: its spaces at its ends cut; None for an empty one (none)."""
    note = str(value).strip()
    return note or None


def _row(reminder_id) -> sqlite3.Row | None:
    """The reminder `reminder_id` names (coerced from whatever the model passed), or
    None when there is no such row."""
    try:
        rid = int(reminder_id)
    except (TypeError, ValueError):
        return None
    with store.connect() as conn:
        return conn.execute(
            "SELECT id,text,date,time,done,note,approval_version FROM reminders WHERE id=?",
            (rid,),
        ).fetchone()


def _existing(reminder_id) -> sqlite3.Row:
    """The reminder `reminder_id` names. An id that is no reminder is a `Failure`."""
    row = _row(reminder_id)
    if row is None:
        raise Failure(f"No reminder with id {reminder_id}.")
    return row


def _named(reminder_id, number) -> sqlite3.Row:
    """The reminder a request names: by its number in the list its reply was written
    from when it gives one (`snapshot.number`; the number wins over an id), else by its
    id. Naming none, or one that is not there, is a `Failure`; a numbered reminder that
    is gone since is said so (`GONE`)."""
    if number is not None:
        n = _whole(number)
        if n is None:
            raise Failure(NOT_A_NUMBER)
        ref = snapshot.number(n, reminders_view.KIND)
        stored = _row(reminders_view.reminder_id(ref.id))
        if stored is None:
            raise Failure(GONE.format(n=n))
        return stored
    if reminder_id is None:
        raise Failure(NOT_NAMED)
    return _existing(reminder_id)


# ---------- list ----------


def _list_reminders(
    date: str | None = None,
    until: str | None = None,
    done: bool | None = None,
    words: str | None = None,
) -> str | ToolResult:
    """The reminders asked for (with `words`, those that hold them, `which.about`): in a
    chat turn, shown to the person, the model told only how many, with the turn's one-
    line answer (`reminders_view.receipt`); else as lines for the model. None found, the
    model is told so (`_none_found`), and in a chat turn the list is shown empty."""
    if until is not None and date is None:
        date = clock.today()  # `until` alone is the range from today to it
    where, params = ["done = ?"], [1 if done is True else 0]
    if date is not None:
        first = when.day(date)
        last = when.day(until) if until is not None else first
        if last < first:
            raise Failure(NOT_A_RANGE)
        where.append("date BETWEEN ? AND ?")
        params += [first.isoformat(), last.isoformat()]
    words = " ".join(str(words).split()) if words is not None else None
    none = _none_found(date, until, done, words)
    if turn() is not None:
        return reminders_view.receipt(date, until, done, words or None, none=none)
    with store.connect() as conn:
        # NULL sorts first: a reminder without a time leads its day
        rows = conn.execute(
            f"SELECT id,text,date,time,note FROM reminders "
            f"WHERE {' AND '.join(where)} "
            "ORDER BY date,time,id",
            params,
        ).fetchall()
    if words:
        rows = [r for r in rows if which.about(words, f"{r['text']} {r['note'] or ''}")]
    if rows:
        # a note under its reminder, as `list_events` gives an event's
        lines = [
            f"#{r['id']} · {_when(r['date'], r['time'])} · {r['text']}"
            + (f"\n    note: {r['note']}" if r["note"] else "")
            for r in rows
        ]
        return listing(lines, SHOWN, "give a date or a range")
    return none


def _none_found(
    date: str | None, until: str | None, done: bool | None, words: str | None
) -> str:
    """What `list_reminders` says when it finds none (its arguments, already read)."""
    if words:
        kind = "done reminder" if done is True else "reminder"
        return f'No {kind} is about "{words}".'
    if done is True:
        return "No reminders are done."
    if date is None:
        return "No reminders set."
    first = when.day(date)
    if until is None:
        return f"No reminders on {when.label(first)}."
    return f"No reminders from {first.isoformat()} to {when.day(until).isoformat()}."


# ---------- add ----------


def _new(
    text: str, date: str, time: str | None, note: str | None = None
) -> tuple[str, str, str | None, str | None]:
    """The reminder a request asks for, as stored: (text, day, time, note)."""
    return (
        _text(text),
        when.day(date).isoformat(),
        _time(time) if time is not None else None,
        _note(note) if note is not None else None,
    )


def _check_add(
    text: str, date: str, time: str | None = None, note: str | None = None
) -> None:
    """Nobody is reminded at a time that has passed."""
    _, day, at, _ = _new(text, date, time, note)
    if over := when.over(Day.fromisoformat(day), at):
        raise Failure(over)


def _add_reminder(
    text: str, date: str, time: str | None = None, note: str | None = None
) -> str | ToolResult:
    """Add it; the result names the new reminder (`changed`), said in a chat turn as
    `reminders_view.said` says it."""
    text, day, at, note = _new(text, date, time, note)
    with store.connect() as conn:
        rid = conn.execute(
            "INSERT INTO reminders (text,date,time,note) VALUES (?,?,?,?)",
            (text, day, at, note),
        ).lastrowid
    changed = [reminders_view.reminder_ref(rid)]
    if turn() is not None:
        return reminders_view.said(
            reminders_view.ADDED,
            text,
            changed,
            when=_in_words(day, at),
            stored=_when(day, at),
        )
    return ToolResult(
        f"Reminder #{rid} set for {_when(day, at)}: {text}", data={"changed": changed}
    )


def _card_add(args: dict) -> Card:
    """The question before a reminder is added: the reminder as it will be saved, its
    note too when it has one."""
    text, day, at, note = _new(
        args.get("text"), args.get("date"), args.get("time"), args.get("note")
    )
    rows = [Row("Reminder", text), _when_row(day, at)]
    if note is not None:
        rows.append(Row(NOTES, note))
    return Card(
        kind="reminder",
        title="Add this reminder?",
        action="Add reminder",
        rows=tuple(rows),
        note=None,
        done="Reminder added",
        not_done="Not added",
        failed="Couldn't add the reminder",
    )


# ---------- add, some minutes from now ----------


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


def _from_now(minutes: object) -> tuple[str, str]:
    """The day and time of day `minutes` from now (`clock.local_now`), as stored:
    ('YYYY-MM-DD', 'HH:MM'). Anything but a whole number above zero is a `Failure`."""
    count = _whole(minutes)
    if count is None or count <= 0:
        raise Failure(NOT_MINUTES)
    try:
        at = clock.local_now() + timedelta(minutes=count)
    except OverflowError:
        raise Failure(TOO_FAR) from None
    return at.date().isoformat(), f"{at:%H:%M}"


def _settle_from_now(args: dict, waiting: dict | None) -> tuple[str, dict]:
    """A reminder some minutes from now as the `add_reminder` at that moment. A request
    that does not give a text and minutes, or gives more than a note besides, or whose
    minutes can not be read, is given back as it is, for the checks to refuse."""
    if set(args) - {"note"} != {"text", "minutes"}:
        return "add_reminder_from_now", args
    try:
        day, at = _from_now(args["minutes"])
    except Failure:
        return "add_reminder_from_now", args
    note = {"note": args["note"]} if "note" in args else {}
    return "add_reminder", {"text": args["text"], "date": day, "time": at, **note}


def _not_settled(text: str, minutes: object, note: str | None = None) -> NoReturn:
    """Its check and its run: a request that reaches either was not settled, so it is
    refused, and its minutes are never counted from a later moment than when it was
    asked."""
    _from_now(minutes)
    raise Failure(NOT_SETTLED)


# ---------- update ----------


def _change(
    reminder_id,
    number,
    text: str | None,
    date: str | None,
    time: str | None,
    done: bool | None,
    note: str | None = None,
) -> tuple[sqlite3.Row, dict, list[str]]:
    """What a request changes in a stored reminder (`_named`): (the reminder as it
    is, the columns to write, the changes in words). Each way it can not be done is a
    `Failure`, before anything is written. An empty note removes it."""
    row = _named(reminder_id, number)
    if (
        text is None
        and date is None
        and time is None
        and note is None
        and done is not True
    ):
        raise Failure("Nothing to change: give a new date, time or text, or done.")
    new_text = _text(text) if text is not None else row["text"]
    new_day = when.day(date).isoformat() if date is not None else row["date"]
    new_time = _time(time) if time is not None else row["time"]
    columns, changes = {}, []
    if new_day != row["date"]:
        columns["date"] = new_day
        changes.append(f"day {row['date']} → {new_day}")
    if new_time != row["time"]:
        columns["time"] = new_time
        if row["time"] is None:
            changes.append(f"time added {new_time}")
        elif new_time is None:
            changes.append("time removed")
        else:
            changes.append(f"time {row['time']} → {new_time}")
    if new_text != row["text"]:
        columns["text"] = new_text
        changes.append("text changed")
    new_note = _note(note) if note is not None else row["note"]
    if new_note != row["note"]:
        columns["note"] = new_note
        changes.append("note changed")
    if done is True and not row["done"]:
        columns["done"] = 1
        changes.append("marked done")
    if not changes:
        raise Failure(
            f"Reminder #{row['id']} is already {_when(row['date'], row['time'])}: "
            f"{row['text']}"
        )
    return row, columns, changes


def _check_update(
    reminder_id=None,
    text: str | None = None,
    date: str | None = None,
    time: str | None = None,
    done: bool | None = None,
    number=None,
    note: str | None = None,
) -> None:
    """Nor does a reminder move to a time that has passed (`_check_add`)."""
    row, columns, _ = _change(reminder_id, number, text, date, time, done, note)
    if not {"date", "time"} & columns.keys():
        return
    day, at = (columns.get(column, row[column]) for column in ("date", "time"))
    if over := when.over(Day.fromisoformat(day), at):
        was = _in_words(row["date"], row["time"])
        raise Failure(f"{over} The reminder is on {was}.")


def _update_reminder(
    reminder_id=None,
    text: str | None = None,
    date: str | None = None,
    time: str | None = None,
    done: bool | None = None,
    number=None,
    note: str | None = None,
) -> str | ToolResult:
    """Change it; the result names the reminder (`changed`), said in a chat turn as
    `reminders_view.said` says it (marked done when that is all that changed)."""
    row, columns, changes = _change(reminder_id, number, text, date, time, done, note)
    approval_guard.bind("update_reminder", row, columns)
    with store.connect() as conn:
        written = conn.execute(
            f"UPDATE reminders SET {', '.join(f'{c}=?' for c in columns)} "
            "WHERE id=? AND approval_version=?",
            [*columns.values(), row["id"], row["approval_version"]],
        ).rowcount
        if not written:
            raise Failure("The reminder changed. Check it in Reminders.")
    now = {**dict(row), **columns}
    changed = [reminders_view.reminder_ref(row["id"])]
    if turn() is not None:
        return reminders_view.said(
            reminders_view.MARKED_DONE
            if set(columns) == {"done"}
            else reminders_view.CHANGED,
            now["text"],
            changed,
            changes=", ".join(changes),
            when=_in_words(now["date"], now["time"]),
        )
    return ToolResult(
        f"Reminder #{row['id']} changed ({', '.join(changes)}). "
        f"It is now {_when(now['date'], now['time'])}: {now['text']}",
        data={"changed": changed},
    )


def _card_update(args: dict) -> Card:
    """The question before a reminder is changed: the reminder as it will be, each
    value that changes with what it is now, or, when it is only marked done, that; a yes
    acts on that reminder (`refs`)."""
    row, columns, _ = _change(
        args.get("reminder_id"),
        args.get("number"),
        args.get("text"),
        args.get("date"),
        args.get("time"),
        args.get("done"),
        args.get("note"),
    )
    now = {**dict(row), **columns}
    when_now = _in_words(now["date"], now["time"])
    when_was = _in_words(row["date"], row["time"])
    rows = [
        Row("Reminder", now["text"], row["text"] if "text" in columns else None),
        _when_row(now["date"], now["time"], when_was if when_now != when_was else None),
    ]
    if now["note"] is not None:
        rows.append(Row(NOTES, now["note"], row["note"] if "note" in columns else None))
    elif row["note"] is not None:  # removed
        rows.append(Row(NOTES, "", row["note"]))
    ticked = set(columns) == {"done"}
    if "done" in columns and not ticked:
        rows.append(Row("Status", "Done", "Not done"))
    approval_guard.bind("update_reminder", row, columns)
    return Card(
        kind="reminder",
        title="Mark this reminder done?" if ticked else "Change this reminder?",
        action="Mark done" if ticked else "Change reminder",
        rows=tuple(rows),
        note=None,
        done="Marked done" if ticked else "Reminder changed",
        not_done="Not changed",
        failed="Couldn't change the reminder",
        refs=(reminders_view.reminder_ref(row["id"]),),
    )


# ---------- delete ----------


def _check_delete(reminder_id=None, number=None) -> None:
    _named(reminder_id, number)


def _delete_reminder(reminder_id=None, number=None) -> str | ToolResult:
    """Delete exactly one reminder (`_named`). The echo names what was removed so the
    trace stays legible, and the result names it (`changed`), said in a chat turn as
    `reminders_view.said` says it."""
    row = _named(reminder_id, number)
    approval_guard.bind("delete_reminder", row)
    with store.connect() as conn:
        deleted = conn.execute(
            "DELETE FROM reminders WHERE id=? AND approval_version=?",
            (row["id"], row["approval_version"]),
        ).rowcount
        if not deleted:
            raise Failure("The reminder changed. Check it in Reminders.")
    changed = [reminders_view.reminder_ref(row["id"])]
    if turn() is not None:
        return reminders_view.said(reminders_view.DELETED, row["text"], changed)
    return ToolResult(
        f"Deleted reminder #{row['id']} ({row['date']}: {row['text']}).",
        data={"changed": changed},
    )


def _card_delete(args: dict) -> Card:
    """The question before a reminder is deleted: the reminder as it is now; a yes acts
    on that reminder (`refs`)."""
    row = _named(args.get("reminder_id"), args.get("number"))
    rows = (
        Row("Reminder", row["text"]),
        _when_row(row["date"], row["time"]),
    )
    approval_guard.bind("delete_reminder", row)
    return Card(
        kind="reminder",
        title="Delete this reminder?",
        action="Delete reminder",
        rows=rows,
        note=None,
        done="Reminder deleted",
        not_done="Not deleted",
        failed="Couldn't delete the reminder",
        refs=(reminders_view.reminder_ref(row["id"]),),
    )


# ---------- the menu entries ----------

_ID = {
    "type": "integer",
    "description": "Its id: the number after '#' where a result gives one. For a "
    "reminder in the list on the screen, give number instead.",
}
_NUMBER = {
    "type": "integer",
    "description": "The reminder's number in the list on the screen.",
}
_NOTE = {"type": "string", "description": "Extra details, optional."}

list_reminders = Tool(
    name="list_reminders",
    description="List the user's reminders, soonest first: all that are not done, "
    "or those of one day (date), or of a range (date to until).",
    parameters={
        "type": "object",
        "properties": {
            "date": {"type": "string", "description": "'YYYY-MM-DD'"},
            "until": {"type": "string", "description": "Last day of a range."},
            "done": {
                "type": "boolean",
                "description": "true: list the done ones instead.",
            },
            "words": {
                "type": "string",
                "description": "Only those about this: one or two words of them.",
            },
        },
        "required": [],
    },
    run=_list_reminders,
    asks=False,
)

add_reminder = Tool(
    name="add_reminder",
    description="Add a reminder for the user.",
    parameters={
        "type": "object",
        "properties": {
            "text": {"type": "string", "description": "What to be reminded of."},
            "date": {"type": "string", "description": "'YYYY-MM-DD'"},
            "time": {
                "type": "string",
                "description": "'HH:MM' (24h). Only if the user gave a time.",
            },
            "note": _NOTE,
        },
        "required": ["text", "date"],
    },
    run=_add_reminder,
    undo=True,
    card=_card_add,
    check=_check_add,
)

# It is recorded, shown and run as the `add_reminder` its `settle` turns it into.
add_reminder_from_now = Tool(
    name="add_reminder_from_now",
    description="Add a reminder some minutes from now ('in 20 minutes', 'in an hour').",
    parameters={
        "type": "object",
        "properties": {
            "text": {"type": "string", "description": "What to be reminded of."},
            "minutes": {"type": "integer", "description": "How many minutes from now."},
            "note": _NOTE,
        },
        "required": ["text", "minutes"],
    },
    run=_not_settled,
    check=_not_settled,
    settle=_settle_from_now,
)

# It overwrites: the old day, time or text is gone once it runs.
update_reminder = Tool(
    name="update_reminder",
    description="Change a reminder's day, time or text, or mark it done. "
    "Give only what changes.",
    parameters={
        "type": "object",
        "properties": {
            "reminder_id": _ID,
            "text": {"type": "string", "description": "New text."},
            "date": {"type": "string", "description": "New day, 'YYYY-MM-DD'."},
            "time": {
                "type": "string",
                "description": "New time, 'HH:MM' (24h). '' removes it.",
            },
            "done": {
                "type": "boolean",
                "description": "true when the user has done it.",
            },
            "number": _NUMBER,
            "note": _NOTE,
        },
        "required": [],
    },
    run=_update_reminder,
    destroys=True,
    undo=True,
    card=_card_update,
    check=_check_update,
    settle=which.REMINDER_CHANGE.settle,
)

delete_reminder = Tool(
    name="delete_reminder",
    description="Delete a reminder for good. Only when the user asks to delete or "
    "cancel it.",
    parameters={
        "type": "object",
        "properties": {"reminder_id": _ID, "number": _NUMBER},
        "required": [],
    },
    run=_delete_reminder,
    destroys=True,
    deletes=True,
    undo=True,
    card=_card_delete,
    check=_check_delete,
)
