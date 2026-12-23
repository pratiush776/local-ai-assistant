"""What Splash knows about the person: notes they told it or said yes to, in Knowledge →
About me.

A message changes them whole and at once (`tell`), and what it changed can be taken back
whole (`untell`). What a message took out for that is kept in memory alone, until the app
ends: words the person wanted gone are never written down again to undo that. So is what they
tick off by hand of what is still open (`act`)."""

import logging
import sqlite3
import threading
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from uuid import uuid4

from assistant import volatile
from assistant.memory import store as memory
from assistant.storage import empty_write_ahead_log
from assistant.today import daily
from assistant.today.live import desktop_name

from . import extract, store

log = logging.getLogger(__name__)
log.addFilter(volatile.public_record)


@dataclass
class _Out:
    """What a message took out of the notes: their rows (`store.remove`), and the name
    `called` took the place of (None: the message changed no name, or gave the first),
    as its note stood. `called` is "" when the name only went."""

    thread_id: str
    notes: list[dict[str, list[dict]]] = field(default_factory=list, repr=False)
    name: dict | None = field(default=None, repr=False)
    called: str = field(default="", repr=False)


# By the turn of the message, for each database.
_out: dict[Path, dict[str, _Out]] = {}
# What they ticked off, by the note's id: its rows (`store.remove`).
_done: dict[Path, dict[str, dict[str, list[dict]]]] = {}
_lock = threading.RLock()


def _personal(path: Path):
    return (
        volatile.current.get() is None
        and not isinstance(path, volatile.PrivatePath)
        and path.exists()
    )


def saved(path: Path) -> list[dict]:
    if not _personal(path):
        return []
    with daily.connect(path) as db:
        return store.approved(db)


def context(path: Path) -> list[dict]:
    """Expose only confirmed, current wording, and when it was told, newest first.
    Evidence stays out of prompts."""
    if not _personal(path):
        return []
    with daily.connect(path) as db:
        return [
            {key: row[key] for key in ("kind", "text", "observed_at")}
            for row in store.approved(db, for_context=True)
        ]


def _wording(note: dict, body: dict):
    text = body.get("text", note.get("text"))
    if (
        not isinstance(text, str)
        or not text.strip()
        or extract.empty_thought(text)
        or not text.isprintable()
        or any(c in text for c in "<>")
    ):
        raise ValueError("Use one line of text.")
    limit = 40 if note["kind"] == "name" else 240
    if len(text.strip()) > limit:
        raise ValueError(f"Use up to {limit} characters.")
    return text.strip()


def act(path: Path, ident: str, body: dict) -> None:
    """Fail closed on stale revisions, including changes through ordinary Knowledge.
    ``done`` takes out something still open that is settled: nothing was wrong with it,
    so its chat gets no mark. ``undone`` puts it back as it was."""
    if not _personal(path):
        raise LookupError("Note unavailable.")
    action = body.get("action")
    if type(body.get("revision")) is not int:
        raise ValueError("Missing note revision.")

    def current(db) -> dict:
        note = next((n for n in store.approved(db) if n["id"] == ident), None)
        if not note or note["revision"] != body["revision"]:
            raise LookupError("Note changed.")
        return note

    if action == "undone":
        _undone(path, ident, body["revision"])
        return
    text, vectors = "", []
    if action == "edit" and "text" in body:
        with daily.connect(path) as db:
            note = current(db)
        text = _wording(note, body)
        if note["id"] != store.NAME:
            vectors = store.vectors([text])  # before the transaction: it takes a while
    elif action not in ("forget", "link", "done"):
        raise ValueError("Choose edit or forget.")
    with _lock, store.write(path) as db:
        note = current(db)
        if action == "link":
            store.link(db, note, body.get("space_id"))
            return
        if action == "done":
            if note["kind"] != "open":
                raise ValueError("Only something still open can be done.")
            _done.setdefault(path, {})[ident] = store.remove(db, note)
        else:
            store.change(db, note, text, *vectors)
    _gone(path, [note] if text != note["text"] else [])


def _undone(path: Path, ident: str, revision: int) -> None:
    with _lock:
        rows = _done.get(path, {}).get(ident)
        if rows is None or rows["owner_notes"][0]["revision"] != revision:
            raise LookupError("Nothing to put back.")
        with store.write(path) as db:
            if store.holds(db, rows["memories"][0]["essence"]):
                raise LookupError("Knowledge holds its words again.")
            store.put_back(db, rows)
        del _done[path][ident]


def _gone(path: Path, notes: Sequence[dict], *, said_in: str | None = None) -> None:
    """After `notes` went, or were given other words: their old ones leave the database's
    log and the text of an open chat (`top.went`)."""
    from assistant.agent import top  # it reads the notes with this module

    top.went(notes, said_in=said_in)
    try:
        empty_write_ahead_log(path)
    except (sqlite3.Error, RuntimeError):
        log.exception("the old words of a note are still in the log")


# ---------- what a message changes ----------


def tell(
    path: Path,
    *,
    thread_id: str,
    turn_id: str,
    entry_id: int,
    at: str,
    lines: Sequence[tuple[str, str]],
    wrong: Mapping[str, int],
    name: str | None,
    known: str,
) -> bool:
    """Keep what the person told in a message (the record's entry `entry_id`), in one
    transaction: the notes `wrong` go (by id, with the revision that was read: one
    changed since stays), the `lines` (heading and text) become notes, `name` is what to
    call them, unless they changed it since it was `known`, and the message is marked as
    read. A line Knowledge holds already is not written again. Whether anything changed;
    nothing does when the message is gone."""
    lines = list(dict.fromkeys(lines))
    vectors = store.vectors([text for _, text in lines], lane="background")
    origin = {"thread_id": thread_id, "turn_id": turn_id, "observed_at": at}
    origin |= {"source": "", "approval": "told", "confidence": "explicit"}
    out, went, new = _Out(thread_id), [], 0
    with _lock:
        with store.write(path) as db:
            if not db.execute(
                "SELECT 1 FROM thread_entries WHERE id=?", (entry_id,)
            ).fetchone():
                return False
            going = [
                n for n in store.approved(db) if wrong.get(n["id"]) == n["revision"]
            ]
            for note in going:
                if note["id"] != store.NAME:
                    out.notes.append(store.remove(db, note))
                    went.append(note)
            stands = desktop_name(db) or ""
            if stands != known:
                called = None
            elif name is not None and name.casefold() != stands.casefold():
                called = name
            else:
                called = "" if store.NAME in {n["id"] for n in going} else None
            if called is not None:
                if stands:
                    out.name, out.called = store.name_note(db), called
                    went.append(out.name)
                store.change_name(db, called, origin)
                new += bool(called)
            for (heading, text), vector in zip(lines, vectors, strict=True):
                if not store.holds(db, text):
                    note = {"id": f"told-{uuid4().hex}", "kind": heading, "text": text}
                    store.persist(db, {**note, **origin}, text, vector)
                    new += 1
            db.execute(
                "INSERT OR REPLACE INTO notes_read VALUES (?, ?)", (thread_id, entry_id)
            )
        if went:
            _out.setdefault(path, {})[turn_id] = out
    if went:
        _gone(path, went, said_in=thread_id)
    return bool(went or new)


def noted(path: Path, thread_id: str) -> dict[str, dict]:
    """What the messages of a chat changed in the notes, by turn: the lines they gave
    that stand as they were written, those of something still `open` apart from the
    other `lines`; and how many notes they took out that can be put back, the open
    things they `settled` apart from the others (`out`). Only the turns with any."""
    if not _personal(path):
        return {}
    found: dict[str, dict] = {}

    def of(turn_id: str) -> dict:
        nothing = {"lines": [], "open": [], "out": 0, "settled": 0}
        return found.setdefault(turn_id, nothing)

    with _lock, daily.connect(path) as db:
        if not store.exists(db, "owner_notes"):
            return {}
        for note in reversed(store.approved(db)):  # the oldest first
            if note["thread_id"] == thread_id and note["turn_id"]:
                of_turn = of(note["turn_id"])
                if note["id"] == store.NAME:
                    of_turn["lines"].insert(0, f"You go by {note['text']}")
                else:
                    which = "open" if note["kind"] == "open" else "lines"
                    of_turn[which].append(note["text"])
        name = desktop_name(db)
        for turn_id, out in _out.get(path, {}).items():
            if out.thread_id != thread_id:
                continue
            for rows in out.notes:
                if not store.holds(db, rows["memories"][0]["essence"]):
                    settled = rows["owner_notes"][0]["kind"] == "open"
                    of(turn_id)["settled" if settled else "out"] += 1
            if out.name is not None and out.called == name == "":
                of(turn_id)["out"] += 1
    return found


def untell(
    path: Path, thread_id: str, turn_ids: Collection[str], *, mark: bool
) -> None:
    """Take back what the messages of these turns changed: the notes they gave that stand
    as they were written go, and what they took out is put back as it was, while it is
    still known. With `mark` the person took them back by hand, and the chat, which still
    holds the words, is marked as by `store.change`."""
    if not _personal(path):
        return
    went = []
    with _lock:
        known = _out.get(path, {})
        turns = [
            turn_id
            for turn_id, out in known.items()
            if turn_id in turn_ids and out.thread_id == thread_id
        ]
        outs = [known[turn_id] for turn_id in turns]
        with daily.connect(path) as db:
            if not outs and not store.exists(db, "owner_notes"):
                return
        with store.write(path) as db:
            given = [
                note
                for note in store.approved(db)
                if note["thread_id"] == thread_id and note["turn_id"] in turn_ids
            ]
            for note in given:
                if note["id"] == store.NAME:
                    was = next((o.name for o in outs if o.name is not None), None)
                    store.change_name(db, was["text"] if was else "", was)
                elif mark:
                    store.change(db, note, "")
                else:
                    store.remove(db, note)
                went.append(note)
            for out in outs:
                if out.name is not None and out.called == desktop_name(db) == "":
                    store.change_name(db, out.name["text"], out.name)
                for rows in out.notes:
                    store.put_back(db, rows)
        for turn_id in turns:
            del known[turn_id]
    if went:
        _gone(path, went)


def dropped(path: Path, thread_id: str) -> None:
    """History deletion keeps approved knowledge, without its origin."""
    if not _personal(path):
        return
    with _lock:
        _forget_origin(path, thread_id)
        with daily.connect(path, write=True) as db:
            if store.exists(db, "owner_notes"):
                db.execute(
                    """UPDATE owner_notes SET thread_id=NULL,turn_id=NULL,source=''
                    WHERE thread_id=?""",
                    (thread_id,),
                )


def _forget_origin(path: Path, thread_id: str) -> None:
    """What the chat's messages took out can not be put back any more, and what others
    took out, or the person ticked off, comes back without the chat."""
    outs = _out.get(path, {})
    for turn_id in [t for t, out in outs.items() if out.thread_id == thread_id]:
        del outs[turn_id]
    taken = [*_done.get(path, {}).values()]
    taken += [rows for out in outs.values() for rows in out.notes]
    notes = [row for rows in taken for row in rows["owner_notes"]]
    for note in [*notes, *(out.name for out in outs.values() if out.name)]:
        if note["thread_id"] == thread_id:
            note.update(thread_id=None, turn_id=None, source="")


def find_all(path: Path) -> None:
    """Give the notes with no vector theirs, so that they are found (`store.vectors`)."""
    if not _personal(path):
        return
    with daily.connect(path) as db:
        if not store.exists(db, "owner_notes"):
            return
        blind = db.execute(
            """SELECT m.id, m.essence FROM owner_notes o JOIN memories m
            ON o.memory_id=m.id WHERE m.embedding=zeroblob(length(m.embedding))"""
        ).fetchall()
    vectors = store.vectors([row["essence"] for row in blind], lane="background")
    with daily.connect(path, write=True) as db:
        db.executemany(
            "UPDATE memories SET embedding=? WHERE id=? AND essence=?",
            [
                (vector, row["id"], row["essence"])
                for row, vector in zip(blind, vectors, strict=True)
            ],
        )


def nearest(path: Path, said: str, idents: Collection[str], most: int) -> set[str]:
    """Of the notes `idents`, the `most` that are nearest to what was `said`: none when
    that can not be told."""
    if (vector := store.query(said)) is None:
        return set()
    with memory._connect(path) as db:
        rows = db.execute(
            f"""SELECT o.id, vec_distance_cosine(m.embedding, ?) AS distance
            FROM owner_notes o JOIN memories m ON o.memory_id=m.id
            WHERE o.id IN ({",".join("?" * len(idents))})
            ORDER BY distance NULLS LAST, o.rowid DESC LIMIT ?""",
            (vector, *idents, most),
        ).fetchall()
    return {row["id"] for row in rows}


def close(path: Path) -> None:
    with _lock:
        _out.pop(path, None)
        _done.pop(path, None)
