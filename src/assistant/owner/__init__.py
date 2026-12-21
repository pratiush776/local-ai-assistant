"""About me. Only an explicit instruction or a UI approval crosses to disk."""

import hashlib
import threading
from dataclasses import dataclass, field
from pathlib import Path
from uuid import uuid4

from assistant import volatile
from assistant.storage import empty_write_ahead_log
from assistant.today import daily
from assistant.today.live import desktop_name

from . import extract, reflection, store
from .extract import declines as declines


@dataclass
class _Session:
    pending: dict[str, dict] = field(default_factory=dict)
    # The previous greeting is needed only while its Undo receipt is live.
    undo: dict[str, tuple[int, str]] = field(default_factory=dict)
    dismissed: set[bytes] = field(default_factory=set)


_sessions: dict[Path, _Session] = {}
_lock = threading.RLock()


def _personal(path: Path):
    return (
        volatile.current.get() is None
        and not isinstance(path, volatile.PrivatePath)
        and path.exists()
    )


def _key(text: str) -> bytes:
    return hashlib.sha256(" ".join(text.casefold().split()).encode()).digest()


def _items(path: Path, thread_id=None) -> list[dict]:
    if not _personal(path):
        return []
    from .proposals import evidence

    with _lock, daily.connect(path) as db:
        state = _sessions.get(path, _Session())
        notes = []
        for row in store.approved(db):
            if thread_id is not None and row["thread_id"] != thread_id:
                continue
            if passages := evidence(db, row["id"]):
                row["evidence"] = passages
            previous = state.undo.get(row["id"])
            row["undoable"] = bool(previous and previous[0] == row["revision"])
            notes.append(row)
        if thread_id is not None:
            notes.extend(reflection._notes(db, thread_id))
            notes.extend(
                dict(row)
                for row in state.pending.values()
                if row["thread_id"] == thread_id
            )
        return notes


def saved(path: Path) -> list[dict]:
    return _items(path)


def review(path: Path, thread_id: str) -> list[dict]:
    return _items(path, thread_id)


def _declined(db, thread_id):
    return store.exists(db, "owner_declined") and bool(
        db.execute(
            "SELECT 1 FROM owner_declined WHERE thread_id=?", (thread_id,)
        ).fetchone()
    )


def declined(path: Path, thread_id: str) -> bool:
    """The opt-out lasts for the entire intro, even across a restart."""
    if not _personal(path):
        return False
    with daily.connect(path) as db:
        return _declined(db, thread_id)


def context(path: Path) -> list[dict]:
    """Expose only confirmed, current wording. Evidence stays out of prompts."""
    if not _personal(path):
        return []
    with daily.connect(path) as db:
        return [
            {"kind": row["kind"], "text": row["text"]}
            for row in store.approved(db, for_context=True)
        ]


def _proposal(p, thread_id, turn_id, stamp):
    return dict(
        id="owner-" + uuid4().hex,
        kind=p.kind,
        text=p.text,
        source=p.source,
        state="pending",
        revision=1,
        approval="direct" if p.direct else "pending",
        confidence="explicit" if p.direct else "proposed",
        observed_at=stamp,
        thread_id=thread_id,
        turn_id=turn_id,
        memory_id=None,
        spaces=[],
        undoable=False,
        **store.details(p.kind),
    )


def collect(path: Path, thread_id: str, turn_id: str, text: str) -> None:
    """Run once on the intro worker after the response. Never hold a lock during inference."""
    if not text or not _personal(path):
        return
    with _lock, daily.connect(path, write=True) as db:
        passage = store.claim(db, thread_id, turn_id, text)
        if not passage:
            return
        state = _sessions.setdefault(path, _Session())
        if declines(text):
            reflection.erase(db, thread_id)
            # Retain only the opt-out, never the wording of a declined detail.
            db.execute(
                "CREATE TABLE IF NOT EXISTS owner_declined(thread_id TEXT PRIMARY KEY)"
            )
            db.execute("INSERT OR IGNORE INTO owner_declined VALUES(?)", (thread_id,))
            state.pending = {
                k: v for k, v in state.pending.items() if v["thread_id"] != thread_id
            }
            return
        direct_only = _declined(db, thread_id)
        version = store.greeting_revision(db)
        old_name = desktop_name(db)
    for choices in extract.batches(text, direct_only=direct_only):
        with _lock:
            if _sessions.get(path) is not state:
                return
            pending = dict(state.pending)
            undo = dict(state.undo)
            # Recheck the exact source in the same transaction as any write.
            direct = choices[0].direct
            connection = store.write(path) if direct else daily.connect(path)
            with connection as db:
                current = store.source(db, thread_id, turn_id)
                if not current or current["text"] != text:
                    return
                if not direct and _declined(db, thread_id):
                    return
                known = {_key(row["text"]) for row in store.approved(db)}
                for choice in choices:
                    key = _key(choice.text)
                    if (
                        key in known
                        or extract.empty_thought(choice.text)
                        or choice.source not in text
                        or choice.text not in choice.source
                        or (not choice.direct and key in state.dismissed)
                    ):
                        continue
                    if choice.kind == "name":
                        if version != store.greeting_revision(
                            db
                        ) or old_name != desktop_name(db):
                            continue
                        if not choice.direct and old_name:
                            continue
                        pending = {
                            k: v for k, v in pending.items() if v["kind"] != "name"
                        }
                    note = _proposal(choice, thread_id, turn_id, current["created_at"])
                    if choice.direct:
                        try:
                            ident = store.persist(db, note, choice.text)
                        except ValueError:
                            continue  # identical wording already in Knowledge
                        revision = (
                            store.greeting_revision(db) if ident == store.NAME else 1
                        )
                        undo[ident] = (
                            revision,
                            old_name if ident == store.NAME else "",
                        )
                        pending = {
                            k: v for k, v in pending.items() if _key(v["text"]) != key
                        }
                    elif not any(_key(v["text"]) == key for v in pending.values()):
                        pending[note["id"]] = note
                    known.add(key)
            state.pending, state.undo = pending, undo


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


def save_intro(path: Path, thread_id: str, notes: list[dict]) -> None:
    """Commit one reviewed selection, sourcing each field from the same introduction."""
    if not _personal(path):
        raise LookupError("Introduction unavailable.")
    if not notes:
        return
    with _lock, store.write(path) as db:
        if _declined(db, thread_id):
            raise LookupError("Note taking declined.")
        known = {_key(n["text"]) for n in store.approved(db) if n["kind"] != "name"}
        accepted = set()
        for item in notes:
            kind, turn = item.get("kind"), item.get("turn_id")
            if (
                not isinstance(kind, str)
                or kind not in reflection.KINDS
                or not turn
                or not isinstance(turn, str)
            ):
                raise ValueError("Choose a valid introductory note.")
            text = _wording(item, item)
            passage = store.source(db, thread_id, turn)
            if not passage or text not in passage["text"]:
                raise LookupError("Note source changed.")
            if declines(passage["text"]) or extract.sensitive(text):
                raise ValueError("Choose a different detail.")
            start = passage["text"].index(text)
            reflection.exclude(db, thread_id, passage["id"], start, start + len(text))
            key = _key(text)
            accepted.add(key)
            if kind == "name":
                if desktop_name(db) == text:
                    continue
            elif (
                key in known
                or db.execute(
                    "SELECT 1 FROM memories WHERE essence=?", (text,)
                ).fetchone()
            ):
                continue
            choice = extract.Proposal(kind, text, text)
            note = _proposal(choice, thread_id, turn, passage["created_at"])
            store.persist(db, note, text)
            known.add(key)
        state = _sessions.get(path)
    if state:
        with _lock:
            state.pending = {
                ident: row
                for ident, row in state.pending.items()
                if row["thread_id"] != thread_id or _key(row["text"]) not in accepted
            }


def act(path: Path, ident: str, body: dict) -> None:
    """Fail closed on stale revisions, including changes through ordinary Knowledge."""
    if not _personal(path):
        raise LookupError("Note unavailable.")
    action = body.get("action")
    if type(body.get("revision")) is not int:
        raise ValueError("Missing note revision.")
    with _lock:
        if ident.startswith("review-"):
            reflection.act(path, ident, body)
            return
        state = _sessions.setdefault(path, _Session())
        draft = state.pending.get(ident)
        if draft:
            if draft["revision"] != body["revision"]:
                raise LookupError("Note changed.")
            if action == "dismiss":
                state.dismissed.add(_key(draft["text"]))
            elif action in ("save", "edit"):
                with store.write(path) as db:
                    if not store.source(db, draft["thread_id"], draft["turn_id"]) or (
                        draft["kind"] == "name" and desktop_name(db)
                    ):
                        raise LookupError("Note changed.")
                    store.persist(db, draft, _wording(draft, body))
            else:
                raise ValueError("Choose save or dismiss.")
            del state.pending[ident]
            return
        with store.write(path) as db:
            note = next((n for n in store.approved(db) if n["id"] == ident), None)
            if not note or note["revision"] != body["revision"]:
                raise LookupError("Note changed.")
            if action == "link":
                store.link(db, note, body.get("space_id"))
                return
            if action == "edit" and "text" in body:
                text = _wording(note, body)
            elif action == "forget":
                text = ""
            elif action == "undo":
                previous = state.undo.get(ident)
                if not previous or previous[0] != note["revision"]:
                    raise LookupError("Undo expired.")
                text = previous[1]
            else:
                raise ValueError("Choose edit or forget.")
            store.change(db, note, text, undo=action == "undo")
        state.undo.pop(ident, None)
        state.dismissed.add(_key(note["text"]))
    empty_write_ahead_log(path)


def dropped(path: Path, thread_id: str) -> None:
    """History deletion keeps approved knowledge, without its quoted passage."""
    if not _personal(path):
        return
    with _lock, daily.connect(path, write=True) as db:
        state = _sessions.get(path)
        if state:
            state.pending = {
                k: v for k, v in state.pending.items() if v["thread_id"] != thread_id
            }
        reflection.erase(db, thread_id)
        if store.exists(db, "portrait_sources"):
            db.execute("DELETE FROM portrait_sources WHERE thread_id=?", (thread_id,))
        if store.exists(db, "owner_processed"):
            db.execute("DELETE FROM owner_processed WHERE thread_id=?", (thread_id,))
        if store.exists(db, "owner_declined"):
            db.execute("DELETE FROM owner_declined WHERE thread_id=?", (thread_id,))
        if store.exists(db, "owner_notes"):
            if state:
                for row in db.execute(
                    "SELECT id FROM owner_notes WHERE thread_id=?", (thread_id,)
                ):
                    state.undo.pop(row[0], None)
            db.execute(
                """UPDATE owner_notes SET thread_id=NULL,turn_id=NULL,source=''
                WHERE thread_id=?""",
                (thread_id,),
            )


def close(path: Path) -> None:
    with _lock:
        _sessions.pop(path, None)
