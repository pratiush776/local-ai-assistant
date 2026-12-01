"""The user's reminders: `list_reminders`, `add_reminder`, `delete_reminder`."""

from assistant.tools import store
from assistant.tools.tool import Failure, Tool


def _list_reminders() -> str:
    # The id is surfaced so the model can target one exactly for delete_reminder; the
    # rest stays the human-readable "date: text" it has always been.
    with store.connect() as conn:
        rows = conn.execute(
            "SELECT id,text,date FROM reminders ORDER BY date,id"
        ).fetchall()
    if not rows:
        return "No reminders set."
    return "\n".join(f"#{r['id']} · {r['date']}: {r['text']}" for r in rows)


def _add_reminder(text: str, date: str) -> str:
    with store.connect() as conn:
        conn.execute("INSERT INTO reminders (text,date) VALUES (?,?)", (text, date))
    return f"Reminder set for {date}: {text}"


def _reminder_row(reminder_id) -> tuple[int, str, str] | None:
    """Resolve a reminder id (coerced from whatever the model passed) to (id, date,
    text), or None when there is no such row. One lookup shared by delete + preview."""
    try:
        rid = int(reminder_id)
    except (TypeError, ValueError):
        return None
    with store.connect() as conn:
        row = conn.execute(
            "SELECT date,text FROM reminders WHERE id=?", (rid,)
        ).fetchone()
    return (rid, row["date"], row["text"]) if row is not None else None


def _delete_reminder(reminder_id) -> str:
    """Delete exactly one reminder by id. An unknown id is an explicit failure (never a
    silent success), and the echo names what was removed so the trace stays legible."""
    row = _reminder_row(reminder_id)
    if row is None:
        raise Failure(f"No reminder with id {reminder_id}.")
    rid, date, text = row
    with store.connect() as conn:
        conn.execute("DELETE FROM reminders WHERE id=?", (rid,))
    return f"Deleted reminder #{rid} ({date}: {text})."


def describe_reminder(args: dict) -> str | None:
    """Read-only 'date: text' of the reminder a delete request names, or None. It makes
    the decision card legible without paraphrasing the arguments being authorized."""
    row = _reminder_row(args.get("reminder_id"))
    return f"{row[1]}: {row[2]}" if row is not None else None


list_reminders = Tool(
    name="list_reminders",
    description="List all of the user's reminders.",
    parameters={
        "type": "object",
        "properties": {},
        "title": "list_remindersArguments",
    },
    run=_list_reminders,
    asks=False,
)

add_reminder = Tool(
    name="add_reminder",
    description="Add a reminder for the user on a given date (YYYY-MM-DD).",
    parameters={
        "type": "object",
        "properties": {
            "text": {"title": "Text", "type": "string"},
            "date": {"title": "Date", "type": "string"},
        },
        "required": ["text", "date"],
        "title": "add_reminderArguments",
    },
    run=_add_reminder,
)

delete_reminder = Tool(
    name="delete_reminder",
    description="Delete a reminder by id (get it from list_reminders, shown "
    "as '#<id>'). Permanent — use only when the user asks to delete or cancel one.",
    parameters={
        "type": "object",
        "properties": {
            "reminder_id": {
                "type": "integer",
                "description": "The id of the reminder to delete, from list_reminders.",
            }
        },
        "required": ["reminder_id"],
    },
    run=_delete_reminder,
    destroys=True,
    preview=describe_reminder,
)
