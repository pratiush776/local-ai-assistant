"""Step 3 harvest + delete sweeps over the conversations table.

Two more status-driven sweeps alongside retirement (Step 1). A retired thread not yet
harvested (`compacted` + `extracted_at IS NULL`) is the harvest queue; a harvested
thread idle past the long TTL is the delete queue. No separate queue table — the
thread's status IS the signal, durable and restart-safe.

The distiller itself — the deliberate model work that writes conclusions to memory and
the reasoning to the detail store — lands in Step 3.2 and is injected here as `distill`.
Step 3.1 builds and tests these spines; scheduling them (with the real distiller) is 3.2.
"""

import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

from ..storage import APP_DB_PATH
from . import record, store

log = logging.getLogger(__name__)

# Provisional — how long a harvested thread's raw messages linger before deletion.
# Config/calibration (deferred); pinned threads are exempt.
LONG_TTL = timedelta(days=30)

Distill = Callable[[store.Thread, list[store.Message]], None]


def harvest_pending(
    now: datetime, *, distill: Distill, db_path: Path = APP_DB_PATH
) -> list[str]:
    """Harvest every retired, not-yet-extracted thread. Claims each (so overlapping
    sweeps can't double-harvest), runs `distill` (which writes its meaning to memory +
    the detail store), then marks it extracted. A thread whose distillation fails is
    released for a later retry and does not stop the sweep. Returns the ids harvested."""
    store.recover_extracting(
        db_path=db_path
    )  # reclaim anything a crash left mid-flight
    harvested: list[str] = []
    for thread_id in store.harvestable_thread_ids(db_path=db_path):
        if not store.claim_for_extraction(thread_id, db_path=db_path):
            continue  # another sweep got it
        try:
            thread = store.get_thread(thread_id, db_path=db_path)
            messages = record.messages(thread_id, db_path=db_path)
            distill(thread, messages)
        except Exception:  # one bad thread must not stop the sweep
            log.exception("harvest: distilling %s failed; releasing", thread_id)
            store.recover_extracting(db_path=db_path)  # release the claim for retry
            continue
        store.mark_extracted(thread_id, now=now.isoformat(), db_path=db_path)
        harvested.append(thread_id)
    return harvested


def delete_expired(
    now: datetime, *, long_ttl: timedelta = LONG_TTL, db_path: Path = APP_DB_PATH
) -> list[str]:
    """Drop raw messages + recap for harvested threads idle past `long_ttl` (pinned
    exempt), leaving a light tombstone so citations still resolve. It can NEVER touch an
    un-harvested thread — the `extracted_at` gate is the D4 safety rule. Returns the ids
    cleared."""
    cutoff = (now - long_ttl).isoformat()
    cleared: list[str] = []
    for thread_id in store.deletable_thread_ids(cutoff, db_path=db_path):
        # delete_thread_content re-checks eligibility against `cutoff` inside its own
        # transaction, so a thread that changed since the scan is skipped (returns False).
        if store.delete_thread_content(
            thread_id, cutoff=cutoff, now=now.isoformat(), db_path=db_path
        ):
            cleared.append(thread_id)
    return cleared


def run_harvest(*, db_path: Path = APP_DB_PATH) -> list[str]:
    """Scheduler entry point: harvest retired threads with the real distiller (Step 3.2).
    Lazy import avoids an import cycle with the ingest/memory layers the distiller uses."""
    from .distiller import distill_thread

    return harvest_pending(
        datetime.now(UTC),
        distill=lambda thread, messages: distill_thread(thread, messages, path=db_path),
        db_path=db_path,
    )


def run_delete(*, db_path: Path = APP_DB_PATH) -> list[str]:
    """Scheduler entry point for the long-TTL delete sweep."""
    return delete_expired(datetime.now(UTC), db_path=db_path)
