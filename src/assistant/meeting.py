"""The first conversation, of two people who have just met: a chat like any other, which
opens with a line of Splash's (`Opening.hello`) and has a section at the end of what the
model reads first that says how to talk in it (`Opening.section`).

There is nothing to find out in it. What they tell becomes a note at once, as in every
chat (`assistant.notebook`), and the paper beside it shows those notes (`paper`). The
model leads the talk, and code gives the pace: a line in front of each of their messages
says how to take this turn (`notepad`), chosen by how many questions Splash has asked in
a row and how much they said. The last of these lines has it say goodbye, after ten
messages. When they say goodbye before that, they are answered as ever: Splash answers a
goodbye well by itself, so only then it is asked whether it was one (`leaves`), while
nobody waits for it. Either way the meeting is done once the answer is out, and the chat
goes on, if it does, without the lines.

The row of `meeting_openings` says that a chat is a meeting's. Where the meeting stands
(`State`) is a row that only a personal database has (`prepare`): elsewhere there is
none, and every function here finds nothing."""

import sqlite3
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path

from assistant import clock
from assistant.agent import goodbye, notes
from assistant.context import builder
from assistant.conversations import record
from assistant.conversations import store as conversations
from assistant.owner import store as owner
from assistant.today.live import desktop_name

# Where the meeting stands: never begun, open, brought to its end, or passed over.
NEW, TALKING, DONE, SKIPPED = "new", "talking", "done", "skipped"
TITLE = "Getting to know you"

HELLO = (
    "Hi, I'm Splash. I just moved in on this Mac, so I'm new here. What should I call "
    "you?"
)
HELLO_LATER = "Hi, I'm Splash. We haven't really met yet. What should I call you?"
HELLO_NAMED = "Hi {name}. We haven't really met yet, you and I. How is your day going?"

FIRST_HEADING = "This is your first talk with them"
LATER_HEADING = "This is the talk in which you get to know them"
SECTION = """\
{heading}
{opened}, and you have asked {asked}. Talk like two people who have just met and get on well: light at first, about today and small things, then about whatever they bring up.
There is nothing you have to find out today. What they do not say now, you will hear another time. What they tell about themselves the app writes down for you.
Take up what they said before anything else: with a thought, a smile, or something of your own. Then let them go on. One or two short sentences, the way people talk across a table. A question is one way to go on, not the only one: ask what you are curious about, one thing, and never what they told you already. When they say much, stay with it. When they say little, let it go and start something else.
Of yourself you can tell, a little at a time: this Mac is all you know of the world{moved_in}. You never sleep. You have read about coffee, the sea and Mondays, and had none of them. You would rather hear about one real day than about ten plans. You are a program: never claim a body, a family or a past.
If they ask you something, answer it first, honestly. What they may want to know: you run on this Mac, and what they say stays on it. The sound of their voice is not kept. They start a talk with the microphone button and end it there; outside a talk the microphone is off and you hear nothing. Their email you can read only once they connect Gmail. Only a web search goes out, with the words searched for.
In front of their words, in the brackets, the app tells you how to take this turn. Do that, and never speak of it."""
FIRST_OPENED = "They have just opened the app for the first time"
LATER_OPENED = "They want you two to get to know each other"
MOVED_IN = ", and you moved in today"
ASKED_NAME = "what to call them"
ASKED_DAY = "how their day is going"

# The lines in front of their words (`notepad`). How long to talk stands in each: said in
# the section, it does nothing. What it must not do stands at the end of a line, and names
# what goes wrong: "without a question this time" in the middle of one was passed over.
# The day is named, since left to look it up in the same brackets it said a wrong one.
FIRST = "Greet them by name, and ask one light thing about their {weekday}"
ASK = (
    "In one or two short sentences: take up what they said. You may ask one thing they "
    "have not told you yet"
)
TELL = (
    "Only a remark this time, in one or two short sentences: what you make of it, or "
    "something of your own. No question after it"
)
OWN = (
    "Only a remark this time, in one or two short sentences: tell them something of your "
    "own. No question after it"
)
DEEPER = (
    "This matters to them, so stay with it and leave them room. Only a remark this time, "
    "in two short sentences: what you hear in it. No question after it"
)
NEW_MATTER = (
    "In one or two short sentences: leave that matter and start another one, light and "
    "different. The talk goes on"
)
CLOSE = (
    "In two short sentences, without a question, bring this first talk to its end, "
    "warmly: the one thing you will remember from it, and that they can talk to you "
    "whenever they like"
)
MOST_MESSAGES = 10  # of the person's: the last of them is answered with the goodbye
MUCH = 30  # words of a message: from this many on they open up
LITTLE = 6  # up to this many they do not
MOST_QUESTIONS = 2  # of Splash's in a row

GOODBYE = "goodbye"  # the note of a turn whose message was their goodbye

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


@dataclass(frozen=True)
class State:
    state: str
    thread_id: str | None  # its chat, while it is open or done and the chat is there


@dataclass(frozen=True)
class Opening:
    """What the opening of a meeting's chat was made from. It is kept, so the chat
    reads the same for as long as it exists."""

    first: bool  # begun as they opened the app for the first time
    name: str  # what Splash called them then, "" when it did not know

    @property
    def hello(self) -> str:
        if self.name:
            return HELLO_NAMED.format(name=self.name)
        return HELLO if self.first else HELLO_LATER

    @property
    def section(self) -> str:
        return SECTION.format(
            heading=FIRST_HEADING if self.first else LATER_HEADING,
            opened=FIRST_OPENED if self.first else LATER_OPENED,
            asked=ASKED_DAY if self.name else ASKED_NAME,
            moved_in=MOVED_IN if self.first else "",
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


# The tables of an older version's meeting, whose lines were kept only when the person
# chose them at its end, and which marked its chats: they were told that nothing else of
# them stays.
OLD_TABLES = ("meeting_lines", "meeting_threads")


def leave_unread(db: sqlite3.Connection) -> None:
    """Before `OLD_TABLES` are dropped: what was said in those chats is not read for the
    memory any more, nor for notes where the meeting is open."""
    db.execute(
        "UPDATE conversations SET extracted_at = ? WHERE extracted_at IS NULL "
        "AND thread_id IN (SELECT thread_id FROM meeting_threads)",
        (datetime.now(UTC).isoformat(),),
    )
    db.execute(
        "INSERT OR REPLACE INTO notes_read SELECT thread_id, MAX(id) FROM thread_entries "
        "WHERE thread_id = (SELECT thread_id FROM first_meeting) GROUP BY thread_id"
    )


def _state(db: sqlite3.Connection) -> State:
    """The row says `talking` for as long as the chat is there: that the meeting is done
    is read from its record, so a message taken back takes that back too."""
    row = db.execute("SELECT state, thread_id FROM first_meeting").fetchone()
    if row is None:
        return State(SKIPPED, None)
    if row["state"] == TALKING and _said_goodbye(db, row["thread_id"]):
        return State(DONE, row["thread_id"])
    return State(*row)


def _said_goodbye(db: sqlite3.Connection, thread_id: str) -> bool:
    """Whether a turn of the chat that has ended was the last of the talk: they said
    goodbye with its message (`end`), or `CLOSE` stood in front of it."""
    turn_ids = (
        "SELECT turn_id FROM thread_entries WHERE thread_id = :chat AND kind = 'note' "
        "AND json_extract(payload, '$.what') = "
    )
    return bool(
        db.execute(
            f"SELECT EXISTS ({turn_ids}'cleared' AND turn_id IN ("
            f"{turn_ids}'{GOODBYE}' UNION {turn_ids}'{builder.NOTEPAD}' "
            "AND json_extract(payload, '$.data.closing')))",
            {"chat": thread_id},
        ).fetchone()[0]
    )


def state(path: Path) -> State:
    with conversations.connect(path) as db:
        return _state(db)


def begin(path: Path) -> tuple[str, bool]:
    """The chat of the open meeting, begun now when none is open; and whether it was."""
    with conversations.connect(path) as db:
        db.execute("BEGIN IMMEDIATE")
        was = _state(db)
        if was.state == TALKING:
            return was.thread_id, False
        thread_id = conversations.create_in(db, title=TITLE)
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


def skip(path: Path) -> None:
    """They would rather look around on their own. Only one never begun is passed
    over."""
    with conversations.connect(path) as db:
        db.execute("UPDATE first_meeting SET state = ? WHERE state = ?", (SKIPPED, NEW))


def undo_unspoken(path: Path) -> None:
    """As the app starts: an open meeting in which nobody has said a word is undone, and
    its chat goes (`deleted`)."""
    with conversations.connect(path) as db:
        stands = _state(db)
        if stands.state != TALKING or _messages(db, stands.thread_id):
            return
    conversations.delete_chat(stands.thread_id, discard=True, db_path=path)


def deleted(db: sqlite3.Connection, thread_id: str) -> None:
    """In the transaction that deletes a chat, while its entries are there: how it
    opened goes, and how far its notes were taken. A meeting that is done stays done
    without its chat, an open one is over with it: somebody who was greeted for the
    first time and never said a word is met anew."""
    stands = _state(db)
    if stands.thread_id == thread_id:
        unmet = _opening(db, thread_id).first and not _messages(db, thread_id)
        _set(db, DONE if stands.state == DONE else NEW if unmet else SKIPPED)
    for table in ("meeting_openings", "notes_read"):
        db.execute(f"DELETE FROM {table} WHERE thread_id = ?", (thread_id,))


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
    """What the page shows beside the meeting's chat."""

    state: str
    thread_id: str | None
    hello: str | None
    lines: list[dict] = field(repr=False)


def paper(path: Path) -> Paper:
    """Where the meeting stands, with the notes about the person that came from its
    chat, oldest first, after what Splash calls them. Without a chat there are none."""
    with conversations.connect(path) as db:
        db.execute("BEGIN")
        stands = _state(db)
        if stands.thread_id is None:
            return Paper(stands.state, None, None, [])
        notes = owner.approved(db)  # the name first, then the newest
        name = [note for note in notes if note["id"] == owner.NAME]
        told = [
            note
            for note in reversed(notes)
            if note["thread_id"] == stands.thread_id and note["id"] != owner.NAME
        ]
        return Paper(
            stands.state,
            stands.thread_id,
            _opening(db, stands.thread_id).hello,
            [
                {
                    "id": note["id"],
                    "revision": note["revision"],
                    "heading": note["kind"],
                    "text": note["text"],
                }
                for note in [*name, *told]
            ],
        )


def is_them(name: str, thread_id: str, *, db_path: Path) -> bool:
    """Whether `name`, in a chat of a personal app, is the person it is with: what Splash
    calls them, or a word like "the user". In the open meeting, as long as it has no name
    for them, whoever is named is them: that is what it asks first."""
    with conversations.connect(db_path) as db:
        if desktop_name(db) is None:
            return False
        known = _alike(_known_name(db))
        meets = _state(db) == State(TALKING, thread_id)
    return (meets and not known) or _alike(name) in {known} - {""} | _THEM


def _alike(name: str) -> str:
    return " ".join(name.split()).casefold()


# ---------- the line in front of their words ----------


def answer(entries: list[record.Entry], turn_id: str) -> str:
    """What Splash said in a turn, as far as it reached them."""
    return "\n\n".join(
        text
        for entry in entries
        if entry.kind == record.ASSISTANT and entry.turn_id == turn_id
        if (text := entry.payload["text"][: entry.payload["interrupted_after"]])
    )


def notepad(
    thread_id: str | None, said: str, *, whole: bool = True, db_path: Path
) -> dict | None:
    """What stands in front of the person's next message `said`, as the data of its note
    (`builder.NOTEPAD`): how Splash takes this turn, and whether that brings the talk to
    its end (``closing``). None when the chat is no open meeting. While they speak the
    message is not `whole`: that it is a short one can not be told yet."""
    with conversations.connect(db_path) as db:
        db.execute("BEGIN")
        if thread_id is None or _state(db) != State(TALKING, thread_id):
            return None
        begun = _opening(db, thread_id)
        entries = record.entries_in(db, thread_id, after=0)
    turn_ids = [entry.turn_id for entry in entries if entry.kind == record.USER]
    if not turn_ids and not begun.name:
        weekday = f"{date.fromisoformat(clock.today()):%A}"
        return {"text": FIRST.format(weekday=weekday), "closing": False}
    if len(turn_ids) + 1 >= MOST_MESSAGES:
        return {"text": CLOSE, "closing": True}
    asked = _asked_in_a_row(
        [begun.hello, *(answer(entries, turn_id) for turn_id in turn_ids)]
    )
    words = len(said.split())
    little = whole and words <= LITTLE
    if words >= MUCH:
        text = DEEPER
    elif asked >= MOST_QUESTIONS:
        text = OWN if little else TELL
    elif little and not asked:
        text = NEW_MATTER
    else:
        text = ASK
    return {"text": text, "closing": False}


def _asked_in_a_row(answers: list[str]) -> int:
    """How many of the last answers held a question, up to the first that held none."""
    asked = 0
    for text in reversed(answers):
        if "?" not in text:
            break
        asked += 1
    return asked


# ---------- their goodbye ----------


def leaves(thread_id: str, *, db_path: Path) -> str | None:
    """After an answer in the open meeting: the turn of the person's last message when
    they say goodbye with it, else None. It asks the model (`goodbye.said`). Their first
    message answers the greeting: somebody who leaves with it finds the talk open when
    they come back."""
    entries = record.entries(thread_id, db_path=db_path)
    theirs = [entry for entry in entries if entry.kind == record.USER]
    if len(theirs) < 2:
        return None
    last = theirs[-1]
    said = notes.own_words(last.payload["text"], last.payload.get("pasted", ()))
    return last.turn_id if said and goodbye.said(said) else None


def end(thread_id: str, turn_id: str, *, db_path: Path) -> None:
    """They said goodbye in this turn of the open meeting's chat: once the turn has
    ended, a card in it answered too, the meeting is done."""
    record.append_note(thread_id, turn_id, GOODBYE, db_path=db_path)
