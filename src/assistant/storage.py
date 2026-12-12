"""Location of the assistant's local application database, and the emptying of a
database's write-ahead log after an erase."""

import os
import sqlite3
from contextlib import closing
from pathlib import Path

APP_DB_PATH = Path(os.environ.get("ASSISTANT_DB_PATH", "data/assistant.db"))


def empty_write_ahead_log(db_path: Path) -> None:
    """When the database keeps a write-ahead log, copy it into the database and empty
    it (``wal_checkpoint(TRUNCATE)``), so the old pages of rows erased are not left in
    it. RuntimeError when another connection kept that from finishing."""
    with closing(sqlite3.connect(db_path)) as db:
        if db.execute("PRAGMA journal_mode").fetchone()[0] != "wal":
            return
        busy, _, _ = db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
    if busy:
        raise RuntimeError("the write-ahead log could not be emptied")
