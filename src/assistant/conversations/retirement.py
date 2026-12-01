"""The retirement sweep: a chat idle past the short TTL is marked `retired`.

Retiring is a plain state change, with no model call. A retired thread is
`status='retired'` with `extracted_at IS NULL`; that queryable state is what the harvest
(`harvest.py`) picks up. It is durable and restart-safe, unlike an in-process event.
"""

from datetime import UTC, datetime, timedelta
from pathlib import Path

from ..storage import APP_DB_PATH
from . import store

# Provisional — the idle timeout before a thread retires, and how often the sweep runs.
# Values are config/calibration (deferred); the mechanism is what Step 1 proves.
SHORT_TTL = timedelta(hours=6)
SWEEP_INTERVAL_MINUTES = 15


def retire_idle(
    now: datetime,
    *,
    short_ttl: timedelta = SHORT_TTL,
    db_path: Path = APP_DB_PATH,
) -> list[str]:
    """Retire every chat idle past `short_ttl`. Returns the ids retired this run."""
    cutoff = (now - short_ttl).isoformat()
    return store.retire_idle(cutoff, now.isoformat(), db_path=db_path)


def run_sweep(*, db_path: Path = APP_DB_PATH) -> list[str]:
    """Scheduler entry point: retire the idle chats as of now."""
    return retire_idle(datetime.now(UTC), db_path=db_path)
