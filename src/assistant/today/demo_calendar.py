"""Simulate an incoming calendar change only on the explicit fictional clock.

Once an event is edited or deleted outside this fixture, the incoming change
and its reset no longer own that event. Never write to a connected calendar.
"""

from datetime import datetime

from . import decision_notes
from .findings import ScheduleChange


def seed(db, changes):
    if not changes:
        return
    db.execute("""CREATE TABLE demo_changes (
        event TEXT PRIMARY KEY, received TEXT, previous TEXT, previous_end TEXT,
        revised TEXT, revised_end TEXT, applied INTEGER DEFAULT 0)""")
    for patch in changes:
        row = db.execute(
            "SELECT start,end FROM events WHERE id=? AND origin='demo'",
            (patch["event"],),
        ).fetchone()
        received, start, end = (
            datetime.fromisoformat(patch[k]) for k in ("received", "start", "end")
        )
        if (
            not row
            or not received <= start < end
            or not (start.date() == end.date() == datetime.fromisoformat(row[0]).date())
        ):
            raise ValueError("Invalid fictional calendar update.")
        db.execute(
            "INSERT INTO demo_changes VALUES(?,?,?,?,?,?,0)",
            (
                patch["event"],
                received.isoformat(),
                *row,
                start.isoformat(),
                end.isoformat(),
            ),
        )
    for op in ("UPDATE", "DELETE"):
        db.execute(f"""CREATE TRIGGER retire_change_{op} AFTER {op} ON events
            BEGIN DELETE FROM demo_changes WHERE event=OLD.id; END""")


def sync(db, at):
    if not decision_notes._exists(db, "demo_changes"):
        return
    stamp = at.isoformat()
    for row in db.execute(
        "SELECT * FROM demo_changes WHERE applied<>(received<=?)", (stamp,)
    ).fetchall():
        key, _, start, end, revised, finish, applied = row
        # The trigger retires the old state. Reinsert only for a successful
        # transition of the exact fixture event inside this transaction.
        old, new = (start, end), (revised, finish)
        if applied:
            old, new = new, old
        if db.execute(
            """UPDATE events SET start=?,end=? WHERE id=? AND origin='demo'
                        AND start=? AND end=?""",
            (*new, key, *old),
        ).rowcount:
            db.execute(
                "INSERT INTO demo_changes VALUES(?,?,?,?,?,?,?)",
                (*tuple(row)[:-1], 1 - applied),
            )


def notices(db, at):
    if not decision_notes._exists(db, "demo_changes"):
        return
    for key, title, previous, revised, end, received in db.execute(
        """SELECT e.id,e.title,d.previous,e.start,e.end,d.received FROM demo_changes d
        JOIN events e ON e.id=d.event WHERE d.applied=1 AND e.end>? AND d.received<=?""",
        (at.isoformat(), at.isoformat()),
    ):

        def clock(value):
            return datetime.fromisoformat(value).strftime("%I:%M %p").lstrip("0")

        yield (
            key,
            f"{title} moved from {clock(previous)} to {clock(revised)}.",
            ScheduleChange(
                title=title,
                previous_start=previous,
                start=revised,
                end=end,
                received=received,
            ),
            [
                (
                    "Calendar change",
                    f"Updated at {clock(received)}. {title} now runs from {clock(revised)} to {clock(end)}.",
                ),
                ("Previous start", clock(previous)),
            ],
        )
