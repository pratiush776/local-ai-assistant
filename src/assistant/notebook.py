"""The notes about the person, taken from what they say, in every chat of a personal app.

After each answer the messages nobody has taken notes of are read, one request each
(`agent.notes`), and what one changes is kept at once: `next_message` says what to read
and `keep` puts what was found where it goes (`api.runs` does the work between the two).
In the open meeting that is its paper (`assistant.meeting`), which becomes knowledge only
when the person keeps it. In every other chat it is the notes about them
(`assistant.owner`), which every new chat begins with.

Only what the person says themselves is read for notes: not a job's own message, not a
long text they pasted into theirs, and in a private chat nobody takes notes. What Splash
said before it goes along only while the chat has read nothing written by others. What the
answer asks to save about somebody they know belongs in People: it is not noted as well,
so a no to that card leaves nothing of it. No code here reads their words for meaning.

How far a chat has been read is a row (`notes_read`); a chat with none has had nothing
read."""

import json
import logging
import re
import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from assistant import meeting, owner, volatile
from assistant.agent import notes, reading, snapshot
from assistant.context.history import local_times
from assistant.conversations import record
from assistant.conversations import store as conversations
from assistant.people import store as people
from assistant.today.live import desktop_name

log = logging.getLogger(__name__)
log.addFilter(volatile.public_record)

NOTED_AT_ONCE = 4  # the most messages of a chat whose notes are caught up with
CAUGHT_UP_DAYS = 7  # how far back a start looks for chats to catch up with
NEWEST, NEAREST = 12, 12  # how many notes stand in a request, besides the name
# The operations that save something about somebody the person knows (`tools.menu`).
OF_SOMEBODY = ("add_person", "update_person")

_FIRST_START = "notes_in_every_chat"  # its mark among what is done once in a database


@dataclass(frozen=True)
class Standing:
    """A line that stands in the request: a note about the person as it was read (its
    id and revision), or a line of the open meeting's paper (its number)."""

    id: str | int
    line: notes.Line = field(repr=False)
    revision: int = 0


@dataclass(frozen=True)
class Message:
    """A message of the person's whose notes are still to be taken: where it stands in
    the record, and what the notes request reads of it (`notes.take`)."""

    entry_id: int
    thread_id: str
    turn_id: str
    at: str
    said: str = field(repr=False)
    day: date
    before: tuple[notes.Said, ...] = field(repr=False)
    standing: tuple[Standing, ...] = field(repr=False)
    on_paper: bool  # what is found goes on the paper of the open meeting
    known: str = field(repr=False)  # what Splash called them when it was read
    # What its answer asked to save about people they know, the words of each request.
    saving: tuple[str, ...] = field(default=(), repr=False)

    @property
    def lines(self) -> list[notes.Line]:
        return [each.line for each in self.standing]


def prepare(db: sqlite3.Connection) -> None:
    """In the transaction that makes a personal database ready: the chats that are there
    when this is first done count as read. Nothing old is gone through, but for the open
    meeting, whose notes were taken all along."""
    db.execute(conversations.ONCE)
    now = datetime.now(UTC).isoformat()
    if db.execute(
        "INSERT OR IGNORE INTO done_once VALUES (?, ?)", (_FIRST_START, now)
    ).rowcount:
        db.execute(
            "INSERT OR IGNORE INTO notes_read SELECT thread_id, MAX(id) "
            "FROM thread_entries WHERE thread_id IS NOT "
            "(SELECT thread_id FROM first_meeting) GROUP BY thread_id"
        )


# ---------- what is still to be read ----------


def waits(thread_id: str, *, db_path: Path) -> bool:
    """Whether a message of the chat waits for its notes to be taken."""
    if volatile.current.get() is not None:
        return False
    with conversations.connect(db_path) as db:
        return desktop_name(db) is not None and bool(_waiting(db, thread_id))


def left_over(*, db_path: Path) -> list[str]:
    """The chats of the last days with a message that waits, the latest first."""
    since = (datetime.now(UTC) - timedelta(days=CAUGHT_UP_DAYS)).isoformat()
    with conversations.connect(db_path) as db:
        if desktop_name(db) is None:
            return []
        rows = db.execute(
            "SELECT thread_id FROM conversations WHERE status != 'deleted' "
            "AND last_message_at >= ? ORDER BY last_message_at DESC",
            (since,),
        ).fetchall()
        return [row["thread_id"] for row in rows if _waiting(db, row["thread_id"])]


def _waiting(db: sqlite3.Connection, thread_id: str) -> list[int]:
    """The entries of the person's messages in the chat that nobody has read, oldest
    first. A job's own message is not theirs."""
    rows = db.execute(
        """SELECT id, payload FROM thread_entries WHERE thread_id = ? AND kind = 'user'
            AND id > COALESCE((SELECT entry FROM notes_read WHERE thread_id = ?), 0)
            ORDER BY id""",
        (thread_id, thread_id),
    )
    return [row["id"] for row in rows if _is_theirs(json.loads(row["payload"]))]


def _is_theirs(payload: dict) -> bool:
    return bool(_own_words(payload)) and not payload["surface"].startswith("job:")


def _own_words(payload: dict) -> str:
    return notes.own_words(payload["text"], payload.get("pasted", ()))


def taken(thread_id: str, *, db_path: Path) -> frozenset[int]:
    """The entries of the person's messages in the chat whose notes were taken, empty
    without a personal profile. What was there before this was first done in every chat
    counts as read (`prepare`), but nobody took notes of it."""
    with conversations.connect(db_path) as db:
        if desktop_name(db) is None:
            return frozenset()
        rows = db.execute(
            """SELECT id FROM thread_entries WHERE thread_id = ? AND kind = 'user'
                AND id <= (SELECT entry FROM notes_read WHERE thread_id = ?)
                AND created_at >= (SELECT done_at FROM done_once WHERE name = ?)""",
            (thread_id, thread_id, _FIRST_START),
        )
        return frozenset(row["id"] for row in rows)


def next_message(thread_id: str, *, db_path: Path) -> Message | None:
    """The oldest message of the chat whose notes were not taken yet, of the last
    `NOTED_AT_ONCE`; None when there is none."""
    with conversations.connect(db_path) as db:
        db.execute("BEGIN")
        waiting = _waiting(db, thread_id)
        known = desktop_name(db)
        if known is None or not waiting:
            return None
        paper = meeting.lines_of(db, thread_id)
        entries = record.entries_in(db, thread_id, after=0)
    entry_id = waiting[-NOTED_AT_ONCE:][0]
    [message] = [entry for entry in entries if entry.id == entry_id]
    said = _own_words(message.payload)
    opening = meeting.opening(thread_id, db_path=db_path)
    return Message(
        entry_id=entry_id,
        thread_id=thread_id,
        turn_id=message.turn_id,
        at=message.created_at,
        said=said,
        day=local_times([message])[entry_id].date(),
        before=_before(opening and opening.hello, message, entries),
        standing=_standing(db_path, said, paper or []),
        on_paper=paper is not None,
        known=known,
        saving=_saving(entry for entry in entries if entry.turn_id == message.turn_id),
    )


def _standing(
    db_path: Path, said: str, paper: list[sqlite3.Row]
) -> tuple[Standing, ...]:
    """The lines that stand in the request: the name, the newest notes, and of the others
    those nearest to what was said, oldest first; then the `paper`'s. All the notes of a
    year would take longer to read than the answer took."""
    on_paper = [Standing(r["id"], notes.Line(r["heading"], r["text"])) for r in paper]
    name, others = [], []
    for note in owner.saved(db_path):  # the newest first
        line = Standing(
            note["id"], notes.Line(note["kind"], note["text"]), note["revision"]
        )
        (name if note["kind"] == notes.NAME else others).append(line)
    if any(each.line.heading == notes.NAME for each in on_paper):
        name = []  # what they want to be called now
    chosen, older = others[:NEWEST], others[NEWEST:]
    if len(older) > NEAREST:
        near = owner.nearest(
            db_path, notes.shortened(said), [note.id for note in older], NEAREST
        )
        older = [note for note in older if note.id in near]
    return (*name, *reversed([*chosen, *older]), *on_paper)


def _before(
    hello: str | None, message: record.Entry, entries: list[record.Entry]
) -> tuple[notes.Said, ...]:
    """What the two said before a message: the message before it and its answer, or the
    chat's first line when it has one (`hello`). Splash's words are None once its turns
    have read anything written by others: what it says from then on may rest on that."""
    earlier = [e for e in entries if e.kind == record.USER and e.id < message.id]
    if not earlier:
        return () if hello is None else (notes.Said(notes.SPLASH, hello),)
    turn_ids = {entry.turn_id for entry in earlier}
    answer = meeting.answer(entries, earlier[-1].turn_id)
    if any(_of_others(e) for e in entries if e.turn_id in turn_ids):
        answer = None
    last = earlier[-1].payload
    theirs = (notes.Said(notes.PERSON, _own_words(last)),) if _is_theirs(last) else ()
    return theirs if answer == "" else (*theirs, notes.Said(notes.SPLASH, answer))


def _of_others(entry: record.Entry) -> bool:
    """Whether a turn with this entry has read something written by others: the result
    of a tool that brings such text, a file or a picture, a long text the person pasted,
    or such text on the screen or from an earlier turn (`snapshot.READ`)."""
    payload = entry.payload
    if entry.kind == record.TOOL:
        return not payload["trusted"]
    if entry.kind == record.NOTE:
        return payload["what"] == snapshot.READ
    return entry.kind == record.USER and bool(
        payload.get("attachments") or notes.of_others(payload.get("pasted", ()))
    )


def _saving(turn: Iterable[record.Entry]) -> tuple[str, ...]:
    """What the turn with these entries asked to save about people they know: the words
    of each request, as the operation has them and as the model said them."""
    requests = [
        request
        for entry in turn
        if entry.kind == record.ASSISTANT
        for request in entry.payload["requests"]
        if request["name"] in OF_SOMEBODY
    ]
    return tuple(
        " ".join(
            str(value)
            for asked in (request, request.get("said", {}))
            for value in asked.get("arguments", {}).values()
        )
        for request in requests
    )


# ---------- what was found in it ----------


def _is_in(line: str, saved: str) -> bool:
    """Whether a line says no more than what is `saved` about somebody they know: it has
    no word of its own but small ones, or it holds the number or the address that is
    saved."""
    contact = re.search(r"\S+@\S+|\d[\d ().-]{5,}\d", line)
    return set(people.content_words(line)) <= set(people.content_words(saved)) or (
        contact is not None and _signs(contact[0]) in _signs(saved)
    )


def _signs(text: str) -> str:
    return re.sub(r"[^\w@]", "", text.casefold())


def keep(message: Message, found: notes.Found, *, db_path: Path) -> None:
    """Keep what the notes request found in `message`, and mark the message as read
    (`owner.tell`; on the paper: `meeting.write_down`, where only a line of the paper can
    go). Nothing is written once the message is gone."""

    def goes_to_people(text: str) -> bool:
        return any(_is_in(text, each) for each in message.saving)

    wrong = [message.standing[n - 1] for n in found.wrong]
    told = {
        "thread_id": message.thread_id,
        "turn_id": message.turn_id,
        "entry_id": message.entry_id,
        "at": message.at,
        "lines": [line for line in found.lines if not goes_to_people(line.text)],
        "name": None if goes_to_people(found.name or "") else found.name,
    }
    if message.on_paper:
        lines = [each.id for each in wrong if isinstance(each.id, int)]
        meeting.write_down(db_path, **told, wrong=lines)
        return
    if owner.tell(
        db_path,
        **told,
        wrong={each.id: each.revision for each in wrong},
        known=message.known,
    ):
        reading.refresh(read=False)
