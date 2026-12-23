"""A message taken back: its turn erased, so the chat is as if it had never been sent.

A spoken message can be taken back while nothing of its answer has been heard, shown or
changed (`api.runs.Runs.take_back`): the person went on speaking, and what they said is
sent again whole. `mark` keeps how the chat stands before such a message; `erase` puts it
back so. The chat itself stays, also when the message was its first.
"""

import logging
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from assistant import volatile

from ..context import builder
from ..models import gateway
from ..storage import empty_write_ahead_log
from ..trace import recorder
from . import record, store

log = logging.getLogger(__name__)
log.addFilter(volatile.public_record)

# What `store.message_added` sets in a chat's row besides its title.
_STATE = ("status", "extracted_at", "last_message_at")


@dataclass(frozen=True)
class Mark:
    """How a chat stood before a message: the day, its last entry, its row, and its row
    of the tries to save it to memory (None when it had none)."""

    day: date
    entry_id: int
    row: dict
    retries: dict | None


def mark(thread_id: str, *, db_path: Path) -> Mark:
    def one(db: sqlite3.Connection, table: str) -> dict | None:
        found = db.execute(
            f"SELECT * FROM {table} WHERE thread_id = ?", (thread_id,)
        ).fetchone()
        return None if found is None else dict(found)

    with store.connect(db_path) as db:
        last = db.execute(
            "SELECT COALESCE(MAX(id), 0) FROM thread_entries WHERE thread_id = ?",
            (thread_id,),
        ).fetchone()[0]
        row, retries = one(db, "conversations"), one(db, "harvest_retries")
        return Mark(date.today(), last, row or {}, retries)


def erase(
    thread_id: str,
    before: Mark,
    *,
    named: bool,
    trace_id: str | None,
    db_path: Path,
) -> None:
    """Erase the turn the chat took since `before`: its entries, its trace (`trace_id`),
    its model-call lines and the texts of its screens, and give the chat's row back what
    it held. `named`: this turn's work wrote the chat's name. For a chat no turn runs in
    and none can start in.

    What was noted of the message goes too, and what it had taken out of the notes about
    the person comes back (`owner.untell`); a line it had taken off the paper of a meeting
    does not. The chat gets no mark for it: it does not hold the words any more.

    What the turn wrote about an earlier one goes too: the results that settled what that
    one had left open (its question waits again), and a summary that covers the turn. A
    change made by hand meanwhile stays, and so does what Splash said of an earlier
    picture. What can not be erased outside the database is logged."""
    turn_ids, texts = _erase_entries(thread_id, before, named=named, db_path=db_path)
    from .. import owner  # it imports this package

    _tried(
        "the notes",
        lambda: owner.untell(db_path, thread_id, turn_ids, mark=False),
    )
    if volatile.current.get() is None:  # a private chat has no trace and no call lines
        turn_ids |= {trace_id} - {None}
        day = before.day
        _tried("the trace", lambda: recorder.erase_turns(turn_ids, day))
        _tried("the model-call lines", lambda: gateway.erase_calls(turn_ids, day))
        _tried("the write-ahead log", lambda: empty_write_ahead_log(db_path))
    # imported here: the agent imports this package
    from ..agent import snapshot

    snapshot.forget(thread_id, texts)


def _tried(what: str, step: Callable[[], None]) -> None:
    try:
        step()
    except Exception:
        log.exception("%s of a message taken back could not be erased", what)


def _erase_entries(
    thread_id: str, before: Mark, *, named: bool, db_path: Path
) -> tuple[set[str], list[str]]:
    """The turn ids erased, and the keys of the texts kept beside their entries."""
    from ..agent import snapshot

    with store.connect(db_path) as db:
        db.execute("BEGIN IMMEDIATE")
        since = record.entries_in(db, thread_id, after=before.entry_id)
        turn_ids = {e.turn_id for e in since if e.kind == record.USER}
        gone = [e for e in since if _of_the_turn(e, turn_ids, before)]
        by_hand = [e for e in gone if _is_note(e, snapshot.HAND)]
        _under_the_turn_before(db, thread_id, by_hand, before)
        db.executemany(
            "DELETE FROM thread_entries WHERE id = ?", [(e.id,) for e in gone]
        )
        db.executemany(  # what was noted of it on a meeting's paper
            "DELETE FROM meeting_lines WHERE turn_id = ?",
            [(each,) for each in turn_ids],
        )
        spoken = {record.USER, record.ASSISTANT}
        if not any(e.kind in spoken for e in since if e not in gone):
            _put_back(db, thread_id, before)
        if before.row and (named or not before.row["title"]):
            db.execute(
                "UPDATE conversations SET title = ? WHERE thread_id = ?",
                (before.row["title"], thread_id),
            )
    return turn_ids, snapshot.keys_of(gone)


def _is_note(entry: record.Entry, *what: str) -> bool:
    return entry.kind == record.NOTE and entry.payload["what"] in what


def _of_the_turn(entry: record.Entry, turn_ids: set[str], before: Mark) -> bool:
    if entry.turn_id in turn_ids or entry.kind == record.TOOL:
        return True
    return (
        _is_note(entry, "summary", builder.SHORTENED)
        and entry.payload["data"]["through"] > before.entry_id
    )


def _under_the_turn_before(
    db: sqlite3.Connection, thread_id: str, by_hand: list[record.Entry], before: Mark
) -> None:
    """Write the lines of the changes made by hand once more, under the turn before,
    where they would have been written (`snapshot.hand_line`): an entry is never
    changed. A chat with no earlier turn keeps no line of them."""
    turn = db.execute(
        "SELECT turn_id FROM thread_entries WHERE thread_id = ? AND id <= ? "
        "AND turn_id IS NOT NULL ORDER BY id DESC LIMIT 1",
        (thread_id, before.entry_id),
    ).fetchone()
    if turn is None:
        return
    db.executemany(
        "INSERT INTO thread_entries (thread_id, turn_id, kind, payload, created_at) "
        "SELECT thread_id, ?, kind, payload, created_at FROM thread_entries "
        "WHERE id = ?",
        [(turn["turn_id"], e.id) for e in by_hand],
    )


def _put_back(db: sqlite3.Connection, thread_id: str, before: Mark) -> None:
    if before.row:
        db.execute(
            f"UPDATE conversations SET {', '.join(f'{c} = ?' for c in _STATE)} "
            "WHERE thread_id = ?",
            (*(before.row[c] for c in _STATE), thread_id),
        )
    if before.retries is not None:
        db.execute(
            "INSERT OR REPLACE INTO harvest_retries (thread_id, failures, retry_at) "
            "VALUES (:thread_id, :failures, :retry_at)",
            before.retries,
        )
