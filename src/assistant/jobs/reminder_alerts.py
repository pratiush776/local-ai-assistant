"""Local, timed reminder alerts for the web server, independent of chat and the model.

Every poll reads current rows, including reminders missed while asleep or stopped
within the last local day. One generic alert covers the batch. A committed claim
suppresses repeats across workers and restarts, even on a clock rollback. This
favours a missed alert over a duplicate if the process dies during dispatch.
"""

import logging
import os
import sqlite3
import subprocess
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

from assistant import clock
from assistant.jobs import control, notify
from assistant.media.keeper import Keeper

log = logging.getLogger(__name__)

POLL_SECONDS = 20
MAX_ATTEMPTS = 3


def _claim(db: sqlite3.Connection, now: datetime) -> list[tuple[int, str]]:
    """Claim by reminder and local minute. A title edit preserves the claim.
    A snooze creates a different due minute. Deleting a reminder erases its claims.
    Never fetch text or notes, or write to the reminder or its approval version.
    """
    # The tool tables don't exist until first use. Leave their setup to tools.store.
    if not db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='reminders'"
    ).fetchone():
        return []
    db.execute(
        """CREATE TABLE IF NOT EXISTS reminder_alerts (
            reminder_id INTEGER NOT NULL, due TEXT NOT NULL,
            attempts INTEGER NOT NULL, retry INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (reminder_id, due))"""
    )
    db.execute(
        """CREATE TRIGGER IF NOT EXISTS reminders_clear_alerts
           AFTER DELETE ON reminders BEGIN
               DELETE FROM reminder_alerts WHERE reminder_id=OLD.id;
           END"""
    )
    # Match only canonical local dates and HH:MM times. A date alone gives
    # us no authority to choose the hour of a desktop interruption.
    end = now.replace(tzinfo=None, second=0, microsecond=0)
    start = end - timedelta(days=1)
    return db.execute(
        """INSERT INTO reminder_alerts (reminder_id, due, attempts)
           SELECT id, date || 'T' || time, 1 FROM reminders
           WHERE done=0 AND date IN (?, ?)
             AND time GLOB '[0-2][0-9]:[0-5][0-9]' AND time <= '23:59'
             AND date || 'T' || time BETWEEN ? AND ?
           ON CONFLICT(reminder_id, due) DO UPDATE SET
               attempts=attempts+1, retry=0
           WHERE retry=1 AND attempts < ?
           RETURNING reminder_id, due""",
        (
            start.date().isoformat(),
            end.date().isoformat(),
            start.isoformat(timespec="minutes"),
            end.isoformat(timespec="minutes"),
            MAX_ATTEMPTS,
        ),
    ).fetchall()


def enabled() -> bool:
    """Configured to poll. A media job can delay a tick and macOS may hide alerts."""
    return (
        control.jobs_enabled()
        and not os.environ.get("ASSISTANT_TODAY")
        and os.environ.get("ASSISTANT_REMINDER_ALERTS", "1") == "1"
        and notify.supported()
    )


def poll(db_path: Path, keeper: Keeper) -> None:
    """One scheduled tick. A failed or locked database can wait for the next tick."""
    if not enabled() or keeper.away() is not None or not db_path.is_file():
        return

    with closing(
        sqlite3.connect(db_path.resolve().as_uri() + "?mode=rw", uri=True)
    ) as db:
        with db:
            claimed = _claim(db, clock.local_now())
        if not claimed:
            return

        # Never hold a write lock across an OS call. Success means only that
        # macOS accepted the command. Focus and notification settings still apply.
        try:
            if notify.post("Splash", "Open Splash to review your reminders."):
                return
        except OSError:
            pass  # the process could not start
        except subprocess.SubprocessError:
            log.warning("Reminder alert outcome unknown, skipping retries")
            return

        log.warning(
            "Reminder alert failed, retries limited to %d attempts", MAX_ATTEMPTS
        )
        with db:
            db.executemany(
                "UPDATE reminder_alerts SET retry=1 WHERE reminder_id=? AND due=?",
                claimed,
            )
