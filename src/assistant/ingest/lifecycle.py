"""Serialize final document publication with deletion in the local profile.

The registry, blob directory and retrieval index do not share a transaction.
Use one empty, stable lock file per app database. Parsing, inference and embedding
stay outside the lock. The lock is released on process exit, also after a crash.
"""

import fcntl
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from ..storage import APP_DB_PATH

_local = threading.local()


@contextmanager
def publication(path: Path = APP_DB_PATH) -> Iterator[None]:
    """Hold through the last version check and the index commit or removal."""
    # An erase from a chat and the resulting document erase form a single step.
    path = path.resolve()
    previous = getattr(_local, "held", None)
    if previous == path:
        yield
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_name(path.name + ".ingest.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        _local.held = path
        try:
            yield
        finally:
            _local.held = previous
