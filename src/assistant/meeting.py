"""The talk in which Splash gets to know the person: an ordinary chat that Splash leads,
with a paper beside it that fills up with what they tell it, and that they keep or not.

Here is what is particular to that chat: where the meeting stands (`State`), the line it
opens with (`hello`), the section it adds to what the model reads first (`section`), the
paper, what is still missing on it (`notepad`) and its end (`keep`). The lines themselves
are taken as in every chat (`assistant.notebook`). No code here reads the
person's words for their meaning: the model leads the talk, and code counts the headings
that have no line.

Nothing on the paper is knowledge. It is in no request but the notes' own, and becomes a
note about the person (`assistant.owner`) only when they keep it. Its lines go with the
chat, and with the message they were taken from.

At most one meeting is open. Its state is a row that only a personal database has
(`prepare`): elsewhere there is none, and every function here finds nothing."""

import logging
import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from assistant import volatile
from assistant.agent import notes
from assistant.context import builder
from assistant.conversations import record
from assistant.conversations import store as conversations
from assistant.owner import store as owner
from assistant.storage import empty_write_ahead_log
from assistant.today.live import desktop_name

log = logging.getLogger(__name__)
log.addFilter(volatile.public_record)

# Where the meeting stands: never begun, open, ended by a choice about the notes, or
# passed over.
NEW, TALKING, DONE, SKIPPED = "new", "talking", "done", "skipped"
TITLE = "Getting to know you"
QUESTION = "Should I keep these?"

HELLO = "Hi, I'm Splash. What should I call you?"
HELLO_NAMED = "Hi {name}. Let's get to know each other. What's on your mind these days?"

# What the talk is to find out, as Splash's instructions and its notepad line say it.
WANTS = {
    "name": "what to call them",
    "mind": "what is on their mind, or what they would like to be different",
    "day": "what a normal day looks like",
    "way": "whether they like things said gently or straight out",
}
MISSING = "Still missing on your notepad: {wants}"
CLOSE = (
    "Your notepad has what it needs. Finish what you two are on. When that is settled, "
    "and you have not done it yet, close the talk in two sentences: the one thing you "
    "would pick up with them next time, and that they can talk to you any time"
)
MOST_MESSAGES = 12  # of the person's: after them the talk is brought to its end

FIRST_HEADING = "This is your first talk with them"
LATER_HEADING = "This is the talk in which you get to know them"
SECTION = """\
{heading}
{opened}, and you have asked {asked}. You lead this talk, the way a good coach leads a first meeting: easy, curious, a few minutes long. To find out by the end:
{wants}
One at a time, in your own words, each question growing out of what they just said. Two short sentences a turn, the second one your question: they should be talking more than you. Stay a question or two with something that matters to them before you move on. Never ask for what they already told you. If they pass on something, let it go.
If they ask you something, answer it first, honestly, then pick up where you were. What they may want to know: you run on this Mac, and what they say stays on it. The talk is saved as text and goes after 30 days without a message, the sound of their voice is not kept at all. They start a talk with the microphone button and end it there; outside a talk the microphone is off and you hear nothing, there is no word that wakes you. While they are away you keep their reminders and what they asked you to prepare, nothing else. Their email you can read only once they connect Gmail. Only a web search goes out, with the words searched for.
Show them around by doing, once: when something with a day or a time comes up, put it in the calendar, that one thing.
The app keeps the notepad for you: you need no tool for it. They see it fill up, and when the talk is over they choose what stays. In front of their words, in the brackets, the app tells you what is still missing, and when the pad has what it needs. When the talk is over, the app asks them whether to keep the notes: you do not ask that."""
FIRST_OPENED = "They have just opened the app for the first time"
LATER_OPENED = "They want you two to get to know each other"
_TO_FIND_OUT = {
    "name": "what to call them",
    "mind": "what is on their mind these days, or what they would like to be different",
    "day": "what a normal day looks like for them",
    "way": "whether they like things said gently or straight out",
}

# What Splash may call the person it talks with when it does not use their name.
_THEM = frozenset(
    {"i", "me", "myself", "self", "you", "user", "the user", "them", "themselves"}
)

# The kinds the notes about the person had before they took the paper's headings.
_KINDS = {
    "project": "mind",
    "routine": "day",
    "preference": "way",
    "interest": "also",
    "fact": "also",
}


class Closed(Exception):
    """The meeting is not open, or a line is no longer on its paper."""


@dataclass(frozen=True)
class State:
    state: str
    thread_id: str | None  # its chat, while it is open


@dataclass(frozen=True)
class Opening:
    """What the opening of a meeting's chat was made from. It is kept, so the chat
    reads the same for as long as it exists."""

    first: bool  # begun as they opened the app for the first time
    name: str  # what Splash called them then, "" when it did not know

    @property
    def hello(self) -> str:
        return HELLO_NAMED.format(name=self.name) if self.name else HELLO

    @property
    def section(self) -> str:
        asked = "what is on their mind these days" if self.name else WANTS["name"]
        wants = (
            [what for heading, what in _TO_FIND_OUT.items() if heading != "name"]
            if self.name
            else list(_TO_FIND_OUT.values())
        )
        return SECTION.format(
            heading=FIRST_HEADING if self.first else LATER_HEADING,
            opened=FIRST_OPENED if self.first else LATER_OPENED,
            asked=asked,
            wants="\n".join(f"- {what}" for what in wants),
        )


# ---------- where it stands ----------


def prepare(db: sqlite3.Connection, *, known: bool) -> None:
    """In the transaction that makes a personal database ready: the meeting's row,
    `new` for somebody Splash has never met. Who was `known` before (their profile was
    there) is not asked again. The notes about them take the paper's headings."""
    db.execute(
        "INSERT OR IGNORE INTO first_meeting VALUES (1, ?, NULL)",
        (SKIPPED if known else NEW,),
    )
    if owner.exists(db, "owner_notes"):
        owner.prepare(db)
        db.executemany(
            "UPDATE owner_notes SET kind = ? WHERE kind = ?",
            [(kind, was) for was, kind in _KINDS.items()],
        )


def _state(db: sqlite3.Connection) -> State:
    row = db.execute("SELECT state, thread_id FROM first_meeting").fetchone()
    return State(SKIPPED, None) if row is None else State(*row)


def state(path: Path) -> State:
    with conversations.connect(path) as db:
        return _state(db)


def talking(thread_id: str, *, db_path: Path) -> bool:
    """Whether `thread_id` is the chat of the open meeting."""
    return state(db_path) == State(TALKING, thread_id)


def begin(path: Path) -> tuple[str, bool]:
    """The chat of the open meeting, begun now when none is open; and whether it was."""
    with conversations.connect(path) as db:
        db.execute("BEGIN IMMEDIATE")
        was = _state(db)
        if was.state == TALKING:
            return was.thread_id, False
        thread_id = conversations.create_in(db, title=TITLE, meeting=True)
        db.execute(
            "INSERT INTO meeting_openings VALUES (?, ?, ?)",
            (thread_id, was.state == NEW, _known_name(db)),
        )
        _set(db, TALKING, thread_id)
        return thread_id, True


def _known_name(db: sqlite3.Connection) -> str:
    """What Splash calls the person, "" when it does not know."""
    return " ".join((desktop_name(db) or "").split())


def _set(db: sqlite3.Connection, state: str, thread_id: str | None = None) -> None:
    db.execute("UPDATE first_meeting SET state = ?, thread_id = ?", (state, thread_id))


def skip(path: Path) -> str | None:
    """They would rather look around on their own: the meeting is over and its paper
    goes. Its chat, when nobody has said anything in it: that one goes too, which is
    the caller's to do."""
    with conversations.connect(path) as db:
        db.execute("BEGIN IMMEDIATE")
        was = _state(db)
        if was.state not in (NEW, TALKING):
            return None
        _set(db, SKIPPED)
        if was.thread_id is None:
            return None
        _put_away(db, was.thread_id)
        empty = not _messages(db, was.thread_id)
    _erased(path)
    return was.thread_id if empty else None


def deleted(db: sqlite3.Connection, thread_id: str) -> None:
    """In the transaction that deletes a chat, while its entries are there: its paper
    goes, how far its notes were taken, and an open meeting with it. Somebody who never
    said a word is met anew."""
    if _state(db) == State(TALKING, thread_id):
        met = _messages(db, thread_id) or not _opening(db, thread_id).first
        _set(db, SKIPPED if met else NEW)
    _clear(db, thread_id)
    db.execute("DELETE FROM meeting_openings WHERE thread_id = ?", (thread_id,))


def _put_away(db: sqlite3.Connection, thread_id: str) -> None:
    """At the end of a meeting: its paper goes. Its chat is one like any other from here
    on, and what was said in it up to now counts as read: they have chosen what stays of
    that."""
    db.execute("DELETE FROM meeting_lines WHERE thread_id = ?", (thread_id,))
    db.execute(
        "INSERT OR REPLACE INTO notes_read SELECT thread_id, MAX(id) "
        "FROM thread_entries WHERE thread_id = ? GROUP BY thread_id",
        (thread_id,),
    )


def _clear(db: sqlite3.Connection, thread_id: str) -> None:
    for table in ("meeting_lines", "notes_read"):
        db.execute(f"DELETE FROM {table} WHERE thread_id = ?", (thread_id,))


def _erased(path: Path) -> None:
    """After lines went: the old pages of the database leave its log too."""
    try:
        empty_write_ahead_log(path)
    except (sqlite3.Error, RuntimeError):
        log.exception("lines taken off the paper are still in the log")


def _messages(db: sqlite3.Connection, thread_id: str) -> int:
    """How many messages of the person's the chat holds."""
    return db.execute(
        "SELECT COUNT(*) FROM thread_entries WHERE thread_id = ? AND kind = 'user'",
        (thread_id,),
    ).fetchone()[0]


# ---------- how its chat opens ----------


def opening(thread_id: str | None, *, db_path: Path) -> Opening | None:
    """How the chat opens; None for a chat that is no meeting."""
    with conversations.connect(db_path) as db:
        return _opening(db, thread_id)


def _opening(db: sqlite3.Connection, thread_id: str | None) -> Opening | None:
    row = db.execute(
        "SELECT first, name FROM meeting_openings WHERE thread_id = ?", (thread_id,)
    ).fetchone()
    return None if row is None else Opening(bool(row["first"]), row["name"])


# ---------- the paper ----------


@dataclass(frozen=True)
class Paper:
    """What the page shows beside the open meeting. `missing` are the headings Splash
    still asks for; `closing`, that Splash has brought the talk to its end; `question`,
    what it asks them then, None while there is nothing to ask (`_asks_nothing`)."""

    thread_id: str
    hello: str
    lines: list[dict] = field(repr=False)
    missing: list[str]
    closing: bool
    question: str | None


def paper(path: Path) -> Paper | None:
    """The open meeting's; None while none is open."""
    with conversations.connect(path) as db:
        db.execute("BEGIN")
        thread_id = _state(db).thread_id
        if thread_id is None:
            return None
        rows = _lines(db, thread_id)
        closing = _closing(db, thread_id, answered=True)
        asks = closing and rows and _asks_nothing(db, thread_id)
        return Paper(
            thread_id=thread_id,
            hello=_opening(db, thread_id).hello,
            lines=[
                {key: row[key] for key in ("id", "heading", "text")} for row in rows
            ],
            missing=_missing(db, rows),
            closing=closing,
            question=QUESTION if asks else None,
        )


def _lines(db: sqlite3.Connection, thread_id: str) -> list[sqlite3.Row]:
    return db.execute(
        "SELECT * FROM meeting_lines WHERE thread_id = ? ORDER BY id", (thread_id,)
    ).fetchall()


def is_them(name: str, thread_id: str, *, db_path: Path) -> bool:
    """Whether `name`, in a chat of a personal app, is the person it is with: what Splash
    calls them, or a word like "the user". In the open meeting, as long as it has no name
    for them, whoever is named is them: that is what it asks first."""
    with conversations.connect(db_path) as db:
        if desktop_name(db) is None:
            return False
        meets = _state(db) == State(TALKING, thread_id)
        lines = _lines(db, thread_id) if meets else []
        names = {row["text"] for row in lines if row["heading"] == notes.NAME}
        names = {_alike(each) for each in (*names, _known_name(db))} - {""}
    return (meets and not names) or _alike(name) in names | _THEM


def _alike(name: str) -> str:
    return " ".join(name.split()).casefold()


def _missing(db: sqlite3.Connection, lines: Iterable[sqlite3.Row]) -> list[str]:
    """The wanted headings with no line, on the paper or among the notes about the
    person. What is on their mind is asked for each time."""
    known = {row["heading"] for row in lines}
    known |= {note["kind"] for note in owner.approved(db)} - {"mind"}
    return [heading for heading in WANTS if heading not in known]


def _closing(db: sqlite3.Connection, thread_id: str, *, answered: bool) -> bool:
    """Whether a message of the chat has `CLOSE` in front of it (and, with `answered`,
    the turn it began has ended)."""
    turn_ids = (
        "SELECT turn_id FROM thread_entries WHERE thread_id = ? AND kind = 'note' "
        "AND json_extract(payload, '$.what') = "
    )
    told = f"{turn_ids}'{builder.NOTEPAD}' AND json_extract(payload, '$.data.closing')"
    query, asked = f"SELECT EXISTS ({told})", [thread_id]
    if answered:
        query = f"SELECT EXISTS ({told} AND turn_id IN ({turn_ids}'cleared'))"
        asked.append(thread_id)
    return bool(db.execute(query, asked).fetchone()[0])


def _asks_nothing(db: sqlite3.Connection, thread_id: str) -> bool:
    """Whether Splash's last answer is out, whole, and holds no question. What they say
    after "Want me to put that in your calendar?" belongs to that: a yes to it must not
    keep the notes."""
    entries = record.entries_in(db, thread_id, after=0)
    last = next(e.turn_id for e in reversed(entries) if e.kind == record.USER)
    ended = [
        entry.payload["data"]
        for entry in entries
        if entry.turn_id == last
        and entry.kind == record.NOTE
        and entry.payload["what"] == "cleared"
    ]
    whole = bool(ended) and "stopped" not in ended[-1]
    return whole and "?" not in answer(entries, last)


def answer(entries: list[record.Entry], turn_id: str) -> str:
    """What Splash said in a turn, as far as it reached them."""
    return "\n\n".join(
        text
        for entry in entries
        if entry.kind == record.ASSISTANT and entry.turn_id == turn_id
        if (text := entry.payload["text"][: entry.payload["interrupted_after"]])
    )


def notepad(thread_id: str | None, *, db_path: Path) -> dict | None:
    """What stands in front of the person's next message in the chat, as the data of
    its note (`builder.NOTEPAD`): what is still missing, from their second message on,
    and once nothing is, or after `MOST_MESSAGES`, that the talk comes to its end. That
    stays so for the rest of the talk. None when the chat is no open meeting."""
    with conversations.connect(db_path) as db:
        db.execute("BEGIN")
        if thread_id is None or _state(db) != State(TALKING, thread_id):
            return None
        said = _messages(db, thread_id)
        if not said:
            return None
        missing = _missing(db, _lines(db, thread_id))
        if (
            not missing
            or said >= MOST_MESSAGES
            or _closing(db, thread_id, answered=False)
        ):
            return {"text": CLOSE, "closing": True}
        wants = "; ".join(WANTS[heading] for heading in missing)
        return {"text": MISSING.format(wants=wants), "closing": False}


def take_off(path: Path, line_id: int) -> bool:
    """The person takes a line off the open meeting's paper. False when it is not
    there."""
    with conversations.connect(path) as db:
        gone = db.execute(
            "DELETE FROM meeting_lines WHERE id = ? AND thread_id = "
            "(SELECT thread_id FROM first_meeting)",
            (line_id,),
        ).rowcount
    if gone:
        _erased(path)
    return bool(gone)


def keep(path: Path, ids: Iterable[int]) -> None:
    """The person's choice, which ends the meeting: the lines `ids` become notes about
    them, and the paper is empty. All in one transaction: `Closed` when one of them is
    not there any more, and then nothing has changed."""
    chosen = set(ids)
    with conversations.connect(path) as db:
        thread_id = _state(db).thread_id
        lines = [] if thread_id is None else _lines(db, thread_id)
        known = _known_name(db)
    texts = [line["text"] for line in lines if line["id"] in chosen]
    vectors = dict(zip(texts, owner.vectors(texts), strict=True))
    with owner.write(path) as db:
        thread_id = _state(db).thread_id
        lines = [] if thread_id is None else _lines(db, thread_id)
        if thread_id is None or not chosen <= {line["id"] for line in lines}:
            raise Closed
        for line in lines:
            if line["id"] in chosen:
                _keep(db, line, vectors[line["text"]])
        _put_away(db, thread_id)
        _set(db, DONE)
        renamed = _known_name(db) != known
    _erased(path)
    if renamed:
        from assistant.agent import top  # it imports this module

        top.went([{"kind": notes.NAME, "text": known}], said_in=thread_id)


def _keep(db: sqlite3.Connection, line: sqlite3.Row, vector: bytes) -> None:
    note = {
        "id": f"meeting-{line['id']}",
        "kind": line["heading"],
        "text": line["text"],
        "thread_id": line["thread_id"],
        "turn_id": line["turn_id"],
        "source": "",
        "approval": "confirmed",
        "confidence": "explicit",
        "observed_at": line["observed_at"],
    }
    try:
        owner.persist(db, note, line["text"], vector)
    except ValueError:
        pass  # Knowledge holds it already


# ---------- the notes of what they say ----------


def lines_of(db: sqlite3.Connection, thread_id: str) -> list[sqlite3.Row] | None:
    """The lines on the paper of the open meeting; None for a chat that is none."""
    if _state(db) != State(TALKING, thread_id):
        return None
    return _lines(db, thread_id)


def write_down(
    db_path: Path,
    *,
    thread_id: str,
    turn_id: str,
    entry_id: int,
    at: str,
    lines: Iterable[notes.Line],
    wrong: Iterable[int],
    name: str | None,
) -> None:
    """Put on the paper what the message (the record's entry `entry_id`) told: the lines
    `wrong` go, the new `lines` and the `name` come, and the message is marked as read.
    Nothing is written once the meeting is over or the message is gone."""
    with conversations.connect(db_path) as db:
        db.execute("BEGIN IMMEDIATE")
        if (
            _state(db) != State(TALKING, thread_id)
            or not db.execute(
                "SELECT 1 FROM thread_entries WHERE id = ?", (entry_id,)
            ).fetchone()
        ):
            return
        going, new = set(wrong), list(lines)
        if name is not None:
            going |= {
                row["id"]
                for row in _lines(db, thread_id)
                if row["heading"] == notes.NAME
            }
            if name.casefold() != _known_name(db).casefold():
                new.insert(0, notes.Line(notes.NAME, name))
        db.executemany("DELETE FROM meeting_lines WHERE id = ?", [(n,) for n in going])
        there = {(row["heading"], row["text"]) for row in _lines(db, thread_id)}
        db.executemany(
            "INSERT INTO meeting_lines (thread_id, heading, text, turn_id, observed_at) "
            "VALUES (?, ?, ?, ?, ?)",
            [(thread_id, *line, turn_id, at) for line in new if line not in there],
        )
        db.execute(
            "INSERT OR REPLACE INTO notes_read VALUES (?, ?)", (thread_id, entry_id)
        )
    if going:
        _erased(db_path)
