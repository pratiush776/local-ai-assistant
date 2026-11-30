"""The retirement sweep: when a thread goes idle past the short TTL, summarise the
**whole** thread into a durable resume recap and retire it.

This reuses the existing recap *generator* (the live-conversation summariser) but with
a different scope and trigger. The live path summarises only the older *prefix* to fit
the context window mid-conversation (recent turns stay verbatim — deliberate). At
retirement the thread is closing, so we condense the *entire* thread. A thread longer
than one summariser call is folded map-reduce (summarise windows, then summarise the
summaries) so arbitrarily long threads still retire.

Retirement produces no event bus: a retired thread is simply `status='compacted'` with
`extracted_at IS NULL`. That queryable state *is* the signal Step 3 (the distiller)
will consume — durable and restart-safe, unlike an in-process event.
"""

import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

from ..context.budget import (
    PACKING_WINDOW,
    SUMMARY_TOKEN_RESERVE,
    estimate_tokens,
    messages_to_text,
)
from ..context.summary import SUMMARY_SYSTEM
from ..models import gateway
from ..storage import APP_DB_PATH
from . import record, store

log = logging.getLogger(__name__)

# Provisional — the idle timeout before a thread retires, and how often the sweep runs.
# Values are config/calibration (deferred); the mechanism is what Step 1 proves.
SHORT_TTL = timedelta(hours=6)
SWEEP_INTERVAL_MINUTES = 15

# Characters that comfortably fit one summariser call (token budget x4, with headroom).
_SUMMARY_INPUT_TOKENS = (
    PACKING_WINDOW - SUMMARY_TOKEN_RESERVE - 256 - estimate_tokens(SUMMARY_SYSTEM) - 64
)
_WINDOW_CHARS = max(2000, int(_SUMMARY_INPUT_TOKENS * 4))

Summarize = Callable[[str], str]


def _pack_windows(text: str) -> list[str]:
    """Split `text` into chunks that each fit one summariser call, breaking on line
    boundaries where possible (a single over-long line is hard-split)."""
    windows: list[str] = []
    current = ""
    for line in text.split("\n"):
        while len(line) > _WINDOW_CHARS:  # a lone giant line (e.g. a huge paste)
            if current:
                windows.append(current)
                current = ""
            windows.append(line[:_WINDOW_CHARS])
            line = line[_WINDOW_CHARS:]
        piece = line if not current else f"{current}\n{line}"
        if len(piece) > _WINDOW_CHARS:
            windows.append(current)
            current = line
        else:
            current = piece
    if current:
        windows.append(current)
    return windows or [text]


def _summarize_text(text: str, summarize: Summarize) -> str:
    """Condense arbitrary-length text, folding map-reduce when it exceeds one call."""
    windows = _pack_windows(text)
    summaries = [s.strip() for w in windows if (s := summarize(w).strip())]
    if not summaries:
        return ""
    if len(summaries) == 1:
        return summaries[0]
    return _summarize_text("\n\n".join(summaries), summarize)  # fold the partials


def summarize_thread(messages: list[store.Message], summarize: Summarize) -> str:
    """The whole-thread resume recap."""
    transcript = messages_to_text(
        [{"role": m.role, "content": m.content} for m in messages]
    )
    return _summarize_text(transcript, summarize)


def retire_idle(
    now: datetime,
    *,
    summarize: Summarize,
    short_ttl: timedelta = SHORT_TTL,
    db_path: Path = APP_DB_PATH,
) -> list[str]:
    """Retire every thread idle past `short_ttl`. Claims each (so overlapping sweeps
    can't double-summarise), summarises the whole thread, writes the recap, and flips
    it to `compacted`. A thread whose summary fails is released for a later retry and
    does not stop the sweep. Returns the ids retired this run."""
    store.recover_compacting(
        db_path=db_path
    )  # reclaim anything a crash left mid-flight
    cutoff = (now - short_ttl).isoformat()
    retired: list[str] = []
    for thread_id in store.idle_active_thread_ids(cutoff, db_path=db_path):
        if not store.claim_for_compaction(thread_id, db_path=db_path):
            continue  # another sweep got it
        try:
            messages = record.messages(thread_id, db_path=db_path)
            summary = summarize_thread(messages, summarize)
        except Exception:  # one bad thread must not stop the sweep
            log.exception("retirement: summarising %s failed; releasing", thread_id)
            store.recover_compacting(db_path=db_path)  # release the claim for retry
            continue
        store.store_resume_summary(
            thread_id, summary, now=now.isoformat(), db_path=db_path
        )
        retired.append(thread_id)
    return retired


def run_sweep(*, db_path: Path = APP_DB_PATH) -> list[str]:
    """Scheduler entry point: retire idle threads using the real local summariser, on
    whichever model answers right now, in the background lane (nobody is waiting on a
    sweep, so a chat turn's model calls go first)."""
    from ..context.summary import summarize_history

    return retire_idle(
        datetime.now(UTC),
        summarize=lambda text: summarize_history(
            text, gateway.primary_model(), lane="background"
        ),
        db_path=db_path,
    )
