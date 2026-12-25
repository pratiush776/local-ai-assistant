"""What a change of a reminder, an event, a draft or a person needs to be put back
exactly: what a tool changes that says it can be undone (`Tool.undo`).

An item is the rows it is made of (`_KINDS`). They are read before the change and after
it (`read`); what the change took and what it made, `kept`, is plain data for the chat it
was made in to keep. `put_back` makes the item what it was, the whole change or nothing
of it, and only while the item is still as the change left it (`found`): what was changed
since, by hand or in another chat, is never lost to it.
"""

import hashlib
import json
import sqlite3
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime

from assistant import calendar_view
from assistant.app_view import Ref, plain
from assistant.spaces import store as spaces
from assistant.tools import store, when

# What the app notes beside what a person can see of an item: put back with the rest,
# but no change of the item by itself.
_ASIDE = frozenset({"approval_version", "asked", "changed", "updated", "embedding"})

# The rows of some items: by table, each row by its key.
Rows = dict[str, dict[tuple, dict]]


@dataclass(frozen=True)
class _Table:
    """A table that holds rows of an item: which rows are the item's (`where`, of its
    id), the columns that tell its rows apart, and the tables whose rows it names, by
    column: a row is put back only while what it names is there. One not `compared` holds
    what the app notes for itself."""

    name: str
    where: str = "id = :id"
    key: tuple[str, ...] = ("id",)
    names: Mapping[str, str] = field(default_factory=dict)
    compared: bool = True


@dataclass(frozen=True)
class _Kind:
    """A kind of item: its tables, the item's own row in the first, and what it is
    called in a sentence, from that row."""

    tables: tuple[_Table, ...]
    called: Callable[[dict], str]


def _reminder(row: dict) -> str:
    at = when.in_words(date.fromisoformat(row["date"]), row["time"])
    return f"{plain(row['text'])}, {at}"


def _event(row: dict) -> str:
    if calendar_view.written_by_others(row):  # its title may be someone else's words
        return "the event"
    span = datetime.fromisoformat(row["start"]), datetime.fromisoformat(row["end"])
    return f"{plain(row['title'])}, {when.span_in_words(*span)}"


_KINDS = {
    "reminder": _Kind(
        (
            _Table("reminders"),
            _Table(
                "reminder_alerts",
                "reminder_id = :id",
                key=("reminder_id", "due"),
                compared=False,
            ),
        ),
        _reminder,
    ),
    "event": _Kind((_Table("events"),), _event),
    "draft": _Kind(
        (_Table("drafts"),), lambda row: f"the draft to {plain(row['recipient'])}"
    ),
    "person": _Kind(
        (
            _Table("person"),
            _Table("person_name", "person_id = :id"),
            _Table("handle", "person_id = :id"),
            _Table("note", "person_id = :id"),
            _Table(
                "relation",
                "from_person_id = :id OR to_person_id = :id",
                names={"from_person_id": "person", "to_person_id": "person"},
            ),
            _Table("proposal", "person_id = :id", compared=False),
            _Table(
                spaces.LINKS,
                "kind = 'person' AND thing = :id",
                key=("space_id", "kind", "thing"),
                names={"space_id": "spaces"},
            ),
        ),
        lambda row: plain(row["display_name"]),
    ),
}


def _tables(refs: Iterable[Ref]) -> dict[str, _Table]:
    return {
        table.name: table
        for ref in refs
        if ref.kind in _KINDS
        for table in _KINDS[ref.kind].tables
    }


def _id(ref: Ref) -> str:
    """The id its store gives the item; a ref has the kind before it."""
    return ref.id.removeprefix(f"{ref.kind}-")


def read(refs: Iterable[Ref]) -> Rows:
    """The rows the items `refs` are made of now."""
    with store.connect() as conn:
        return _read(conn, refs)


def _read(conn: sqlite3.Connection, refs: Iterable[Ref]) -> Rows:
    there = {
        row[0]
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    found: Rows = {}
    for ref in refs:
        kind = _KINDS.get(ref.kind)
        for table in kind.tables if kind else ():
            rows = found.setdefault(table.name, {})
            if table.name in there:
                for row in conn.execute(
                    f"SELECT * FROM {table.name} WHERE {table.where}", {"id": _id(ref)}
                ):
                    rows[tuple(row[column] for column in table.key)] = dict(row)
    return found


def _mark(rows: Rows, tables: Mapping[str, _Table]) -> str:
    """The same for the same items: of what a person can see of them."""
    seen = [
        (name, sorted((k, v) for k, v in row.items() if k not in _ASIDE))
        for name in sorted(rows)
        if tables[name].compared
        for _, row in sorted(rows[name].items(), key=lambda each: each[0])
    ]
    return hashlib.sha256(json.dumps(seen).encode()).hexdigest()


def kept(refs: Iterable[Ref], before: Rows, after: Rows) -> dict | None:
    """What to keep of a change of the items `refs`, whose rows were `before` and are
    `after`: what it did to the first of them (``what``: "added", "changed" or
    "deleted"), what that one is called (``name``: as it was, or as it was added), and
    what `put_back` needs. None when nothing of them changed."""
    refs = list(dict.fromkeys(refs))
    gone = {
        name: [_plain(row) for key, row in rows.items() if after[name].get(key) != row]
        for name, rows in before.items()
    }
    new = {
        name: [
            list(key)
            for key, row in rows.items()
            if before.get(name, {}).get(key) != row
        ]
        for name, rows in after.items()
    }
    if not refs or not (any(gone.values()) or any(new.values())):
        return None
    kind = _KINDS[refs[0].kind]
    own = kind.tables[0].name
    was, now = list(before.get(own, {}).values()), list(after[own].values())
    return {
        "what": "added" if not was else "changed" if now else "deleted",
        "name": kind.called((was or now)[0]),
        "refs": [ref.page() for ref in refs],
        "gone": {name: rows for name, rows in gone.items() if rows},
        "new": {name: keys for name, keys in new.items() if keys},
        "left": _mark(after, _tables(refs)),
    }


def found(change: dict) -> str:
    """How the items of a change (`kept`) are now: "left" as the change left them, so it
    can be put back, "changed" since, or "gone", when the first of them, which it had
    left there, is not there any more."""
    refs = [Ref(**ref) for ref in change["refs"]]
    with store.connect() as conn:
        return _found(_read(conn, refs), change, refs)


def _found(now: Rows, change: dict, refs: list[Ref]) -> str:
    if _mark(now, _tables(refs)) == change["left"]:
        return "left"
    own = _KINDS[refs[0].kind].tables[0].name
    return "changed" if now[own] or change["what"] == "deleted" else "gone"


def put_back(change: dict) -> str:
    """Make the items what they were before the change (`kept`), with the ids they had,
    if they are as it left them; else nothing is done. How they were (`found`)."""
    refs = [Ref(**ref) for ref in change["refs"]]
    with store.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")  # look and write as one step
        now = _found(_read(conn, refs), change, refs)
        if now != "left":
            return now
        for name, table in _tables(refs).items():
            rows = [_stored(row) for row in change["gone"].get(name, ())]
            back = {tuple(row[column] for column in table.key) for row in rows}
            for key in map(tuple, change["new"].get(name, ())):
                if key not in back:
                    which = " AND ".join(f"{column} = ?" for column in table.key)
                    conn.execute(f"DELETE FROM {name} WHERE {which}", key)
            for row in rows:
                if all(_there(conn, of, row[c]) for c, of in table.names.items()):
                    _write(conn, table, row)
    return now


def _there(conn: sqlite3.Connection, table: str, id: object) -> bool:
    found = conn.execute(f"SELECT 1 FROM {table} WHERE id = ?", (id,)).fetchone()
    return found is not None


def _write(conn: sqlite3.Connection, table: _Table, row: dict) -> None:
    """The row as it was, over the one the change left in its place."""
    rest = [column for column in row if column not in table.key]
    conn.execute(
        f"INSERT INTO {table.name} ({', '.join(row)}) "
        f"VALUES ({', '.join('?' * len(row))}) ON CONFLICT ({', '.join(table.key)}) "
        f"DO UPDATE SET {', '.join(f'{c} = excluded.{c}' for c in rest)}",
        list(row.values()),
    )


def _plain(row: dict) -> dict:
    """The row as JSON takes it: bytes (a note's vector) as their hex digits."""
    return {k: {"hex": v.hex()} if isinstance(v, bytes) else v for k, v in row.items()}


def _stored(row: dict) -> dict:
    return {
        k: bytes.fromhex(v["hex"]) if isinstance(v, dict) else v for k, v in row.items()
    }
