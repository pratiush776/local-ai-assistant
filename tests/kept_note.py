"""A note about the person, as one they said yes to in a meeting chat is stored."""

from uuid import uuid4

from assistant import owner
from assistant.api import profile
from assistant.conversations import record, store
from assistant.owner import store as notes


def keep(path, text, kind="project", thread_id=None):
    """Say `text` in `thread_id` (a meeting chat of its own when None) and keep it. The
    note as About me shows it."""
    profile.prepare(path)
    thread_id = thread_id or store.create_thread(meeting=True, db_path=path)
    turn_id = record.new_turn_id()
    said = record.append_user(thread_id, turn_id, text, surface="web", db_path=path)
    note = {
        "id": "owner-" + uuid4().hex,
        "kind": kind,
        "text": text,
        "source": text,
        "observed_at": said.created_at,
        "approval": "pending",
        "confidence": "proposed",
        "thread_id": thread_id,
        "turn_id": turn_id,
    }
    with notes.write(path) as db:
        ident = notes.persist(db, note, text)
    [kept] = [n for n in owner.saved(path) if n["id"] == ident]
    return kept
