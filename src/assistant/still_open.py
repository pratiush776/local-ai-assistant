"""What is still open between Splash and the person, brought up when there is time for it.

What they want to do, decide or talk about some other time is a note about them like any
other, of the kind ``open`` (`agent.notes`, `assistant.owner`). `offer` says when one is
brought up again: in front of the first message of a chat, when that message shows that
they have nothing special in mind, stands one line that names the thing and asks the
model to offer it. When they picked one themselves (`TALK_ABOUT`), the line says how to
begin (`PICKED`). It is a note of the turn (`builder.NOTEPAD`) whose ``offered`` is the
id of the note it is about. That is also the only place where it stands which one was
brought up, and when: the line of a note the person erases or corrects goes with its
words (`memory.store.forget_offers`).

Whether there is room is told by examples: how much nearer a message is to those of
somebody with nothing special in mind (`ROOM`) than to everything else people begin with
(`ELSE`). The examples, `LEAD` and the prefix were measured together, with the small
embedding model."""

import functools
import logging
import sqlite3
import threading
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import numpy as np

from assistant import clock, volatile
from assistant.context.history import local_time
from assistant.conversations import store as conversations
from assistant.knowledge import rag
from assistant.owner import store as owner
from assistant.tools import when

log = logging.getLogger(__name__)
log.addFilter(volatile.public_record)

MOST_CHARS = 200  # a longer message has something in mind
# How a message begins that the page writes when they pick one of these things on Today,
# and the line in front of it. Without the line the model looked the thing up first and
# then began with what it has no note of; with it none of sixteen answers did.
TALK_ABOUT = "Let's talk about this:"
PICKED = (
    "They have time for this now. Ask them one short question about it, without looking "
    "anything up"
)
QUIET_DAYS = timedelta(days=3)  # how long one is left alone after it was offered
LINE = (
    "They have time now. {when} they said this is still open: {text}. Offer it in one "
    "sentence"
)

ROOM = (
    "I'm bored.",
    "What should I do tonight?",
    "I have an hour free.",
    "Nothing special, I just wanted to say hi.",
    "I don't know what to do with myself today.",
    "Any ideas what I could do now?",
    "I have nothing planned for the weekend.",
    "I finished early today, what now?",
)
ELSE = (
    "How do I cook rice?",
    "Remind me to call the dentist tomorrow.",
    "What's the weather like?",
    "Write an email to my boss.",
    "I feel awful today.",
    "I had a great day at work.",
    "Good night.",
    "Tell me a joke.",
    "My mother is ill.",
    "What's on my calendar tomorrow?",
    "Who won the match last night?",
    "I argued with my friend.",
    "Can you explain how taxes work?",
    "I'm so tired.",
    "Move my appointment to Friday.",
    "Did anyone write to me?",
    "What did I want to come back to?",
    "What is still open?",
)
LEAD = 0.04  # there is room when a message is nearer to `ROOM` by more than this
# The most a message waits for that. It takes a few milliseconds, but for a small model
# that is still starting, or hangs.
WAIT_SECONDS = 1.0


def offer(thread_id: str | None, said: str, *, db_path: Path) -> dict | None:
    """What stands in front of the message `said`, the first of the chat `thread_id`
    (None: of a chat still to begin), as the data of its note (`builder.NOTEPAD`). None
    when nothing is brought up: in a private chat, in the chat of a first meeting, later
    in a chat, with nothing open that was not offered lately, or with no room for it."""
    said = said.strip()
    picked = said.startswith(TALK_ABOUT)
    if volatile.current.get() is not None or not said:
        return None
    if len(said) > MOST_CHARS and not picked:
        return None
    with conversations.connect(db_path) as db:
        if not _begins(db, thread_id):
            return None
        note = _picked(db, said) if picked else _next(db)
    if note is None:
        return None
    if picked:
        return {"text": PICKED, "closing": False, "offered": note["id"]}
    if not _room(said):  # last: only this costs anything
        return None
    told = _when(local_time(note["observed_at"]).date())
    line = LINE.format(when=told, text=_words(note["text"]))
    return {"text": line, "closing": False, "offered": note["id"]}


def _begins(db: sqlite3.Connection, thread_id: str | None) -> bool:
    """Whether the next message is the first of an ordinary chat."""
    return not db.execute(
        "SELECT EXISTS (SELECT 1 FROM meeting_threads WHERE thread_id = :chat) "
        "OR EXISTS (SELECT 1 FROM thread_entries WHERE thread_id = :chat "
        "AND kind = 'user')",
        {"chat": thread_id},
    ).fetchone()[0]


def _open(db: sqlite3.Connection) -> list[dict]:
    """What is still open, the newest first."""
    return [n for n in owner.approved(db, for_context=True) if n["kind"] == "open"]


def _picked(db: sqlite3.Connection, said: str) -> dict | None:
    """The open thing that `said` names, as the page writes it."""
    named = _words(said.removeprefix(TALK_ABOUT))
    return next((note for note in _open(db) if _words(note["text"]) == named), None)


def _words(text: str) -> str:
    return " ".join(text.split()).rstrip(".")


def _next(db: sqlite3.Connection) -> dict | None:
    """The open thing to bring up: the newest that never was, else the one that was the
    longest ago; none that was in the last `QUIET_DAYS`."""
    notes = _open(db)
    if not notes:
        return None
    offered = dict(
        db.execute(
            "SELECT json_extract(payload, '$.data.offered') AS note, MAX(created_at) "
            "FROM thread_entries WHERE kind = 'note' AND note IS NOT NULL GROUP BY note"
        ).fetchall()
    )
    since = (datetime.now(UTC) - QUIET_DAYS).isoformat()
    rested = [n for n in notes if offered.get(n["id"], "") < since]
    # of those never offered the first, which is the newest
    return min(rested, key=lambda n: offered.get(n["id"], ""), default=None)


def _when(day: date) -> str:
    """The day they said it, as one says it now."""
    ago = (date.fromisoformat(clock.today()) - day).days
    if ago <= 0:
        return "Earlier today"
    if ago == 1:
        return "Yesterday"
    # %A is English: no locale is set
    return f"On {day:%A}" if ago < 7 else f"On {when.month_day(day)}"


# ---------- whether there is room ----------


def _room(said: str) -> bool:
    """Whether they have nothing special in mind. False also when that can not be told
    within `WAIT_SECONDS`, which is logged: the message goes on without it."""
    told = []

    def tell() -> None:
        try:
            told.append(_lead(said) > LEAD)
        except Exception:
            log.exception("whether there is room for something open could not be told")

    asked = threading.Thread(target=tell, name="room", daemon=True)
    asked.start()
    asked.join(WAIT_SECONDS)
    if asked.is_alive():
        log.warning("whether there is room for something open was not told in time")
    return told == [True]


def _lead(said: str) -> float:
    """How much nearer the message is to `ROOM` than to `ELSE`: of each the mean of the
    two nearest."""
    [vector] = _vectors((said,))
    room, other = (np.sort(side @ vector)[-2:].mean() for side in _examples())
    return float(room - other)


@functools.cache
def _examples() -> tuple[np.ndarray, np.ndarray]:
    """The vectors of `ROOM` and of `ELSE`, made once. A failure is not kept."""
    found = _vectors(ROOM + ELSE)
    return found[: len(ROOM)], found[len(ROOM) :]


def _vectors(texts: tuple[str, ...]) -> np.ndarray:
    """One row a text, of unit length."""
    found = rag.embed(list(texts), "classification")
    return found / np.linalg.norm(found, axis=1, keepdims=True)
