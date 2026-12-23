"""What Splash knows about the person: notes they said yes to, in Knowledge → About me."""

import threading
from pathlib import Path

from assistant import volatile
from assistant.storage import empty_write_ahead_log
from assistant.today import daily

from . import extract, store

# The wording a note had before Splash changed it, with the revision it can be taken
# back from: kept in memory alone, until the app ends.
_undo: dict[Path, dict[str, tuple[int, str]]] = {}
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
    with _lock, daily.connect(path) as db:
        undo = _undo.get(path, {})
        notes = store.approved(db)
        for note in notes:
            previous = undo.get(note["id"])
            note["undoable"] = bool(previous and previous[0] == note["revision"])
        return notes


def context(path: Path) -> list[dict]:
    """Expose only confirmed, current wording. Evidence stays out of prompts."""
    if not _personal(path):
        return []
    with daily.connect(path) as db:
        return [
            {"kind": row["kind"], "text": row["text"]}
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
    """Fail closed on stale revisions, including changes through ordinary Knowledge."""
    if not _personal(path):
        raise LookupError("Note unavailable.")
    action = body.get("action")
    if type(body.get("revision")) is not int:
        raise ValueError("Missing note revision.")
    with _lock:
        undo = _undo.get(path, {})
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
                previous = undo.get(ident)
                if not previous or previous[0] != note["revision"]:
                    raise LookupError("Undo expired.")
                text = previous[1]
            else:
                raise ValueError("Choose edit or forget.")
            store.change(db, note, text, undo=action == "undo")
        undo.pop(ident, None)
    empty_write_ahead_log(path)


def dropped(path: Path, thread_id: str) -> None:
    """History deletion keeps approved knowledge, without its quoted passage."""
    if not _personal(path):
        return
    with _lock, daily.connect(path, write=True) as db:
        if not store.exists(db, "owner_notes"):
            return
        undo = _undo.get(path, {})
        for row in db.execute(
            "SELECT id FROM owner_notes WHERE thread_id=?", (thread_id,)
        ):
            undo.pop(row[0], None)
        db.execute(
            """UPDATE owner_notes SET thread_id=NULL,turn_id=NULL,source=''
            WHERE thread_id=?""",
            (thread_id,),
        )


def close(path: Path) -> None:
    with _lock:
        _undo.pop(path, None)
