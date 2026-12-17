"""Owner-chosen slots in the local calendar, in the caller's transaction."""

import re
import sqlite3
from datetime import datetime, time, timedelta

from assistant.tools import store

from . import brief
from .findings import fingerprint


class Conflict(ValueError):
    """A reason safe to show next to the time picker."""


def _time(value: str) -> datetime:
    stamp = brief._local(value)
    if stamp is None:
        raise Conflict("Check your calendar and reminder times before adding this.")
    return stamp


def validate(
    start: str,
    minutes: int,
    now: datetime,
    items: list[dict],
    *,
    allow_due_start: bool = False,
    travel: int = 0,
) -> tuple[datetime, datetime]:
    """Use the same half-open intervals for suggestions and explicit placement."""
    if not isinstance(start, str) or not re.fullmatch(
        r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", start
    ):
        raise Conflict("Choose a time in hours and minutes.")
    begin = datetime.combine(now.date(), time.fromisoformat(start))
    if begin < now:
        raise Conflict("That time has passed. Choose a later start.")
    if type(minutes) is not int or not 0 < minutes <= 1440:
        raise Conflict("Check the length of this activity.")
    end = begin + timedelta(minutes=minutes)
    if end > datetime.combine(now.date() + timedelta(days=1), time.min):
        raise Conflict("Choose an earlier start so this fits today.")
    depart = begin - timedelta(minutes=travel)
    if depart.date() != now.date():
        raise Conflict("Allow time to travel before the event starts.")
    for item in items:
        at = _time(item["start"])
        if item["kind"] == "reminder":
            # Only an explicit grid choice can share its start with a point
            # reminder. Automatic openings still stop at its due time.
            if depart <= at < end and not (allow_due_start and at in (depart, begin)):
                raise Conflict("There’s a reminder then. Choose another time.")
            continue
        until = _time(item["end"])
        if until <= at:
            raise Conflict("Check your calendar times before adding this.")
        if depart < until:
            if at < end:
                raise Conflict("That overlaps a calendar event. Choose another time.")
            if item.get("leave_at") and _time(item["leave_at"]) < end:
                raise Conflict("That overlaps the walk to studio. Choose another time.")
    return begin, end


def links(db: sqlite3.Connection) -> dict[str, str]:
    """Opening an older demo must not require a migration or a write lock."""
    if not db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='morning_placements'"
    ).fetchone():
        return {}
    return dict(
        db.execute(
            """SELECT idea_id, event_id FROM morning_placements
               JOIN events ON events.id=event_id WHERE origin='local'"""
        )
    )


def _prepare_links(db: sqlite3.Connection) -> None:
    # Events have no approval_version. Relinquish ownership on the first change,
    # even edit-undo or INSERT OR REPLACE (which may skip DELETE triggers).
    db.execute("""CREATE TABLE IF NOT EXISTS morning_placements(
        idea_id TEXT PRIMARY KEY, event_id TEXT UNIQUE NOT NULL)""")
    for action, ids in [
        ("INSERT", "NEW.id"),
        ("UPDATE", "OLD.id, NEW.id"),
        ("DELETE", "OLD.id"),
    ]:
        db.execute(f"""CREATE TRIGGER IF NOT EXISTS unlink_idea_on_{action}
            AFTER {action} ON events BEGIN
                DELETE FROM morning_placements WHERE event_id IN ({ids});
            END""")


def rows(db: sqlite3.Connection, now: datetime, kind: str, *, today_only=False):
    """An edit token refers only to this version of a visible local entry.

    Recompute inside the same transaction as a write. External edits need
    not change the demo clock's revision. No raw database key is exposed.
    """
    if kind == "reminder":
        query = "SELECT * FROM reminders WHERE done=0 AND time IS NOT NULL"
    else:
        query = "SELECT * FROM events"
    # An unrelated update can sever a placement even if every other
    # visible field stayed the same. Treat that as a different item.
    linked = (
        {event: idea for idea, event in links(db).items()} if kind == "event" else {}
    )
    day = now.date()
    tomorrow = datetime.combine(day + timedelta(days=1), time.min)
    args = ()
    if today_only:
        if kind == "reminder":
            query += " AND date=?"
            args = (day.isoformat(),)
        else:
            query += " WHERE start < ? AND end >= ?"
            args = (tomorrow.date().isoformat(), day.isoformat())
    for row in db.execute(query, args):
        if kind == "reminder":
            editable = row["date"] == day.isoformat()
        else:
            start, end = brief._local(row["start"]), brief._local(row["end"])
            editable = (
                row["origin"] in ("demo", "local")
                and start
                and end
                and start.date() == day
                and start < end <= tomorrow
                and not (
                    start.second or end.second or start.microsecond or end.microsecond
                )
            )
        yield (
            row,
            fingerprint([kind, tuple(row), linked.get(row["id"])])
            if editable
            else None,
        )


def _live(
    db: sqlite3.Connection, now: datetime, exclude_event: str | None = None
) -> list[dict]:
    # Avoid treating malformed rows omitted by the brief as available time.
    return [
        dict(r)
        for r in db.execute(
            """SELECT 'event' AS kind, start, end FROM events WHERE (? IS NULL OR id IS NOT ?)
           UNION ALL
           SELECT 'reminder', date || 'T' || time, NULL FROM reminders
           WHERE done=0 AND time IS NOT NULL AND date=?""",
            (exclude_event, exclude_event, now.date().isoformat()),
        )
    ]


def minutes_for(item: dict) -> int:
    return (_time(item["end"]) - _time(item["start"])) // timedelta(minutes=1)


def edit(
    db: sqlite3.Connection,
    *,
    item: dict,
    title: str | None,
    start: str,
    minutes: int | None,
    now: datetime,
    items: list[dict],
    allow_due_start: bool,
    expires_at: str | None = None,
) -> None:
    """Correct one item in today's schedule, including a historical entry."""
    kind = item["kind"]
    row = next(
        (r for r, token in rows(db, now, kind) if token and token == item["item_id"]),
        None,
    )
    if not row:
        raise Conflict("This item changed. Check today’s schedule.")
    title = title or item["title"]
    if kind == "reminder":
        if minutes is not None:
            raise Conflict("Choose only a time for a reminder.")
        db.execute(
            "UPDATE reminders SET text=?,time=? WHERE id=?", (title, start, row["id"])
        )
        return

    earliest = datetime.combine(now.date(), time.min)
    travel = (
        (_time(item["start"]) - _time(item["leave_at"])) // timedelta(minutes=1)
        if item["leave_at"]
        else 0
    )
    others = [i for i in items if i.get("item_id") != item["item_id"]]
    begin, end = validate(
        start,
        minutes or minutes_for(item),
        earliest,
        others + _live(db, now, row["id"]),
        allow_due_start=allow_due_start,
        travel=travel,
    )
    if expires_at and end > _time(expires_at):
        raise Conflict("Choose a slot that ends before this activity expires.")

    # The external-edit trigger rightly drops an event's activity link on
    # UPDATE. Restore only this same link for a successful, explicit edit.
    linked = next((key for key, event in links(db).items() if event == row["id"]), None)
    if title == item["title"] and begin == _time(item["start"]):
        # A duration-only edit should preserve the exam's exact source identity.
        db.execute("UPDATE events SET end=? WHERE id=?", (end.isoformat(), row["id"]))
    else:
        db.execute(
            "UPDATE events SET title=?,start=?,end=? WHERE id=?",
            (title, begin.isoformat(), end.isoformat(), row["id"]),
        )
    if linked:
        db.execute("INSERT INTO morning_placements VALUES(?,?)", (linked, row["id"]))


def schedule(
    db: sqlite3.Connection,
    *,
    idea_id: str,
    title: str,
    minutes: int,
    start: str,
    now: datetime,
    items: list[dict],
    allow_due_start: bool = False,
) -> None:
    if idea_id in links(db):
        raise Conflict(
            "This is already on your calendar. Remove it to change the time."
        )

    begin, end = validate(
        start, minutes, now, items + _live(db, now), allow_due_start=allow_due_start
    )

    _prepare_links(db)
    event_id = store.new_event_id(db)
    db.execute(
        """INSERT INTO events(id,title,start,end,location,participants,description,organizer,origin)
           VALUES(?,?,?,?,'','','','','local')""",
        (
            event_id,
            title,
            begin.isoformat(timespec="minutes"),
            end.isoformat(timespec="minutes"),
        ),
    )
    db.execute(
        "INSERT INTO morning_placements(idea_id,event_id) VALUES(?,?)",
        (idea_id, event_id),
    )


def remove(db: sqlite3.Connection, *, idea_id: str) -> None:
    event_id = links(db).get(idea_id)
    if event_id is None:
        raise Conflict("This event changed. Check your calendar.")
    db.execute("DELETE FROM events WHERE id=? AND origin='local'", (event_id,))
