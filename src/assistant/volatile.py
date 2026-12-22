"""The ephemeral chat store and its turn-local permissions.

A private path identifies an in-memory connection. Never fall back to a
file if a worker attempts to reopen a session that's already been closed.
Only binary attachments and engine scratch need a directory.
"""

import logging
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import closing, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from assistant.agent.snapshot import Rendered
    from assistant.tools.tool import Tool


@dataclass
class Privacy:
    folder: Path
    knowledge: bool = False
    thread_lock: threading.Lock = field(default_factory=threading.Lock)
    failed_fetches: dict[str, tuple[str, int]] = field(default_factory=dict)
    media: dict[str, "Tool"] = field(default_factory=dict)
    # what the chat's screens were read as (`agent.snapshot.keep`)
    texts: dict[tuple[str, str], "Rendered"] = field(default_factory=dict)


current: ContextVar[Privacy | None] = ContextVar("private_chat", default=None)


def public_record(_record: logging.LogRecord) -> bool:
    """Exceptions from private tools can contain literal prompts or URLs."""
    return current.get() is None


# HTTP client debug logging can otherwise include the full request URL.
logging.getLogger("httpx").addFilter(public_record)


class PrivatePath(Path):
    """An opaque handle, never passed to SQLite as a filename."""

    def __init__(self, *segments):
        super().__init__(*segments)
        self._lock = threading.RLock()
        self._connection = None

    @classmethod
    def open_session(cls, folder: Path) -> "PrivatePath":
        path = cls(folder / ".private-session")
        path._connection = sqlite3.connect(":memory:", check_same_thread=False)
        path._connection.execute("PRAGMA temp_store=MEMORY")
        return path

    def end(self):
        with self._lock:
            if self._connection is not None:
                self._connection.close()
                self._connection = None


@contextmanager
def connection(path: Path) -> Iterator[sqlite3.Connection]:
    if isinstance(path, PrivatePath):
        with path._lock:
            if path._connection is None:
                raise RuntimeError("Private session closed")
            yield path._connection
    else:
        if path.name == ".private-session":
            raise RuntimeError("Invalid private session")
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path)) as db:
            yield db
