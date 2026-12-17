"""The regular Today screen, from the same local snapshot as its planner.

No demo clock, fixture content, account reads or inferred activity grants.
An accepted plan can reserve a window without creating a calendar event.
"""

import sqlite3
from datetime import datetime, timedelta

from . import brief, placement
from .contract import Day, Problem
from .findings import Finding, Source, fingerprint
from .morning import ChangeMorning, Morning, MorningDay, _Item
from .service import Conflict


def _entries(db: sqlite3.Connection, at: datetime) -> list[_Item]:
    items = []
    for row, token in placement.rows(db, at, "event", today_only=True):
        start, end = brief._local(row["start"]), brief._local(row["end"])
        if not start or not end or start >= end:
            raise Problem(
                "Check the times in Calendar before opening today’s schedule."
            )
        if end.date() == at.date() and end.time() == datetime.min.time():
            continue
        items.append(
            _Item(
                kind="event",
                item_id=token,
                title=row["title"] or "Untitled event",
                start=start.isoformat(),
                end=end.isoformat(),
                location=row["location"],
                note=row["description"],
                leave_at=None,
                update=None,
            )
        )
    for row, token in placement.rows(db, at, "reminder", today_only=True):
        due = brief._local(f"{row['date']}T{row['time']}")
        if not due:
            raise Problem(
                "Check the due times in Reminders before opening today’s schedule."
            )
        items.append(
            _Item(
                kind="reminder",
                item_id=token,
                title=row["text"] or "Reminder",
                start=due.isoformat(),
                end=None,
                location=None,
                note=row["note"],
                leave_at=None,
                update=None,
            )
        )
    return items


def _plan(day: Day, items: list[_Item]) -> None:
    plan = day.accepted
    if not plan or day.accepted_stale or (day.review and day.review.status == "done"):
        return
    for block in plan.blocks:
        if block.kind == "open":
            continue
        start, end = (f"{day.date}T{t}:00" for t in (block.start, block.end))
        if block.kind == "fixed" and any(
            i.start == start and i.end == end for i in items
        ):
            continue
        items.append(
            _Item(
                kind="event",
                title="Plan · " + block.label,
                start=start,
                end=end,
                location=None,
                leave_at=None,
                update=None,
                note=plan.intent.first_step if block.kind == "work" else None,
            )
        )


def _untimed(db: sqlite3.Connection, at: datetime) -> list[Finding]:
    # A date-only reminder belongs in the brief, never at a fabricated hour.
    return [
        Finding(
            id=fingerprint(["reminder", row["id"]]),
            version=fingerprint(tuple(row)),
            kind="reminder",
            summary=row["text"] or "Reminder",
            expires_at=(at + timedelta(days=1)).date().isoformat() + "T00:00:00",
            sources=[Source(title="Notes", text=row["note"])] if row["note"] else [],
        )
        for row in db.execute(
            "SELECT * FROM reminders WHERE date=? AND time IS NULL AND done=0 ORDER BY id",
            (at.date().isoformat(),),
        )
    ]


def overview_for(db: sqlite3.Connection, day: Day) -> MorningDay:
    at = datetime.fromisoformat(f"{day.date}T{day.now}")
    items = _entries(db, at)
    _plan(day, items)
    items.sort(key=lambda item: item.start)
    findings = _untimed(db, at)
    stops = [
        datetime.fromisoformat(item.start)
        for item in items
        if (item.end > at.isoformat() if item.end else item.start >= at.isoformat())
    ]
    free = max(0, (min(stops) - at) // timedelta(minutes=1)) if stops else None
    # A minute tick changes countdowns but must not invalidate a question
    # about a still-open event. Changes to content or ordering must.
    key = fingerprint(
        [
            day.date,
            day.revision,
            [i.model_dump() for i in items],
            [(f.id, f.version) for f in findings],
        ]
    )
    return MorningDay(
        **day.model_dump(),
        morning=Morning(
            live=True,
            practical=True,
            view_id=key,
            revision=day.revision,
            name="",
            at=at.isoformat(),
            phase="brief",
            items=items,
            findings=findings,
            minutes_free=free,
            mail_available=False,
            ideas=[],
            can_start=False,
            next_time=None,
            nudge=None,
            exercise=None,
        ),
    )


def edit_item(
    db: sqlite3.Connection, now: datetime, revision: int, edit: ChangeMorning
) -> None:
    if edit.action != "edit_item" or not edit.item_id or not edit.time:
        raise Problem("Choose an entry in today’s schedule to edit.")
    at = now.replace(tzinfo=None)
    entries = _entries(db, at)
    entry = next((item for item in entries if item.item_id == edit.item_id), None)
    if not entry or revision != edit.revision:
        raise Conflict("This item changed. Check today’s schedule.")
    try:
        placement.edit(
            db,
            item=entry.model_dump(),
            title=edit.title,
            start=edit.time,
            minutes=edit.minutes,
            now=at,
            items=[i.model_dump() for i in entries],
            allow_due_start=True,
        )
    except placement.Conflict as exc:
        raise Conflict(str(exc)) from exc
