"""Knowledge as an app the island holds (`assistant.app_view`): what Splash keeps about
the person: the memories (`memory.store`), the people (`people.store`) and the files
(`ingest.documents`), newest first, all of them on one tab and each kind on a tab of its
own; and the spaces the person files them into (`spaces.store`), on a tab of their own;
one item opened; a memory corrected or erased, a space made, changed or deleted, a thing
filed into a space or taken out of it, several things filed into a space at once, and
the spaces a thing is in set at once, by the person; and a file's text and its original
bytes, for the page alone.

Its words for the model are `APP` (the Spaces tab's own, `SPACES_WORDS`): `screen`
opens it, its tabs and an item by its number, and the model reads its rows
(`Item.line`) and an item opened (its ``"text"``) as the page shows them. A memory, a
person and a space are the person's own text; a file's is someone else's
(`app_view.OUTSIDE_KINDS`), fenced where the model reads it. People and files are only
read here. A change of a memory by hand (an erase also on the write-up of the chat it
came from, `Knowledge._erase`) runs on the worker that serialises the memory panel's
edits (`memory.background.after_pending_writes`); its quiet line in the chat names no
text (`agent.snapshot.HAND_LINES`). What an erase or a correction takes away, and what
a space's delete takes away, is overwritten in the database file.

An item's id in the app is its kind and its store's id: ``memory-12``, ``person-3``,
``file-<doc_id>``, ``space-2``; its ref carries that id (``{"kind": "memory", "id":
"memory-12"}``). Every row has one shape, whatever its kind (`_row`; a space's row also
says whether it is archived); an item opened is a kind-agnostic page of sections and
blocks (`Knowledge.open`, web/API.md). The search reads the words of the list's items as
they are (a case-insensitive part of a word), with no model call: of the memories,
people and files whatever the tab, but on the Spaces tab (`SEARCHED_TABS`), of its
spaces.

A space holds links to the things filed in it, never their words; a link whose thing is
gone is not shown, and is removed when it is met (`_Read.filed`).

The memories, files, their reading, the spaces and the chats are read from `db_path`;
the people from the tools' tables (`tools.store`), the same file in the app.
"""

import json
import logging
import re
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import cached_property
from pathlib import Path

import httpx

from assistant import app_view, ingest
from assistant.app_view import (
    App,
    BadRequest,
    Conflict,
    Item,
    Listed,
    NotFound,
    Ref,
    Told,
    Unreachable,
    What,
    plain,
)
from assistant.conversations import store as conversations
from assistant.ingest import blobs, documents, queue
from assistant.ingest.lifecycle import publication
from assistant.memory import background
from assistant.memory import store as memory_store
from assistant.models import gateway
from assistant.people import store as people
from assistant.spaces import store as space_store
from assistant.storage import APP_DB_PATH, empty_write_ahead_log
from assistant.tools import store, when

log = logging.getLogger(__name__)

MOST_FILE_TEXT = documents.MOST_FILE_TEXT

MEMORY = "memory"
PERSON = "person"
FILE = "file"
SPACE = "space"
FACTS = (MEMORY, PERSON, FILE)  # what Splash keeps: All's kinds, and its search's
KINDS = (*FACTS, SPACE)
BATCH = 25  # rows a list gives at once
MOST_CHARS = 2000  # a memory's corrected words, at most

SPACES = "spaces"
TABS = {
    "all": "All",
    SPACES: "Spaces",
    "memories": "Memories",
    "people": "People",
    "files": "Files",
}
LABELS = {tab: label.lower() for tab, label in TABS.items()}
# The kind each tab holds; All holds every kind Splash keeps.
TAB_KINDS = {
    "all": FACTS,
    SPACES: (SPACE,),
    "memories": (MEMORY,),
    "people": (PERSON,),
    "files": (FILE,),
}
SEARCHED = 'items matching "{q}"'  # the list of the person's search words
# The tabs whose search reads their own items alone (`apps.SEARCHED_TABS`): the Spaces
# tab, its spaces' names and descriptions.
SEARCHED_TABS = (SPACES,)
SPACES_SEARCHED = 'spaces matching "{q}"'

CORRECT = "correct"
ERASE = "erase"
# A space's changes, and a thing filed into a space or taken out of it (its id the
# act's `text`); a space made is no act (`Knowledge.make`), and its quiet line's action
# is `MAKE`.
EDIT = "edit"
ARCHIVE = "archive"
RESTORE = "restore"
DELETE = "delete"
FILE_IN = "file"
UNFILE = "unfile"
MAKE = "make"
SPACE_FIELDS = ("name", "description")  # what an edit of a space takes
# Several things filed into a space at once (`ADD`, on the space), and the spaces one
# thing is in set at once (`PLACE`, on the thing); their ids are the act's `items`, at
# most `app_view.MOST_ITEMS`.
ADD = "add"
PLACE = "spaces"

# The words the page shows (`_row`, `Knowledge.open`).
FROM_CHAT = "From the chat {title}"
FROM_UNTITLED_CHAT = "From a chat"
FROM_DELETED_CHAT = "From a chat that was deleted"
FROM_FILE = "From {name}"
FROM_GONE_FILE = "From a file that is no longer here"
SAVED = "Saved {day}"
ADDED = "Added {day}"
WAITS = "a change waits for your yes"
CONFIRMED = "Confirmed"
NOT_CONFIRMED = "Not confirmed"
WAITING = "Waiting for your yes"
NEW_NOTE = "New note"
RELATED = "{who} is {whose}'s {label}"
# A file's reading, by its task's stage: its words, in order (`_reading`). A task
# claimed before it says its stage is reading the file.
STAGES = (
    ("queued", "Waiting to be read"),
    ("parsing", "Reading it"),
    ("embedding", "Indexing it"),
    ("storing", "Saving it"),
)
READING = "{words}, stage {n} of {of}"
# A file's state, for its subtitle (`_status`).
BEING_READ = "Being read"
NOT_READ = "Could not be read"
HELD = "Held for your review"
REPLACED = "Replaced by a newer version"
READY = "Ready"

# The sections of an item opened.
CAME_FROM = "Came from"
LINKED = "Linked"
REACH = "How to reach them"
NOTES = "Notes"
MENTIONED = "Memories that mention them"
RELATIONS = "Related"
FROM_IT = "Memories from it"
IN_SPACES = "Spaces"  # the spaces a memory, a person or a file is in

# A space's row and its page (`_space_item`, `_opened_space`).
ARCHIVED = "Archived"
FILED_NONE = "Nothing filed"
FILED_ONE = "1 thing"
FILED_MANY = "{n} things"
ABOUT = "What it's for"
IN_SPACE = "In this space"
NOTHING_FILED = "Nothing is filed here yet."

# What the model reads of the app on the screen (`agent.snapshot.render`), as the
# other apps' words say it. Provisional: to be sampled on the model.
ROWS_HEAD = (
    "Knowledge is open on the screen. The user is looking at this list ({count}):"
)
ROWS_TAIL = (
    "The user can see this list: if they asked you to read it out, say all of it from "
    "here; else do not."
)
EMPTY = "Knowledge is open on the screen. Its list ({what}) is empty."
OPEN_TAIL = "The user can see this item. Answer questions about it from this text."
# The Spaces tab's own head (`SPACES_WORDS`): what a space is.
SPACES_HEAD = (
    "Knowledge is open on the screen, on its Spaces tab. A space holds what belongs to "
    "one area of the user's life. The user is looking at this list ({count}):"
)

# The words of the Spaces tab for the model: the person's own text, not fenced.
SPACES_WORDS = App(
    name="knowledge",
    title="Knowledge",
    noun="space",
    nouns="spaces",
    list_tool="",
    tabs={},
    rows_head=SPACES_HEAD,
    rows_tail=ROWS_TAIL,
    outside_text=False,
    empty=EMPTY,
    open_tail=OPEN_TAIL,
)

APP = App(
    name="knowledge",
    title="Knowledge",
    noun="item",
    nouns="items",
    list_tool="",  # no tool makes its list: `screen` opens it
    tabs=TABS,
    rows_head=ROWS_HEAD,
    rows_tail=ROWS_TAIL,
    # the memories and people are the person's own; a file is fenced by its kind
    outside_text=False,
    empty=EMPTY,
    open_tail=OPEN_TAIL,
    lists={SPACES: SPACES_WORDS},
)

_ID = re.compile(r"(memory|person|space)-([1-9][0-9]*)|file-(.+)", re.DOTALL)


def _parse(id: str) -> tuple[str, str]:
    """The kind and the store's id of an item's id in the app; `NotFound` for one
    written any other way ("memory-012" names nothing)."""
    found = _ID.fullmatch(id)
    if found is None:
        raise NotFound(id)
    if found[3] is not None:
        return FILE, found[3]
    return found[1], found[2]


def _ref(kind: str, key: object) -> Ref:
    return Ref(kind, f"{kind}-{key}")


def _utc(value: object) -> str | None:
    """A stored moment as one ISO form, in UTC, so the stores' moments compare; None
    for none."""
    if not isinstance(value, str) or not value:
        return None
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC).isoformat(timespec="microseconds")


def _day(moment: str | None) -> str:
    """A moment's day as the person reads it on this Mac: "Thursday, December 10"."""
    if moment is None:
        return "an unknown day"
    return when.in_words(datetime.fromisoformat(moment).astimezone().date())


def mentions(text: str, names: Sequence[str]) -> bool:
    """Whether one of `names` is in `text` as a whole word (or words), in any case:
    "Ann" is in "lunch with ann" and not in "Anna"."""
    return any(
        re.search(rf"(?<!\w){re.escape(name.strip())}(?!\w)", text, re.IGNORECASE)
        for name in names
        if name.strip()
    )


@dataclass(frozen=True)
class _Person:
    """A person as the list reads them: their names (the display name and each alias),
    labels, handles and current notes."""

    id: int
    name: str
    date: str | None
    aliases: tuple[str, ...]
    labels: tuple[str, ...]
    handles: tuple[str, ...]
    notes: tuple[str, ...]

    @property
    def names(self) -> tuple[str, ...]:
        return (self.name, *self.aliases)


@dataclass(frozen=True)
class _Entry:
    """An item of the list before its row is made: its kind, where it sits (`place`),
    the words the search reads, and its row's maker."""

    kind: str
    place: tuple[str, str, str]
    words: tuple[str, ...]
    row: Callable[[], Item]


class _Read:
    """One call's reads of the stores, each made at most once. The spaces' links are
    read first (`filed`)."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self._chats: dict[str, conversations.Thread | None] = {}
        self._links = space_store.links(path=db_path)

    @cached_property
    def memories(self) -> list[memory_store.MemoryRecord]:
        return memory_store.list_memories(path=self.db_path)

    @cached_property
    def memory_ids(self) -> dict[str, memory_store.MemoryRecord]:
        return {str(record.id): record for record in self.memories}

    @cached_property
    def files(self) -> dict[str, documents.Document]:
        return {
            doc.doc_id: doc for doc in documents.list_documents(db_path=self.db_path)
        }

    @cached_property
    def tasks(self) -> dict[str, queue.IngestionTask]:
        """Each file's newest reading task."""
        newest: dict[str, queue.IngestionTask] = {}
        for task in queue.list_tasks(db_path=self.db_path):  # newest first
            newest.setdefault(task.doc_id, task)
        return newest

    @cached_property
    def people(self) -> dict[int, _Person]:
        store.ensure_ready()
        with store.connect() as conn:
            found = conn.execute(
                "SELECT id, display_name, created, updated FROM person"
            ).fetchall()
            names = conn.execute(
                "SELECT person_id, text, kind FROM person_name ORDER BY id"
            ).fetchall()
            handles = conn.execute(
                "SELECT person_id, original FROM handle ORDER BY id"
            ).fetchall()
            notes = conn.execute(
                "SELECT person_id, text FROM note WHERE superseded_by IS NULL "
                "ORDER BY id"
            ).fetchall()

        def by_person(rows) -> dict[int, tuple[str, ...]]:
            grouped: dict[int, list[str]] = {}
            for row in rows:
                grouped.setdefault(row["person_id"], []).append(row[1])
            return {pid: tuple(texts) for pid, texts in grouped.items()}

        aliases = by_person(row for row in names if row["kind"] == "alias")
        labels = by_person(row for row in names if row["kind"] == "label")
        reach, current = by_person(handles), by_person(notes)
        return {
            row["id"]: _Person(
                id=row["id"],
                name=row["display_name"],
                date=_utc(row["updated"]) or _utc(row["created"]),
                aliases=aliases.get(row["id"], ()),
                labels=labels.get(row["id"], ()),
                handles=reach.get(row["id"], ()),
                notes=current.get(row["id"], ()),
            )
            for row in found
        }

    @cached_property
    def waiting(self) -> set[int]:
        """The people a change waits on for the person's yes."""
        return {
            asked["person_id"]
            for asked in people.proposals(state="pending")
            if asked["person_id"] is not None
        }

    @cached_property
    def spaces(self) -> dict[int, space_store.Space]:
        """Every space, active then archived, each the most recently changed first."""
        found = space_store.every(path=self.db_path)
        return {space.id: space for space in sorted(found, key=lambda s: s.archived)}

    @cached_property
    def filed(self) -> dict[int, list[tuple[str, str]]]:
        """What each space holds, as (kind, the thing's store id), the most recently
        filed first: only the things still there. A link whose thing is gone is removed
        (`space_store.forget`). The links are read before the things themselves (as the
        call's read is made): a link is made only after its thing, so a thing missing
        from the stores read after its link is gone, not new."""
        found = self._links
        if not found:
            return {}
        there = {
            MEMORY: set(self.memory_ids),
            PERSON: {str(pid) for pid in self.people},
            FILE: set(self.files),
        }
        kept: dict[int, list[tuple[str, str]]] = {}
        gone: set[tuple[str, str]] = set()
        for space_id, kind, thing in found:
            if thing in there[kind]:
                kept.setdefault(space_id, []).append((kind, thing))
            else:
                gone.add((kind, thing))
        if gone:
            space_store.forget(gone, path=self.db_path)
        return kept

    def spaces_of(self, kind: str, key: str) -> list[space_store.Space]:
        """The spaces the thing is in, in the Spaces tab's order."""
        holding = {sid for sid, held in self.filed.items() if (kind, key) in held}
        return [space for sid, space in self.spaces.items() if sid in holding]

    def chat(self, thread_id: str) -> conversations.Thread | None:
        """The chat, while it is one the person has (not deleted, not a job's)."""
        if thread_id not in self._chats:
            thread = conversations.get_thread(thread_id, db_path=self.db_path)
            if thread is not None and (
                thread.status == "deleted" or thread.job_id is not None
            ):
                thread = None
            self._chats[thread_id] = thread
        return self._chats[thread_id]


# ---------- rows ----------


def _row(kind: str, title: str, line: str, date: str | None, progress=None) -> dict:
    return {
        "kind": kind,
        "title": title,
        "line": line,
        "date": date,
        "progress": progress,
    }


def _plain(text: object) -> str:
    return " ".join(str(text).split())


def _item(ref: Ref, fields: dict, *, outside_text: bool = False) -> Item:
    """The item with its row as the model reads it: its kind, its title and its line,
    as the page shows them ("memory | Likes hiking | From the chat Trip plans")."""
    parts = (fields["kind"], fields["title"], fields["line"])
    return Item(
        ref, fields, " | ".join(_plain(part) for part in parts if part), outside_text
    )


def _source(record: memory_store.MemoryRecord) -> tuple[str, str] | None:
    """Where a memory came from: ("thread", its chat's id) or ("doc", its file's id);
    None for a source of any other form."""
    form, _, key = record.source_trace_id.partition(":")
    if form in ("thread", "doc") and key:
        return form, key
    return None


def _went(record: memory_store.MemoryRecord) -> None:
    """A note about the person that was erased or corrected here leaves the text of an
    open chat too (`top.went`)."""
    from assistant.agent import top  # it reads chats, which hold this app's items

    if record.source_trace_id.startswith(memory_store.OWNER):
        top.went([{"kind": "note", "text": record.essence}])


def _memory_line(read: _Read, record: memory_store.MemoryRecord) -> tuple[str, bool]:
    """The source label and whether it includes an outside file name."""
    if record.source_trace_id.startswith(memory_store.OWNER):
        day = _day(_utc(record.observed_at.isoformat()))
        return f"You told Splash · {day}", False
    source = _source(record)
    if source is None:
        return SAVED.format(day=_day(_utc(record.observed_at.isoformat()))), False
    form, key = source
    if form == "thread":
        chat = read.chat(key)
        if chat is None:
            return FROM_DELETED_CHAT, False
        if not chat.title:
            return FROM_UNTITLED_CHAT, False
        return FROM_CHAT.format(title=chat.title), False
    doc = read.files.get(key)
    if doc is None:
        return FROM_GONE_FILE, False
    return FROM_FILE.format(name=doc.display_name), True


def _memory_item(read: _Read, record: memory_store.MemoryRecord) -> Item:
    date = _utc(record.observed_at.isoformat())
    line, outside = _memory_line(read, record)
    return _item(
        _ref(MEMORY, record.id),
        _row(MEMORY, record.essence, line, date),
        outside_text=outside,
    )


def _person_line(read: _Read, person: _Person) -> str:
    parts = list(person.labels[:1])
    if person.id in read.waiting:
        parts.append(WAITS)
    line = ", ".join(parts)
    return line[:1].upper() + line[1:]


def _person_item(read: _Read, person: _Person) -> Item:
    return _item(
        _ref(PERSON, person.id),
        _row(PERSON, person.name, _person_line(read, person), person.date),
    )


def _reading(task: queue.IngestionTask | None) -> tuple[int, str] | None:
    """Which stage of `STAGES` a file's reading is at (from 1) and its words; None
    when it is not being read."""
    if task is None or task.status not in ("queued", "processing"):
        return None
    stage = "queued" if task.status == "queued" else task.stage or "parsing"
    names = [name for name, _ in STAGES]
    n = names.index(stage) if stage in names else 1  # a stage of no words: reading
    return n + 1, STAGES[n][1]


def _file_item(read: _Read, doc: documents.Document) -> Item:
    date = _utc(doc.created_at)
    task = read.tasks.get(doc.doc_id)
    reading = _reading(task)
    if reading is None:
        fields = _row(FILE, doc.display_name, ADDED.format(day=_day(date)), date)
    else:
        n, words = reading
        line = READING.format(words=words, n=n, of=len(STAGES))
        progress = {"done": task.progress_done, "of": task.progress_total}
        fields = _row(FILE, doc.display_name, line, date, progress)
    return _item(_ref(FILE, doc.doc_id), fields)


def _filed_words(n: int) -> str:
    if n == 0:
        return FILED_NONE
    return FILED_ONE if n == 1 else FILED_MANY.format(n=n)


def _space_line(space: space_store.Space, n: int) -> str:
    """A space's line: archived or not, how many things are filed, and its description
    on one line ("Archived · 3 things · Doctor visits and running")."""
    parts = [ARCHIVED] if space.archived else []
    parts.append(_filed_words(n))
    if space.description:
        parts.append(_plain(space.description))
    return " · ".join(parts)


def _space_item(read: _Read, space: space_store.Space) -> Item:
    n = len(read.filed.get(space.id, ()))
    fields = _row(SPACE, space.name, _space_line(space, n), _utc(space.changed_at))
    return _item(_ref(SPACE, space.id), {**fields, "archived": space.archived})


def _space_entries(read: _Read) -> list[_Entry]:
    """Every space as an item of the Spaces tab, unsorted: the active ones placed
    before the archived ones, each by when it last changed."""
    return [
        _Entry(
            SPACE,
            (
                "0" if space.archived else "1",
                _utc(space.changed_at) or "",
                f"{space.id:012d}",
            ),
            (space.name, space.description),
            lambda space=space: _space_item(read, space),
        )
        for space in read.spaces.values()
    ]


def _entries(read: _Read) -> list[_Entry]:
    """Every item Splash keeps (`FACTS`), unsorted."""
    found = [
        _Entry(
            MEMORY,
            (_utc(record.observed_at.isoformat()) or "", MEMORY, str(record.id)),
            (record.essence,),
            lambda record=record: _memory_item(read, record),
        )
        for record in read.memories
    ]
    found += [
        _Entry(
            PERSON,
            (person.date or "", PERSON, str(person.id)),
            (*person.names, *person.labels, *person.handles, *person.notes),
            lambda person=person: _person_item(read, person),
        )
        for person in read.people.values()
    ]
    found += [
        _Entry(
            FILE,
            (_utc(doc.created_at) or "", FILE, doc.doc_id),
            (doc.display_name, doc.title),
            lambda doc=doc: _file_item(read, doc),
        )
        for doc in read.files.values()
    ]
    return found


# ---------- an item opened ----------


def _text(text: str) -> dict:
    return {"type": "text", "text": text}


def _lines(rows: list[dict]) -> dict:
    return {"type": "lines", "rows": rows}


def _links(items: Sequence[Item]) -> dict:
    return {
        "type": "links",
        "items": [
            {
                "ref": item.ref.page(),
                "title": item.fields["title"],
                "line": item.fields["line"],
            }
            for item in items
        ],
    }


def _rows(blocks: list[dict]) -> int:
    """How many rows `blocks` show: a link, a line, a chat and a text are one each."""
    n = 0
    for block in blocks:
        if block["type"] == "links":
            n += len(block["items"])
        elif block["type"] == "lines":
            n += len(block["rows"])
        else:
            n += 1
    return n


def _section(heading: str, blocks: list[dict], *, counted: bool = True) -> list[dict]:
    """The section, as a list of one, with its `count` of rows (`_rows`; None for one
    that is not `counted`: where it came from, how to reach them, what a space is for);
    none when it has nothing to show."""
    if not blocks:
        return []
    return [
        {
            "heading": heading,
            "blocks": blocks,
            "count": _rows(blocks) if counted else None,
        }
    ]


def _page(
    ref: Ref,
    title: str,
    subtitle: str | None,
    sections: list[dict],
    actions: Sequence[str] = (),
) -> dict:
    return {
        "ref": ref.page(),
        "kind": ref.kind,
        "title": title,
        "subtitle": subtitle,
        "sections": sections,
        "actions": list(actions),
    }


def _in_spaces(read: _Read, kind: str, key: str) -> dict:
    """The section of the spaces a memory, a person or a file is in: there also when it
    is in none (no blocks, a count of 0), where the page adds it to one."""
    held = [_space_item(read, space) for space in read.spaces_of(kind, key)]
    return {
        "heading": IN_SPACES,
        "blocks": [_links(held)] if held else [],
        "count": len(held),
    }


def _opened_memory(read: _Read, key: str) -> tuple[dict, str, bool]:
    """A memory opened, and its text as the model reads it: where it came from (its
    chat, or its file), what else it names (`LINKED`: the people it mentions and the
    files it points to, but the file it came from), and its spaces. Its "Saved" day is
    its subtitle only when where it came from has no day of its own (a chat deleted, a
    file gone, or no source); the model reads it always."""
    record = read.memory_ids.get(key)
    if record is None:
        raise NotFound(key)
    came_from: list[dict] = []
    dated = False
    source = _source(record)
    if source is not None and source[0] == "thread":
        chat = read.chat(source[1])
        date = None if chat is None else _utc(chat.last_message_at)
        came_from.append(
            {
                "type": "chat",
                "thread_id": source[1],
                "title": None if chat is None else chat.title,
                "date": date,
                "exists": chat is not None,
            }
        )
        dated = date is not None
    elif source is not None:
        doc = read.files.get(source[1])
        came_from.append(
            _text(FROM_GONE_FILE) if doc is None else _links([_file_item(read, doc)])
        )
        dated = doc is not None
    shown = source[1] if source is not None and source[0] == "doc" else None
    linked = [
        _person_item(read, person)
        for person in read.people.values()
        if mentions(record.essence, person.names)
    ]
    linked += [
        _file_item(read, read.files[doc_id])
        for doc_id in record.points_to
        if doc_id in read.files and doc_id != shown
    ]
    if record.source_trace_id.startswith(memory_store.OWNER):
        came_from.append(_text(_memory_line(read, record)[0]))
        dated = True
    saved = SAVED.format(day=_day(_utc(record.observed_at.isoformat())))
    page = _page(
        _ref(MEMORY, record.id),
        record.essence,
        None if dated else saved,
        [
            *_section(CAME_FROM, came_from, counted=False),
            *_section(LINKED, [_links(linked)] if linked else []),
            _in_spaces(read, MEMORY, key),
        ],
        (CORRECT, ERASE, FILE_IN, UNFILE, PLACE),
    )
    outside = shown in read.files or any(item.has_outside_text for item in linked)
    return page, _said({**page, "subtitle": saved}), outside


def _opened_person(read: _Read, key: str) -> tuple[dict, str, bool]:
    person = read.people.get(int(key))  # first: it sets the tools' tables up
    card = people.get(int(key)) if person is not None else None
    if card is None:
        raise NotFound(key)
    reach = [
        {
            "label": handle["kind"].capitalize(),
            "value": handle["original"],
            "state": CONFIRMED if handle["confirmed"] else NOT_CONFIRMED,
        }
        for handle in card["handles"]
    ]
    notes = [_text(note["text"]) for note in card["notes"]]
    asked = [
        {"label": NEW_NOTE, "value": payload["note"], "state": WAITING}
        for proposal in people.proposals(state="pending", person_id=person.id)
        if isinstance(payload := _payload(proposal), dict)
        and isinstance(payload.get("note"), str)
    ]
    if asked:
        notes.append(_lines(asked))
    mentioned = [
        _memory_item(read, record)
        for record in read.memories
        if mentions(record.essence, person.names)
    ]
    related = []
    for relation in card["relations"]:
        if relation["from_id"] == person.id:
            other, other_name = relation["to_id"], relation["to_name"]
            said = RELATED.format(
                who=other_name, whose=person.name, label=relation["label"]
            )
        else:
            other, other_name = relation["from_id"], relation["from_name"]
            said = RELATED.format(
                who=person.name, whose=other_name, label=relation["label"]
            )
        related.append(
            {"ref": _ref(PERSON, other).page(), "title": other_name, "line": said}
        )
    page = _page(
        _ref(PERSON, person.id),
        person.name,
        ", ".join(person.labels) or None,
        [
            *_section(REACH, [_lines(reach)] if reach else [], counted=False),
            *_section(NOTES, notes),
            *_section(MENTIONED, [_links(mentioned)] if mentioned else []),
            *_section(
                RELATIONS, [{"type": "links", "items": related}] if related else []
            ),
            _in_spaces(read, PERSON, key),
        ],
        (FILE_IN, UNFILE, PLACE),
    )
    return page, _said(page), any(item.has_outside_text for item in mentioned)


def _payload(proposal: dict) -> object:
    try:
        return json.loads(proposal["payload"] or "null")
    except ValueError:
        return None


def _status(read: _Read, doc: documents.Document) -> str:
    task = read.tasks.get(doc.doc_id)
    if _reading(task) is not None:
        return BEING_READ
    if task is not None and task.status == "failed":
        return NOT_READ
    if doc.status == "pending_review":
        return HELD
    if doc.status == "superseded":
        return REPLACED
    return READY


def _opened_file(read: _Read, key: str) -> tuple[dict, str, bool]:
    """A file opened: the day it was added, then its state when it is not ready (the
    model reads its state always); the memories from it, and its spaces. Its text is
    not part of it (`Knowledge.text`): the model never reads it here."""
    doc = read.files.get(key)
    if doc is None:
        raise NotFound(key)
    from_it = [
        _memory_item(read, record)
        for record in read.memories
        if key in record.points_to or _source(record) == ("doc", key)
    ]
    added = ADDED.format(day=_day(_utc(doc.created_at)))
    state = _status(read, doc)
    page = _page(
        _ref(FILE, doc.doc_id),
        doc.display_name,
        added if state == READY else f"{added} · {state}",
        [
            *_section(FROM_IT, [_links(from_it)] if from_it else []),
            _in_spaces(read, FILE, key),
        ],
        (FILE_IN, UNFILE, PLACE),
    )
    return page, _said({**page, "subtitle": f"{added} · {state}"}), True


def _opened_space(read: _Read, key: str) -> tuple[dict, str, bool]:
    """A space opened: its name, "Archived" under it when it is, what it is for, and
    what is filed in it as one list of links, people first, then memories, then files,
    each the most recently filed first (no blocks when nothing is: the model reads
    `NOTHING_FILED` there)."""
    space = read.spaces.get(int(key))
    if space is None:
        raise NotFound(key)
    filed = read.filed.get(space.id, [])
    held = [
        _person_item(read, read.people[int(thing)])
        for kind, thing in filed
        if kind == PERSON and int(thing) in read.people
    ]
    held += [
        _memory_item(read, read.memory_ids[thing])
        for kind, thing in filed
        if kind == MEMORY and thing in read.memory_ids
    ]
    held += [
        _file_item(read, read.files[thing])
        for kind, thing in filed
        if kind == FILE and thing in read.files
    ]
    about = _section(
        ABOUT, [_text(space.description)] if space.description else [], counted=False
    )
    in_space = {
        "heading": IN_SPACE,
        "blocks": [_links(held)] if held else [],
        "count": len(held),
    }
    page = _page(
        _ref(SPACE, space.id),
        space.name,
        ARCHIVED if space.archived else None,
        [*about, in_space],
        (EDIT, RESTORE, DELETE) if space.archived else (EDIT, ARCHIVE, DELETE, ADD),
    )
    told = in_space if held else {**in_space, "blocks": [_text(NOTHING_FILED)]}
    said = _said({**page, "sections": [*about, told]})
    return page, said, any(item.has_outside_text for item in held)


def _block_lines(block: dict) -> list[str]:
    """A block of an item opened as lines the model reads."""
    if block["type"] == "text":
        return [_plain(block["text"])]
    if block["type"] == "lines":
        return [
            f"{_plain(row['label'])}: {_plain(row['value'])} ({row['state']})"
            for row in block["rows"]
        ]
    if block["type"] == "links":
        return [
            f"{_plain(item['title'])} | {_plain(item['line'])}"
            for item in block["items"]
        ]
    # a chat a memory came from
    if not block["exists"]:
        return [FROM_DELETED_CHAT]
    if not block["title"]:
        return [FROM_UNTITLED_CHAT]
    return [FROM_CHAT.format(title=_plain(block["title"]))]


def _said(page: dict) -> str:
    """An item opened as the model reads it: its kind and title, its subtitle, then
    each section's heading and its blocks' lines, all as the page shows them; a section
    with no blocks (a thing in no space) is not said."""
    lines = [f"{page['kind']} | {_plain(page['title'])}"]
    if page["subtitle"]:
        lines.append(_plain(page["subtitle"]))
    for section in page["sections"]:
        if not section["blocks"]:
            continue
        lines.append(f"{section['heading']}:")
        for block in section["blocks"]:
            lines += [f"- {line}" for line in _block_lines(block)]
    return "\n".join(lines)


def read_text(path: Path) -> str:
    """The words of the file at `path` as plain text, in reading order, read as the
    file reader reads a file (Docling's converter, `retrieval`'s ingest), its paragraphs
    apart by an empty line."""
    # here: it takes a second or more, which every start of the app would wait for
    from docling.document_converter import DocumentConverter

    return DocumentConverter().convert(path).document.export_to_text()


# One reading of a file's original at a time, per file (`Knowledge.text`).
_readings: dict[str, threading.Lock] = {}
_readings_lock = threading.Lock()


def _read_alone(doc_id: str) -> threading.Lock:
    """The lock held while the original of the document `doc_id` is read."""
    with _readings_lock:
        return _readings.setdefault(doc_id, threading.Lock())


# ---------- the provider ----------


def _space_key(text: object, field: str = "text") -> int:
    """The store id of the space named in a filing, or the field to correct."""
    found = _ID.fullmatch(text) if isinstance(text, str) else None
    if found is None or found[1] != SPACE:
        raise BadRequest(field)
    return int(found[2])


class Knowledge:
    """Knowledge's provider (`app_view.Provider`): the memories, files, spaces and chats
    in `db_path`, the people in the tools' tables."""

    app = "knowledge"
    title = "Knowledge"
    kinds = KINDS
    tabs = TABS
    labels = LABELS
    search = True
    actions = (
        CORRECT,
        ERASE,
        EDIT,
        ARCHIVE,
        RESTORE,
        DELETE,
        FILE_IN,
        UNFILE,
        ADD,
        PLACE,
    )
    opens = True

    def __init__(self, db_path: Path = APP_DB_PATH) -> None:
        self.db_path = db_path

    def has_notes(self) -> bool:
        """Whether there are notes about the person, which no tab lists."""
        return any(
            record.source_trace_id.startswith(memory_store.OWNER)
            for record in memory_store.list_memories(path=self.db_path)
        )

    def list(self, tab: str | None, q: str | None, cursor: str | None) -> Listed:
        """One batch of a tab's items (its kinds, `TAB_KINDS`): newest first (a tie by
        kind, then by id); on the Spaces tab the active spaces, the most recently
        changed first, then the archived ones. The notes about the person are left out:
        they stand in About me. Or the items Splash keeps (`FACTS`), these notes too,
        whose words hold `q`, whatever the tab, but on the Spaces tab
        (`SEARCHED_TABS`) the spaces whose name or description holds it. From the
        cursor's place on, numbered on from the batch before it."""
        kinds = FACTS
        if q is None:
            tab = next(iter(TABS)) if tab is None else tab
            if tab not in TABS:
                raise BadRequest("tab")
            what = LABELS[tab]
            kinds = TAB_KINDS[tab]
        elif tab in SEARCHED_TABS:
            what = SPACES_SEARCHED.format(q=plain(q))
            kinds = TAB_KINDS[tab]
        else:
            what = SEARCHED.format(q=plain(q))
        after, first = app_view.place(cursor, (str, str, str))
        read = _Read(self.db_path)
        if kinds == (SPACE,):
            found = _space_entries(read)
        else:
            found = [entry for entry in _entries(read) if entry.kind in kinds]
            if q is None:
                notes = {
                    (MEMORY, str(record.id))
                    for record in read.memories
                    if record.source_trace_id.startswith(memory_store.OWNER)
                }
                found = [entry for entry in found if entry.place[1:] not in notes]
        if q is not None:
            wanted = q.casefold()
            found = [
                entry
                for entry in found
                if any(wanted in words.casefold() for words in entry.words)
            ]
        found.sort(key=lambda entry: entry.place, reverse=True)
        if after is not None:
            found = [entry for entry in found if entry.place < after]
        batch = found[:BATCH]
        more = len(found) > BATCH
        return Listed(
            tuple(entry.row() for entry in batch),
            app_view.cursor(batch[-1].place, first + len(batch)) if more else None,
            what,
            first=first,
        )

    def get(
        self, ids: Sequence[str], what: What | None = None, *, fetch: bool = True
    ) -> dict[str, Item]:
        """The items still there, by id (`what` and `fetch` change nothing: they are
        read from this Mac, the same in every list)."""
        read = _Read(self.db_path)
        found: dict[str, Item] = {}
        for id in ids:
            try:
                kind, key = _parse(id)
            except NotFound:
                continue
            if kind == SPACE:
                space = read.spaces.get(int(key))
                if space is not None:
                    found[id] = _space_item(read, space)
            elif kind == MEMORY:
                record = read.memory_ids.get(key)
                if record is not None:
                    found[id] = _memory_item(read, record)
            elif kind == PERSON:
                person = read.people.get(int(key))
                if person is not None:
                    found[id] = _person_item(read, person)
            elif key in read.files:
                found[id] = _file_item(read, read.files[key])
        return found

    def open(self, id: str) -> dict:
        """The item opened, as the page shows it, whatever its kind, with its text as
        the model reads it (``"text"``, `_said`)."""
        kind, key = _parse(id)
        read = _Read(self.db_path)
        if kind == MEMORY:
            page, said, outside = _opened_memory(read, key)
        elif kind == PERSON:
            page, said, outside = _opened_person(read, key)
        elif kind == SPACE:
            page, said, outside = _opened_space(read, key)
        else:
            page, said, outside = _opened_file(read, key)
        return {**page, "text": said, "outside_text": outside}

    def text(self, id: str) -> str:
        """The text Splash read from the file `id`, in reading order, as plain
        text ("" for a file with no words, such as an image alone): its original bytes
        read again by the reader the file reader uses (`read_text`), not its stored
        passages, which are kept in no order and each begin with the headings above it.
        Read once per version of the file and kept (`documents.keep_text`); a second
        asking while it is read waits for that reading and takes what it kept. For the
        page alone: the model never reads it (`open`). `NotFound` for an id that is no
        file, or a file whose bytes are gone; `Conflict` "being_read" while it is being
        read, "not_read" when its reading failed or its bytes can not be read now
        (logged)."""
        doc = self._doc(id)
        state = _status(_Read(self.db_path), doc)
        if state == BEING_READ:
            raise Conflict("being_read")
        if state == NOT_READ:
            raise Conflict("not_read")
        kept = documents.kept_text(doc.doc_id, doc.blob_key, db_path=self.db_path)
        if kept is not None:
            return kept
        with _read_alone(doc.doc_id):
            kept = documents.kept_text(doc.doc_id, doc.blob_key, db_path=self.db_path)
            if kept is not None:
                return kept
            try:
                path = blobs.store.path(doc.blob_key)
            except FileNotFoundError:
                log.warning(
                    "the bytes of file %s are not in the blob store", doc.doc_id
                )
                raise NotFound(id) from None
            try:
                text = read_text(path)
            except Exception:
                log.exception("file %s could not be read again", doc.doc_id)
                raise Conflict("not_read") from None
            if not text.strip():  # no words: an image alone, or blank pages
                text = ""
            # Keep one character beyond the page cap so the response can
            # report truncation. The retrieval index still uses the full file.
            text = text[: MOST_FILE_TEXT + 1]
            if not documents.keep_text(
                doc.doc_id, doc.blob_key, text, db_path=self.db_path
            ):
                # A slow parse must not leak a deleted or replaced version.
                self._doc(id)  # NotFound when deleted
                raise Conflict("being_read")
            return text

    def original(self, id: str) -> tuple[bytes, str]:
        """The bytes of the file `id` as they were added, and its name as the page shows
        it; `NotFound` for an id that is no file, or a file whose bytes are gone."""
        doc = self._doc(id)
        try:
            data = blobs.store.get(doc.blob_key)
            if self._doc(id).blob_key != doc.blob_key:
                raise NotFound(id)
            return data, doc.display_name
        except FileNotFoundError:
            log.warning("the bytes of file %s are not in the blob store", doc.doc_id)
            raise NotFound(id) from None

    def _doc(self, id: str) -> documents.Document:
        """The file `id`; `NotFound` for an id that names no file."""
        kind, key = _parse(id)
        doc = documents.get(key, db_path=self.db_path) if kind == FILE else None
        if doc is None:
            raise NotFound(id)
        return doc

    def make(self, name: object, description: object) -> Ref:
        """A space made by the person, with the name and the description as they are
        kept (`space_store.name_of`, `description_of`; none is a description too); its
        ref. Words it can not take are a `BadRequest` "text"; a name another space has,
        in any case, a `Conflict` "exists"."""
        kept = space_store.name_of(name)
        about = space_store.description_of("" if description is None else description)
        if kept is None or about is None:
            raise BadRequest("text")
        try:
            space = space_store.make(kept, about, path=self.db_path)
        except space_store.Taken:
            raise Conflict("exists") from None
        return _ref(SPACE, space.id)

    def act(
        self,
        id: str,
        action: str,
        text: str | None = None,
        fields: dict[str, str] | None = None,
        items: Sequence[str] | None = None,
        *,
        before: Sequence[str] | None = None,
    ) -> Sequence[Ref]:
        """Erase a memory ("erase", `_erase`), or put the person's words `text` in its
        place ("correct"), on the memory panel's worker; change a space (`_change`);
        file a memory, a person or a file into the space `text` names, or take it out
        ("file", "unfile", `_file`); file the things `items` into a space ("add",
        `_add`); or put a memory, a person or a file in exactly the spaces `items`
        if still in `before` ("spaces", `_place`). An action of another kind of item is a `BadRequest`
        "action". A correction's words are checked first: none, none but spaces, more
        than `MOST_CHARS` (`BadRequest` "text"), or the memory's own ("unchanged").
        Refused when the memory changed since it was read, when another memory already
        says the words, or while the models are put away (`Conflict` "changed",
        "exists", "away"); a correction whose words the embedding model could not read
        is `Unreachable`."""
        if action not in self.actions:
            raise BadRequest("action")
        kind, key = _parse(id)
        if action in (FILE_IN, UNFILE):
            if kind not in FACTS:
                raise BadRequest("action")
            return self._file(action, id, kind, key, _space_key(text))
        if action == ADD:
            if kind != SPACE:
                raise BadRequest("action")
            return self._add(int(key), items)
        if action == PLACE:
            if kind not in FACTS:
                raise BadRequest("action")
            return self._place(id, kind, key, items, before)
        if action in (EDIT, ARCHIVE, RESTORE, DELETE):
            if kind != SPACE:
                raise BadRequest("action")
            return self._change(action, int(key), fields)
        if kind != MEMORY:
            raise BadRequest("action")
        if action == ERASE:
            return background.after_pending_writes(self._erase, int(key))
        words = text.strip() if isinstance(text, str) else ""
        if not words or len(words) > MOST_CHARS:
            raise BadRequest("text")
        return background.after_pending_writes(self._correct, int(key), words)

    def _space(self, space_id: int) -> space_store.Space:
        space = space_store.get(space_id, path=self.db_path)
        if space is None:
            raise NotFound(str(space_id))
        return space

    def _change(
        self, action: str, space_id: int, fields: dict[str, str] | None
    ) -> Sequence[Ref]:
        """Edit a space: its name and its description, either or both (`fields`, of
        `SPACE_FIELDS`; anything else is a `BadRequest` "fields"), checked as a space
        made checks them ("text"), not both as they are ("unchanged"), the name no other
        space's ("exists"); archive it, or bring it back ("restore"); or delete it, with
        its links, and empty the database's write-ahead log, so what it takes away is
        not left in the file (a log that can not be emptied is logged as an error; the
        delete stands). Refused when the space changed since it was read, or is already
        archived or active (`Conflict` "changed")."""
        space = self._space(space_id)
        try:
            if action == EDIT:
                if not fields or not set(fields) <= set(SPACE_FIELDS):
                    raise BadRequest("fields")
                name = space_store.name_of(fields.get("name", space.name))
                about = space_store.description_of(
                    fields.get("description", space.description)
                )
                if name is None or about is None:
                    raise BadRequest("text")
                if (name, about) == (space.name, space.description):
                    raise BadRequest("unchanged")
                space_store.edit(space, name, about, path=self.db_path)
            elif action == DELETE:
                space_store.delete(space, path=self.db_path)
                try:
                    empty_write_ahead_log(self.db_path)
                except Exception:
                    log.exception(
                        "the write-ahead log of deleted space %s could not be emptied",
                        space_id,
                    )
            else:
                state = (
                    space_store.ARCHIVED if action == ARCHIVE else space_store.ACTIVE
                )
                space_store.set_state(space, state, path=self.db_path)
        except space_store.Taken:
            raise Conflict("exists") from None
        except space_store.Changed:
            raise Conflict("changed") from None
        return [_ref(SPACE, space_id)]

    def _file(
        self, action: str, id: str, kind: str, key: str, space_id: int
    ) -> Sequence[Ref]:
        """File the thing `id` (a memory, a person or a file) into the space, by the
        person, or take it out; the thing's ref and the space's. Refused when the thing
        is not there (`NotFound`), or when the space is gone, is archived (for a
        filing: it takes none until it is brought back), or already holds the thing
        (for a filing) or does not (for a taking out) (`Conflict` "changed")."""
        if id not in self.get([id]):
            raise NotFound(id)
        try:
            if action == FILE_IN:
                space_store.file(space_id, kind, key, by="person", path=self.db_path)
            else:
                space_store.unfile(space_id, kind, key, path=self.db_path)
        except space_store.Changed:
            raise Conflict("changed") from None
        return [_ref(kind, key), _ref(SPACE, space_id)]

    def _add(self, space_id: int, items: Sequence[str] | None) -> Sequence[Ref]:
        """File the things `items` (1 to `app_view.MOST_ITEMS` ids of memories, people
        and files) into the space, by the person, in one transaction; one already in it
        is passed over. The space's ref, then each thing filed; one thing filed is told
        as its own filing (`Told`, "file": the thing's ref, then the space's). Refused
        whole, with nothing filed: no ids, or too many (`BadRequest` "items"); an id
        that names no memory, person or file there (`NotFound`); the space gone or
        archived (`Conflict` "changed"); every thing in it already (`Conflict`
        "unchanged")."""
        if not items or len(items) > app_view.MOST_ITEMS:
            raise BadRequest("items")
        there = self.get(items)
        things = []
        for id in items:
            item = there.get(id)
            if item is None or item.ref.kind not in FACTS or item.ref.id != id:
                raise NotFound(id)
            things.append(_parse(id))
        try:
            filed = space_store.add(space_id, things, by="person", path=self.db_path)
        except space_store.Changed:
            raise Conflict("changed") from None
        if not filed:
            raise Conflict("unchanged")
        space = _ref(SPACE, space_id)
        if len(filed) == 1:
            return Told([_ref(*filed[0]), space], FILE_IN)
        return [space, *(_ref(kind, key) for kind, key in filed)]

    def _place(
        self,
        id: str,
        kind: str,
        key: str,
        items: Sequence[str] | None,
        before: Sequence[str] | None,
    ) -> Sequence[Ref]:
        """Put the thing `id` (a memory, a person or a file) in exactly the spaces
        `items` (their ids; none: in no space), by the person, in one transaction: filed
        into those it is not in, taken out of the others. The thing's ref, then each
        space filed into, then each taken out of; one filing alone is told as that
        filing (`Told`, "file"), one taking out alone as that ("unfile"). Refused whole,
        with nothing changed: `items` or `before` missing or invalid (`BadRequest`),
        the thing not there (`NotFound`), a stale original set or a new space gone
        or archived (`Conflict` "changed"), the spaces it is in already
        (`Conflict` "unchanged")."""
        if items is None or len(items) > app_view.MOST_ITEMS:
            raise BadRequest("items")
        space_ids = [_space_key(each, "items") for each in items]
        if before is None or len(before) > app_view.MOST_ITEMS:
            raise BadRequest("before")
        original = [_space_key(each, "before") for each in before]
        if id not in self.get([id]):
            raise NotFound(id)
        try:
            into, out = space_store.place(
                kind, key, space_ids, before=original, by="person", path=self.db_path
            )
        except space_store.Changed:
            raise Conflict("changed") from None
        if not into and not out:
            raise Conflict("unchanged")
        thing = _ref(kind, key)
        if len(into) + len(out) == 1:
            return Told(
                [thing, _ref(SPACE, (into or out)[0])], FILE_IN if into else UNFILE
            )
        return [thing, *(_ref(SPACE, space_id) for space_id in (*into, *out))]

    def _record(
        self, memory_id: int
    ) -> tuple[memory_store.MemoryRecord, Sequence[memory_store.MemoryRecord]]:
        """The memory, as it is now, and every memory; `NotFound` when it is gone."""
        found = memory_store.list_memories(path=self.db_path)
        record = next((r for r in found if r.id == memory_id), None)
        if record is None:
            raise NotFound(str(memory_id))
        return record, found

    def erase_confirmed(self, record: memory_store.MemoryRecord) -> Sequence[Ref]:
        """Serialize with panel edits and compare the exact approved revision."""
        return background.after_pending_writes(self._erase, record.id, record)

    def _erase(
        self, memory_id: int, expected: memory_store.MemoryRecord | None = None
    ) -> Sequence[Ref]:
        """The memory erased (`memory_store.erase_memory`: its words overwritten, the
        chat it came from marked so it does not teach it again); then, when it came
        from a chat, that chat's write-up erased whole (`ingest.erase`), also when the
        chat itself is deleted, since the write-up outlives it; then the database's
        write-ahead log emptied. The erase stands when a step after it fails: that is
        logged as an error."""
        record = expected or self._record(memory_id)[0]
        if not memory_store.erase_memory(memory_id, expected=record, path=self.db_path):
            raise Conflict("changed")
        _went(record)
        source = _source(record)
        chat = source[1] if source is not None and source[0] == "thread" else None
        steps = [("the write-ahead log", lambda: empty_write_ahead_log(self.db_path))]
        if chat is not None:
            steps.insert(0, ("the chat's write-up", lambda: self._erase_write_up(chat)))
        for what, step in steps:
            try:
                step()
            except Exception:
                log.exception(
                    "%s of erased memory %s could not be erased", what, memory_id
                )
        return [_ref(MEMORY, memory_id)]

    def _erase_write_up(self, thread_id: str) -> None:
        """The document written up from the chat `thread_id`, erased whole."""
        with publication(self.db_path):
            doc = documents.for_origin_ref(thread_id, db_path=self.db_path)
            if doc is not None and doc.origin == "conversation":
                ingest.erase(doc.doc_id, db_path=self.db_path)

    def _correct(self, memory_id: int, words: str) -> Sequence[Ref]:
        record, found = self._record(memory_id)
        if words == record.essence:
            raise BadRequest("unchanged")
        if any(r.essence == words for r in found):
            raise Conflict("exists")
        try:
            saved = memory_store.edit_memory(record, words, path=self.db_path)
        except gateway.Away:
            raise Conflict("away") from None
        except httpx.HTTPError:
            raise Unreachable(self.app) from None
        if not saved:  # the store refused: the row changed, or the words collide
            now = next(
                (
                    r
                    for r in memory_store.list_memories(path=self.db_path)
                    if r.id == memory_id
                ),
                None,
            )
            if now is None or now.observed_at != record.observed_at:
                raise Conflict("changed")
            raise Conflict("exists")
        _went(record)
        # The old words are overwritten in the file (`memory_store.edit_memory`), which
        # marked the chat they came from when it is one the person has; that chat's
        # write-up holds the old words and goes as an erase's does, also when the chat
        # itself is deleted, since the write-up outlives it. Then a write-ahead
        # log must not keep them either. The correction stands when a step fails: that
        # is logged as an error.
        source = _source(record)
        chat = source[1] if source is not None and source[0] == "thread" else None
        steps = [
            (
                "the write-ahead log",
                "emptied",
                lambda: empty_write_ahead_log(self.db_path),
            )
        ]
        if chat is not None:
            steps.insert(
                0, ("the chat's write-up", "erased", lambda: self._erase_write_up(chat))
            )
        for what, done, step in steps:
            try:
                step()
            except Exception:
                log.exception(
                    "%s of corrected memory %s could not be %s", what, memory_id, done
                )
        return [_ref(MEMORY, memory_id)]


PROVIDER = Knowledge()
