"""Step 3 harvest + delete sweeps over the conversations table.

Two more status-driven sweeps alongside retirement (Step 1). A retired thread not yet
harvested (`retired` + `extracted_at IS NULL`) is the harvest queue; a harvested
thread idle past the long TTL is the delete queue. No separate queue table — the
thread's status IS the signal, durable and restart-safe. Both are for chats; a thread a
background job started is never harvested and is deleted whole once idle past its own
TTL (`expire_job_threads`).

The distiller itself — the deliberate model work that writes conclusions to memory and
the reasoning to the detail store — lands in Step 3.2 and is injected here as `distill`.
Step 3.1 builds and tests these spines; scheduling them (with the real distiller) is 3.2.
"""

import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

from ..models import gateway
from ..storage import APP_DB_PATH
from . import record, store

log = logging.getLogger(__name__)

# Provisional — how long a harvested thread's raw messages linger before deletion.
# Config/calibration (deferred); pinned threads are exempt.
LONG_TTL = timedelta(days=30)
# How long a thread a background job started is kept after its last activity. It is
# never harvested into memory, so it is deleted outright, row and record.
JOB_THREAD_TTL = timedelta(days=30)

Distill = Callable[[store.Thread, list[store.Message]], None]

# A thread whose distillation failed rests before it is tried again: an hour after its
# first failure, twice as long after each one more, a day at most. Without the rest,
# one chat the model can not distil was tried at every sweep, minutes of the one model
# each time. Kept by this process only: a restart tries each once more.
REST = timedelta(hours=1)
REST_MOST = timedelta(days=1)
_rests: dict[str, tuple[int, datetime]] = {}  # by thread: its failures, and until when


def _resting(thread_id: str, now: datetime) -> bool:
    rest = _rests.get(thread_id)
    return rest is not None and now < rest[1]


def _rest(thread_id: str, now: datetime) -> timedelta:
    """Note one more failure of the thread; how long it rests now."""
    failures = _rests.get(thread_id, (0, now))[0] + 1
    rest = min(REST * 2 ** (failures - 1), REST_MOST)
    _rests[thread_id] = (failures, now + rest)
    return rest


def harvest_pending(
    now: datetime, *, distill: Distill, db_path: Path = APP_DB_PATH
) -> list[str]:
    """Harvest every retired, not-yet-extracted thread. Claims each (so overlapping
    sweeps can't double-harvest), runs `distill` (which writes its meaning to memory +
    the detail store), then marks it extracted. A thread whose distillation fails is
    released for a later retry, after a rest that grows with each failure (`REST`),
    and does not stop the sweep. Returns the ids harvested.

    The model is the person's first: before each thread, the sweep ends when a person's
    call has the model (`gateway.wanted`), and a thread whose distillation gave the
    model to one (`gateway.Preempted`) is released as if it had not been started and
    ends the sweep. The next sweep takes them up."""
    store.recover_extracting(
        db_path=db_path
    )  # reclaim anything a crash left mid-flight
    harvested: list[str] = []
    for thread_id in store.harvestable_thread_ids(db_path=db_path):
        if gateway.wanted():
            log.info("harvest: a person's call has the model; the rest waits")
            break
        if _resting(thread_id, now):
            continue  # it failed lately: not yet
        if not store.claim_for_extraction(thread_id, db_path=db_path):
            continue  # another sweep got it
        try:
            thread = store.get_thread(thread_id, db_path=db_path)
            messages = record.messages(thread_id, db_path=db_path)
            distill(thread, messages)
        except gateway.Preempted:
            store.release_claim(thread_id, db_path=db_path)
            log.info("harvest: %s gave the model to a person; released", thread_id)
            break
        except Exception:  # one bad thread must not stop the sweep
            rest = _rest(thread_id, now)
            log.exception(
                "harvest: distilling %s failed; released, to be tried again in %s",
                thread_id,
                rest,
            )
            store.recover_extracting(db_path=db_path)  # release the claim for retry
            continue
        _rests.pop(thread_id, None)
        store.mark_extracted(thread_id, now=now.isoformat(), db_path=db_path)
        harvested.append(thread_id)
    return harvested


def harvest_chat(
    thread_id: str, now: datetime, *, distill: Distill, db_path: Path = APP_DB_PATH
) -> bool:
    """Harvest one chat now, as `harvest_pending` harvests each (a chat the user saves
    before deleting it): retire it if it is active, claim it, run `distill`, mark it
    extracted. False, with nothing done, when the claim is not won (it is being
    harvested, already harvested, or has nothing said in it). When `distill` raises,
    this chat's claim alone is released, so a later harvest retries it, and the error
    is raised to the caller: `gateway.Preempted` too, when a person's call took the
    model from it."""
    stamp = now.isoformat()
    store.retire_chat(thread_id, stamp, db_path=db_path)
    if not store.claim_for_extraction(thread_id, db_path=db_path):
        return False
    try:
        thread = store.get_thread(thread_id, db_path=db_path)
        messages = record.messages(thread_id, db_path=db_path)
        distill(thread, messages)
    except Exception:
        store.release_claim(thread_id, db_path=db_path)
        raise
    store.mark_extracted(thread_id, now=stamp, db_path=db_path)
    return True


def delete_expired(
    now: datetime, *, long_ttl: timedelta = LONG_TTL, db_path: Path = APP_DB_PATH
) -> list[str]:
    """Delete the harvested threads idle past `long_ttl` (pinned exempt), leaving
    nothing of them but what was saved to memory. It can NEVER touch an un-harvested
    thread — the `extracted_at` gate is the D4 safety rule. Returns the ids deleted."""
    cutoff = (now - long_ttl).isoformat()
    cleared: list[str] = []
    for thread_id in store.deletable_thread_ids(cutoff, db_path=db_path):
        # delete_thread_content re-checks eligibility against `cutoff` inside its own
        # transaction, so a thread that changed since the scan is skipped (returns False).
        if store.delete_thread_content(thread_id, cutoff=cutoff, db_path=db_path):
            cleared.append(thread_id)
    return cleared


def expire_job_threads(
    now: datetime, *, ttl: timedelta = JOB_THREAD_TTL, db_path: Path = APP_DB_PATH
) -> list[str]:
    """Delete every job thread idle past `ttl`, leaving nothing of it. Returns the ids
    deleted."""
    cutoff = (now - ttl).isoformat()
    return [
        thread_id
        for thread_id in store.expired_job_thread_ids(cutoff, db_path=db_path)
        if store.delete_job_thread(thread_id, cutoff=cutoff, db_path=db_path)
    ]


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
    """Scheduler entry point for the delete sweeps: the long-TTL delete of harvested
    chats, then the expiry of job threads. Returns the ids of both."""
    now = datetime.now(UTC)
    return delete_expired(now, db_path=db_path) + expire_job_threads(
        now, db_path=db_path
    )
