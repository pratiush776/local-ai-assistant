"""Ingestion subsystem (K0): one contract, async + crash-safe.

`ingest(source)` is the single door — it ENQUEUES and returns a handle (task id)
immediately; a dedicated background worker does the chunk/embed/store. Every caller
(the chat handler, a UI control, a scheduled job, optionally an agent tool) goes
through this one contract.

K0.1 covers the async spine (queue + worker + contract + observability). The blob
seam (K0.2), the immediate answer-from-raw-file path (K0.3) and the swappable model
seam (K0.4) bolt onto it.
"""

from pathlib import Path

from .queue import (
    IngestionTask,
    enqueue_file,
    get_task,
    list_tasks,
    retry,
)
from .worker import process_one, start_worker, stop_worker


def ingest(source: str | Path) -> int:
    """The one ingestion contract: enqueue `source` and return its task id (handle),
    without blocking. The caller shows progress by polling `get_task(id)`.

    K0.1 handles files; inline text and images land in later slices."""
    return enqueue_file(source)


__all__ = [
    "IngestionTask",
    "enqueue_file",
    "get_task",
    "ingest",
    "list_tasks",
    "process_one",
    "retry",
    "start_worker",
    "stop_worker",
]
