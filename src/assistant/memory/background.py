"""Serialise memory panel edits onto one worker, off the UI thread.

Memory is written by the batch distiller at thread retirement (Step 3), not per turn —
so the only thing left here is applying a user's manual edit/delete from the memory
panel on a single background worker (so two panel actions never race the local DB).
"""

from concurrent.futures import ThreadPoolExecutor

_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="memory")


def after_pending_writes(operation, *args, **kwargs):
    """Apply a memory-panel edit on the shared worker and return its result."""
    return _worker.submit(operation, *args, **kwargs).result()
