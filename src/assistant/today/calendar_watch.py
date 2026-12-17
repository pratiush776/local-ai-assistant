"""Prepare a comparison for the next brief without opening Mail or a model.

Keep only a digest of each local event's identity and its wall time. Tomorrow's
baseline is refreshed while Splash is running. Today's first check fills in
missing records after sleep, but never overwrites an earlier observation.
"""

import sqlite3
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

from . import brief
from .findings import Finding, ScheduleChange, Source, fingerprint


def _events(db: sqlite3.Connection, day: str):
    for event_id, title, start, end in db.execute(
        """SELECT id, title, start, end FROM events
           WHERE origin='local' AND start>=? AND start<? ORDER BY start, id""",
        (day, (datetime.fromisoformat(day) + timedelta(days=1)).date().isoformat()),
    ):
        begin, finish = brief._local(start), brief._local(end)
        if begin and finish and begin < finish and begin.date().isoformat() == day:
            yield (
                fingerprint([day, event_id, title]),
                title,
                begin.isoformat(),
                finish.isoformat(),
            )


def prepare(path: Path, now: datetime) -> None:
    if not path.is_file():
        return
    with closing(sqlite3.connect(path, timeout=2)) as db, db:
        if "origin" not in {row[1] for row in db.execute("PRAGMA table_info(events)")}:
            return
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS today_event_times(
            day TEXT NOT NULL, digest TEXT PRIMARY KEY, start TEXT NOT NULL, seen TEXT NOT NULL)""")
        today = now.date().isoformat()
        tomorrow = (now.date() + timedelta(days=1)).isoformat()
        db.execute("DELETE FROM today_event_times WHERE day<>?", (today,))
        for day in (today, tomorrow):
            db.executemany(
                "INSERT OR IGNORE INTO today_event_times VALUES(?,?,?,?)",
                [
                    (
                        day,
                        key,
                        start,
                        now.replace(tzinfo=None).isoformat(timespec="minutes"),
                    )
                    for key, _, start, _ in _events(db, day)
                ],
            )


def changes(db: sqlite3.Connection, at: datetime) -> list[Finding]:
    if not db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='today_event_times'"
    ).fetchone():
        return []
    day = at.date().isoformat()
    prior = {
        key: (start, seen)
        for key, start, seen in db.execute(
            "SELECT digest, start, seen FROM today_event_times WHERE day=?", (day,)
        )
    }
    if not prior:
        return []
    results = []
    for key, title, start, end in _events(db, day):
        if key not in prior or end <= at.isoformat():
            continue
        before, seen = prior[key]
        if before == start or seen > at.isoformat():
            continue
        name = title or "Untitled event"
        results.append(
            Finding(
                kind="update",
                id=key,
                version=fingerprint([key, before, start, end, seen]),
                summary=f"{name} moved from {before[11:16]} to {start[11:16]}.",
                expires_at=end,
                schedule_change=ScheduleChange(
                    title=name,
                    previous_start=before,
                    start=start,
                    end=end,
                    received=None,
                ),
                sources=[
                    Source(
                        title="Local calendar",
                        text=f"At {seen[11:16]} on {seen[:10]}, the start was {before[11:16]}.",
                    )
                ],
            )
        )
    return results
