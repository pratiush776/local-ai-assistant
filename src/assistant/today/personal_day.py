"""Today's optional starter sessions, shared by personal and sample profiles.

Use the user's own next step or a reminder with no chosen time. A starter is a
timebox, never an estimate or a claim that the underlying work is finished.
"""

import sqlite3
from datetime import datetime, timedelta

from . import calendar_watch, daily_view, placement
from .findings import fingerprint
from .morning import ChangeMorning, MorningDay, _Idea, _slots
from .service import Conflict


def owns(edit: ChangeMorning) -> bool:
    return (edit.idea_id or "").startswith(("focus-", "project-"))


def _sources(day: MorningDay):
    if seed := day.seed:
        yield (
            ["check-in", seed.model_dump()],
            seed.goal,
            min(10, seed.minutes),
            seed.first_step,
            "From yesterday’s check-in. You can pick up where you left off without committing to a full plan.",
            [seed.first_step, "Check what’s left and adjust today’s plan if needed."],
        )
    for finding in day.morning.findings or ():
        if finding.personal and finding.id.startswith("project-"):
            project = finding.personal
            yield (
                finding.id,
                project.title,
                project.minutes,
                project.rationale,
                project.rationale,
                project.steps,
            )
        if finding.kind == "reminder":
            yield (
                [finding.id, finding.version],
                finding.summary,
                5,
                "Make a start on a reminder due today.",
                "This reminder has no set time. Finishing this session leaves the reminder open.",
                [
                    "Choose one part you can finish in this session.",
                    "If you finish the task, check it off in Reminders. Otherwise, choose a time for the rest.",
                ],
            )


def _placement_id(day, key):
    return f"{day}/{key}" if key.startswith("project-") else key


def enrich(db: sqlite3.Connection, day: MorningDay) -> MorningDay:
    """Recompute from the caller's read snapshot. Never write just to show Today."""
    day = daily_view.enrich(db, day)
    m = day.morning
    at = datetime.fromisoformat(m.at)
    if moves := calendar_watch.changes(db, at):
        m = m.model_copy(
            update={
                "findings": [*moves, *(m.findings or ())],
                "view_id": fingerprint([m.view_id, [f.version for f in moves]]),
            }
        )
        day = day.model_copy(update={"morning": m})
    links = {
        event: key.removeprefix(day.date + "/")
        for key, event in placement.links(db).items()
        if key.startswith(("focus-", day.date + "/project-"))
    }
    if not (
        day.seed
        or links
        or any(
            f.kind == "reminder" or (f.personal and f.id.startswith("project-"))
            for f in m.findings or ()
        )
    ):
        return day
    linked = (
        {
            token: links[row["id"]]
            for row, token in placement.rows(db, at, "event", today_only=True)
            if token and row["id"] in links
        }
        if links
        else {}
    )
    items = [
        i.model_copy(update={"idea_id": linked[i.item_id]})
        if i.item_id in linked
        else i
        for i in m.items
    ]
    scheduled = {i.idea_id: i for i in items if i.idea_id}
    finished = set()
    if db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='today_sessions'"
    ).fetchone():
        finished = {
            row[0]
            for row in db.execute(
                "SELECT idea_id FROM today_sessions WHERE day=?", (day.date,)
            )
        }
    expires = (at + timedelta(days=1)).date().isoformat() + "T00:00:00"
    calendar = [entry.model_dump() for entry in items]
    ideas = []
    # Keep the list short. Never lose a scheduled entry when priorities change.
    offered = 0
    for source, title, minutes, summary, reason, steps in _sources(day):
        key = (
            source
            if isinstance(source, str)
            else "focus-" + fingerprint([day.date, source])[:40]
        )
        event = scheduled.get(key)
        done = key in finished
        if not event and not done:
            if offered >= 3 and not isinstance(source, str):
                continue
            offered += 1
        if event:
            minutes = placement.minutes_for(event.model_dump())
        remaining = (
            (datetime.fromisoformat(event.end) - at) // timedelta(minutes=1)
            if event
            else minutes
        )
        try:
            placement.validate(
                at.strftime("%H:%M"),
                remaining,
                at,
                [i for i in calendar if i.get("idea_id") != key],
            )
        except placement.Conflict:
            ready = False
        else:
            ready = not done and (not event or event.start <= m.at)
        ideas.append(
            _Idea(
                id=key,
                title=title,
                minutes=minutes,
                summary=summary,
                reason=reason,
                steps=steps,
                expires_at=expires,
                scheduled_at=event.start if event else None,
                completed=done,
                slots=[] if event or done else _slots(at, minutes, calendar, expires),
                can_start=ready,
            )
        )
    selected = m.suggested_id
    if (
        not selected
        and m.phase == "brief"
        and not (m.suggestions_paused or m.brief_quiet)
    ):
        selected = next(
            (i.id for i in ideas if i.can_start and not i.scheduled_at), None
        )
    view = fingerprint(
        [m.view_id, linked, [(i.id, i.scheduled_at, i.completed) for i in ideas]]
    )
    return day.model_copy(
        update={
            "morning": m.model_copy(
                update={
                    "view_id": view,
                    "suggested_id": selected,
                    "items": items,
                    "ideas": [*m.ideas, *ideas],
                }
            )
        }
    )


def change(db: sqlite3.Connection, current: MorningDay, edit: ChangeMorning) -> None:
    """The caller holds the write lock. Recheck both ownership and evidence."""
    m = current.morning
    key = edit.idea_id
    if not key or not owns(edit) or edit.revision != m.revision or m.phase == "active":
        raise Conflict("This day changed. Check Today before trying again.")
    if edit.action == "remove" and any(i.idea_id == key for i in m.items):
        placement.remove(db, idea_id=_placement_id(current.date, key))
        return
    idea = next((i for i in m.ideas if i.id == key and not i.completed), None)
    if not idea:
        raise Conflict("This session changed. Check Today before trying again.")
    if edit.action == "place" and edit.time:
        placement.schedule(
            db,
            idea_id=_placement_id(current.date, key),
            title=idea.title,
            minutes=edit.minutes or idea.minutes,
            start=edit.time,
            now=datetime.fromisoformat(m.at),
            items=[i.model_dump() for i in m.items],
            allow_due_start=True,
        )
    elif edit.action == "complete":
        db.execute(
            "CREATE TABLE IF NOT EXISTS today_sessions(day TEXT NOT NULL, idea_id TEXT PRIMARY KEY)"
        )
        db.execute("DELETE FROM today_sessions WHERE day<?", (current.date,))
        db.execute(
            "INSERT INTO today_sessions(day, idea_id) VALUES(?, ?)", (current.date, key)
        )
    else:
        raise Conflict("Choose a current session on Today.")
