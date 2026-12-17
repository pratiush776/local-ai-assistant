"""One explicit evening answer per local day, in the caller's transaction.

A correction replaces the answer and its optional suggestion together. The
suggestion belongs to the reporting day. Reading it never creates tomorrow's
plan, records progress or establishes a preference.
"""

import sqlite3
from datetime import date, timedelta

from .contract import Intent, Problem, Review


def ensure(conn: sqlite3.Connection) -> None:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS today_reviews (
            day TEXT PRIMARY KEY NOT NULL,
            review TEXT NOT NULL,
            seed TEXT
        )
    """)


def _follow_through(intent: Intent, review: Review) -> Intent | None:
    step = review.next_step
    if review.status == "skip":
        if step is not None:
            raise Problem("To skip the check-in, leave the next step blank.")
        return None
    if step is None:
        if review.status == "partial":
            raise Problem("What’s left to do tomorrow?")
        if review.status == "done":
            return None
        # Only a missed task can be offered again as originally described.

    # Carry editable durations. Today's appointments, window, departure
    # buffer and permission to shorten a block all expire with the day.
    return Intent(
        goal=intent.goal,
        outcome=step or intent.outcome,
        first_step=step or intent.first_step,
        start="09:00",
        end="17:00",
        minutes=intent.minutes,
        break_minutes=intent.break_minutes,
    )


def save(conn: sqlite3.Connection, day: date, intent: Intent, review: Review) -> None:
    suggestion = _follow_through(intent, review)
    conn.execute(
        """
        INSERT INTO today_reviews (day, review, seed) VALUES (?, ?, ?)
        ON CONFLICT(day) DO UPDATE SET review = excluded.review, seed = excluded.seed
        """,
        (
            day.isoformat(),
            review.model_dump_json(),
            suggestion.model_dump_json() if suggestion is not None else None,
        ),
    )


def read(conn: sqlite3.Connection, day: date) -> Review | None:
    row = conn.execute(
        "SELECT review FROM today_reviews WHERE day = ?", (day.isoformat(),)
    ).fetchone()
    return Review.model_validate_json(row["review"]) if row is not None else None


def clear(conn: sqlite3.Connection, day: date) -> None:
    conn.execute("DELETE FROM today_reviews WHERE day = ?", (day.isoformat(),))


def seed(conn: sqlite3.Connection, day: date) -> Intent | None:
    """Return yesterday's suggestion for the caller to offer on an empty day."""
    yesterday = day - timedelta(days=1)
    row = conn.execute(
        "SELECT seed FROM today_reviews WHERE day = ?", (yesterday.isoformat(),)
    ).fetchone()
    if row is None or row["seed"] is None:
        return None
    return Intent.model_validate_json(row["seed"])
