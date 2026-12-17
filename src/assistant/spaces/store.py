"""The spaces and what is filed in them, in the app's database file.

A space holds its own name, description and state (`ACTIVE`, `ARCHIVED`), and links to
the things filed in it: a memory, a person or a file (`KINDS`), each by its own store's
id, never a copy of its words. A thing is in any number of spaces, or in none; one link
per space and thing, saying who filed it (`BY`) and when. A space's name is unique
without regard to case (its `name_key`, the name casefolded).

Deleting a space deletes it and its links and nothing else. A store that removes a
thing removes the thing's links in the same transaction (`unlink`); a link whose thing
is gone all the same is removed by whoever meets it (`forget`).

What a delete or an edit takes away is overwritten in the file (``secure_delete``); a
write-ahead log the file keeps is the caller's to empty
(`storage.empty_write_ahead_log`). The tables are made when missing.
"""

import sqlite3
from collections.abc import Iterable, Iterator, Sequence
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from ..storage import APP_DB_PATH

ACTIVE = "active"
ARCHIVED = "archived"
KINDS = ("memory", "person", "file")
BY = ("person", "splash")  # who filed a thing: the person by hand, or Splash
MOST_NAME_CHARS = 60
MOST_DESCRIPTION_CHARS = 500

LINKS = "space_links"  # the table of the links, which other stores' deletes look for


class Taken(Exception):
    """Another space has that name, in any case."""


class Changed(Exception):
    """The space is not as it was read: changed, archived, gone, or the thing is
    already in it (or not in it)."""


@dataclass(frozen=True)
class Space:
    id: int
    name: str
    description: str
    state: str
    made_at: str
    changed_at: str

    @property
    def archived(self) -> bool:
        return self.state == ARCHIVED


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="microseconds")


@contextmanager
def _connect(path: Path) -> Iterator[sqlite3.Connection]:
    """Open the spaces, making their tables when missing; what a statement deletes or
    overwrites is overwritten with zeros in the file (``secure_delete``)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA secure_delete = ON")
        db.execute("""
            CREATE TABLE IF NOT EXISTS spaces (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                name_key TEXT NOT NULL UNIQUE,
                description TEXT NOT NULL DEFAULT '',
                state TEXT NOT NULL DEFAULT 'active'
                    CHECK (state IN ('active', 'archived')),
                made_at TEXT NOT NULL,
                changed_at TEXT NOT NULL
            )
        """)
        db.execute(f"""
            CREATE TABLE IF NOT EXISTS {LINKS} (
                space_id INTEGER NOT NULL REFERENCES spaces(id),
                kind TEXT NOT NULL CHECK (kind IN ('memory', 'person', 'file')),
                thing TEXT NOT NULL,
                filed_by TEXT NOT NULL CHECK (filed_by IN ('person', 'splash')),
                filed_at TEXT NOT NULL,
                PRIMARY KEY (space_id, kind, thing)
            )
        """)
        db.execute(
            f"CREATE INDEX IF NOT EXISTS idx_space_links_thing ON {LINKS}(kind, thing)"
        )
        yield db


def _space(row: sqlite3.Row) -> Space:
    return Space(
        id=row["id"],
        name=row["name"],
        description=row["description"],
        state=row["state"],
        made_at=row["made_at"],
        changed_at=row["changed_at"],
    )


def _controls(text: str, *, allowed: str = "") -> bool:
    """Whether `text` holds a control character other than those `allowed`."""
    return any((ord(c) < 32 or 127 <= ord(c) < 160) and c not in allowed for c in text)


def name_of(text: object) -> str | None:
    """A space's name as it is kept: the words trimmed, 1 to `MOST_NAME_CHARS`
    characters on one line with no control character; None for any other."""
    if not isinstance(text, str):
        return None
    name = text.strip()
    if not name or len(name) > MOST_NAME_CHARS or _controls(name):
        return None
    return name


def description_of(text: object) -> str | None:
    """A space's description as it is kept: the words trimmed, at most
    `MOST_DESCRIPTION_CHARS` characters (none is a description too), lines allowed, no
    other control character; None for any other."""
    if not isinstance(text, str):
        return None
    description = text.strip()
    if len(description) > MOST_DESCRIPTION_CHARS or _controls(
        description, allowed="\n"
    ):
        return None
    return description


def make(name: str, description: str, *, path: Path = APP_DB_PATH) -> Space:
    """A new space, active, with the name and description as given (`name_of`,
    `description_of`); `Taken` when another space has the name, in any case."""
    now = _now()
    try:
        with _connect(path) as db:
            row = db.execute(
                "INSERT INTO spaces (name, name_key, description, state, made_at, "
                "changed_at) VALUES (?, ?, ?, ?, ?, ?) RETURNING *",
                (name, name.casefold(), description, ACTIVE, now, now),
            ).fetchone()
    except sqlite3.IntegrityError:
        raise Taken(name) from None
    return _space(row)


def get(space_id: int, *, path: Path = APP_DB_PATH) -> Space | None:
    if not path.exists():
        return None
    with _connect(path) as db:
        row = db.execute("SELECT * FROM spaces WHERE id = ?", (space_id,)).fetchone()
    return _space(row) if row is not None else None


def every(*, path: Path = APP_DB_PATH) -> list[Space]:
    """Every space, the most recently changed first."""
    if not path.exists():
        return []
    with _connect(path) as db:
        rows = db.execute("SELECT * FROM spaces ORDER BY changed_at DESC, id DESC")
        return [_space(row) for row in rows]


def _changed(
    db: sqlite3.Connection, space: Space, sets: str, values: tuple
) -> sqlite3.Row:
    """Inside a transaction: `sets` set on the space, and its changed moment, while it
    is still the version `space`; the row after. `Changed` when it is not."""
    row = db.execute(
        f"UPDATE spaces SET {sets}, changed_at = ? WHERE id = ? AND changed_at = ? "
        "RETURNING *",
        (*values, _now(), space.id, space.changed_at),
    ).fetchone()
    if row is None:
        raise Changed(space.id)
    return row


def edit(
    space: Space, name: str, description: str, *, path: Path = APP_DB_PATH
) -> Space:
    """The space, the version `space`, given the name and the description; `Taken`
    when another space has the name, `Changed` when the space is not that version."""
    try:
        with _connect(path) as db:
            row = _changed(
                db,
                space,
                "name = ?, name_key = ?, description = ?",
                (name, name.casefold(), description),
            )
    except sqlite3.IntegrityError:
        raise Taken(name) from None
    return _space(row)


def set_state(space: Space, state: str, *, path: Path = APP_DB_PATH) -> Space:
    """The space, the version `space`, archived or brought back (`state`); `Changed`
    when it is not that version or already in that state."""
    if space.state == state:
        raise Changed(space.id)
    with _connect(path) as db:
        return _space(_changed(db, space, "state = ?", (state,)))


def delete(space: Space, *, path: Path = APP_DB_PATH) -> None:
    """The space, the version `space`, and its links deleted, overwritten in the file;
    `Changed` when it is not that version."""
    with _connect(path) as db:
        gone = db.execute(
            "DELETE FROM spaces WHERE id = ? AND changed_at = ?",
            (space.id, space.changed_at),
        ).rowcount
        if not gone:
            raise Changed(space.id)
        db.execute(f"DELETE FROM {LINKS} WHERE space_id = ?", (space.id,))


def file(
    space_id: int, kind: str, thing: str, *, by: str, path: Path = APP_DB_PATH
) -> Space:
    """The thing filed into the space, by `by`; the space after (filing changes it).
    `Changed` when the space is gone or archived, or the thing is in it already."""
    now = _now()
    with _connect(path) as db:
        row = db.execute(
            "UPDATE spaces SET changed_at = ? WHERE id = ? AND state = ? RETURNING *",
            (now, space_id, ACTIVE),
        ).fetchone()
        if row is None:
            raise Changed(space_id)
        added = db.execute(
            f"INSERT INTO {LINKS} (space_id, kind, thing, filed_by, filed_at) "
            "VALUES (?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
            (space_id, kind, thing, by, now),
        ).rowcount
        if not added:  # the raise rolls the change of the space back
            raise Changed(space_id)
    return _space(row)


def unfile(space_id: int, kind: str, thing: str, *, path: Path = APP_DB_PATH) -> Space:
    """The thing taken out of the space (archived or not); the space after. `Changed`
    when the space is gone or the thing is not in it."""
    with _connect(path) as db:
        gone = db.execute(
            f"DELETE FROM {LINKS} WHERE space_id = ? AND kind = ? AND thing = ?",
            (space_id, kind, thing),
        ).rowcount
        row = db.execute(
            "UPDATE spaces SET changed_at = ? WHERE id = ? RETURNING *",
            (_now(), space_id),
        ).fetchone()
        if not gone or row is None:  # the raise rolls the change back
            raise Changed(space_id)
    return _space(row)


def add(
    space_id: int,
    things: Sequence[tuple[str, str]],
    *,
    by: str,
    path: Path = APP_DB_PATH,
) -> list[tuple[str, str]]:
    """Each thing of `things` (kind, thing) that is not in the space yet filed into it,
    by `by`, in one transaction that holds the write lock from its first read, so no
    other filing lands between what is read and what is written (one that did would be
    passed over, never an error); the ones filed, in the order given (none when every
    one is in it already: nothing is written then). `Changed` when the space is gone or
    archived, whether or not the things are in it already: nothing is filed."""
    now = _now()
    with _connect(path) as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT state FROM spaces WHERE id = ?", (space_id,)
        ).fetchone()
        if row is None or row["state"] != ACTIVE:
            raise Changed(space_id)
        held = {
            (row["kind"], row["thing"])
            for row in db.execute(
                f"SELECT kind, thing FROM {LINKS} WHERE space_id = ?", (space_id,)
            )
        }
        new = [thing for thing in dict.fromkeys(things) if thing not in held]
        if not new:
            return []
        db.execute("UPDATE spaces SET changed_at = ? WHERE id = ?", (now, space_id))
        filed = [
            (kind, thing)
            for kind, thing in new
            if db.execute(
                f"INSERT INTO {LINKS} (space_id, kind, thing, filed_by, filed_at) "
                "VALUES (?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
                (space_id, kind, thing, by, now),
            ).rowcount
        ]
    return filed


def place(
    kind: str,
    thing: str,
    space_ids: Sequence[int],
    *,
    before: Sequence[int],
    by: str,
    path: Path = APP_DB_PATH,
) -> tuple[list[int], list[int]]:
    """The thing put in exactly the spaces `space_ids`, in one transaction that holds
    the write lock from its first read. Check the membership the chooser opened on
    (`before`) under that lock, including archived spaces. Return the spaces filed
    into in order, and those left by id. Raise `Changed` without writing if the set
    differs or a new destination is gone or archived."""
    now = _now()
    with _connect(path) as db:
        db.execute("BEGIN IMMEDIATE")
        held = {
            row["space_id"]
            for row in db.execute(
                f"SELECT space_id FROM {LINKS} WHERE kind = ? AND thing = ?",
                (kind, thing),
            )
        }
        if held != set(before):
            raise Changed((kind, thing))
        wanted = list(dict.fromkeys(space_ids))
        out = sorted(held - set(wanted))
        into = []
        for space_id in (each for each in wanted if each not in held):
            row = db.execute(
                "UPDATE spaces SET changed_at = ? WHERE id = ? AND state = ? "
                "RETURNING id",
                (now, space_id, ACTIVE),
            ).fetchone()
            if row is None:  # the raise rolls every change before it back
                raise Changed(space_id)
            if db.execute(
                f"INSERT INTO {LINKS} (space_id, kind, thing, filed_by, filed_at) "
                "VALUES (?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
                (space_id, kind, thing, by, now),
            ).rowcount:
                into.append(space_id)
        for space_id in out:
            db.execute(
                f"DELETE FROM {LINKS} WHERE space_id = ? AND kind = ? AND thing = ?",
                (space_id, kind, thing),
            )
            db.execute("UPDATE spaces SET changed_at = ? WHERE id = ?", (now, space_id))
    return into, out


def links(*, path: Path = APP_DB_PATH) -> list[tuple[int, str, str]]:
    """Every link, as (space id, kind, thing), the most recently filed first."""
    if not path.exists():
        return []
    with _connect(path) as db:
        rows = db.execute(
            f"SELECT space_id, kind, thing FROM {LINKS} "
            "ORDER BY filed_at DESC, space_id, kind, thing"
        )
        return [(row["space_id"], row["kind"], row["thing"]) for row in rows]


def forget(things: Iterable[tuple[str, str]], *, path: Path = APP_DB_PATH) -> int:
    """The links of each (kind, thing) of `things` removed, from every space: for
    things that are gone. How many went."""
    wanted = list(things)
    if not wanted or not path.exists():
        return 0
    with _connect(path) as db:
        return sum(
            db.execute(
                f"DELETE FROM {LINKS} WHERE kind = ? AND thing = ?", pair
            ).rowcount
            for pair in wanted
        )


def unlink(db: sqlite3.Connection, kind: str, things: Iterable[str]) -> None:
    """Inside another store's transaction on the app's database file: the links of the
    things of `kind` that store removes, removed with them. Nothing while that file has
    no spaces (another database, such as an eval's in-memory one)."""
    if not db.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (LINKS,)
    ).fetchone():
        return
    db.executemany(
        f"DELETE FROM {LINKS} WHERE kind = ? AND thing = ?",
        [(kind, str(thing)) for thing in things],
    )
