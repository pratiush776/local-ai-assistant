"""What Splash was shown, kept with the conversation: the snapshot.

The page owns the screen. A message may say what is on it (its `screen`: an app, what
the list is, the rows with their list positions, the open item, all by reference,
`from_screen`), or that nothing is open; a message from a surface with no screen at all
(`NO_SCREEN`) has the chat's newest snapshot as its screen (`as_screen`). A tool that
makes a list or opens an item for the person says so in its result
(``data["shown"]``), and one that closes the app on the screen says that (`CLOSED`).
Either is a `Snapshot`: references and positions, never content, kept as a
``snapshot`` note with its turn (`record`); a close is one with no app, after which
nothing is on the screen.

The model reads a snapshot beside the person's message, or after the result of the tool
that made it (`render`, the one place its wording lives, the rows read from the app's
provider). It is rendered once, in its own turn, and that text is kept in memory (`keep`)
for as long as the app runs, so every later request, in later turns too, begins with
what the model server has read. A list whose rows in sight, or an open item, that is
still as the model last read it in full is one line (`SAME_ROWS`, `SAME_SOME`,
`SAME_OPEN`). Once a ``shortened`` note covers a snapshot, or its text is no longer in
memory (the app was started again), it reads as one line of the past (`line`). `texts`
lays all of it out for the request builder.

A number in a request names a row of the list the model has in view (`numbered_list`):
the one on the screen its reply was written from (`seen`, `written_from`), rows of it
now out of sight too, else the newest of that kind in the chat. A tool asks for it
through `number`, under the request the turn engine runs (`request`); with none in view,
Splash asks, naming the chat's last list of that kind. `listed_before` gives the rows of
a list as the chat was last shown it. A question asked before a change names the items
its yes acts on (`asked`).

Here too: the ``show`` and ``changed`` events of a turn's stream (`show`, `changed`),
the ``shown`` and ``hand`` parts of a chat read back (`shown_part`, `hand_part`), the
quiet line a change by hand leaves in the chat (`hand_line`), and the questions waiting
across chats (`waiting`, `is_waiting`).
"""

import json
import logging
import secrets
import threading
from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from pathlib import Path

from assistant import apps, volatile
from assistant.agent import between_turns, security
from assistant.app_view import (
    KINDS,
    OUTSIDE_KINDS,
    App,
    BadRequest,
    Item,
    NotConnected,
    NotFound,
    Ref,
    Unreachable,
    What,
    opened_page,
    plain,
)
from assistant.context import builder
from assistant.conversations import record as thread_record
from assistant.conversations import store as conversations
from assistant.events import Event
from assistant.tools.tool import Failure

log = logging.getLogger(__name__)

MOST_ROWS = 20  # rows a message's screen may name at most
NOTE = "snapshot"  # the note that keeps a snapshot with its turn
HAND = "hand_change"  # the note that keeps the quiet line of a change by hand
# The note that keeps, for a turn, the tools whose text written by others its requests
# carried (results and snapshots still in full from earlier turns, a picture): read as
# part of what the turn has read, across a pause at a question.
READ = "outside_text"
PICTURE = "picture"  # what a picture sent to the model is called among them

# What the model reads (`render`, `line`, `texts`). The rows' lines around them are
# each app's own (`App.rows_head`, `rows_tail`, `open_head`, `open_tail`).
GONE_ROW = "[{noun} {pos} is no longer there.]"
GONE_OPEN = "[The open {noun} is no longer there.]"
OPEN_ALONE = "This {noun} is open on the screen. The user is reading it. Its full text:"
UNREADABLE = "[{title} is open on the screen, but its {nouns} could not be read now.]"
ROWS_NOT_KNOWN = (
    "[{title} is open on the screen ({what}), but which {nouns} it shows is not known.]"
)
# In place of a list or an open item that is still as the model last read it in full; of
# a list, also when only some of its rows are in sight.
SAME_ROWS = (
    "[The same list of {count} is still on the screen. Its numbers still apply.]"
)
SAME_SOME = (
    "[The same list of {nouns} is still on the screen. In sight: {numbers}. Its numbers "
    "still apply.]"
)
SAME_OPEN = "[The same {noun} is still open on the screen.]"
LINE = "[A list of {count} was shown here{what}. Its numbers no longer apply.]"
LINE_OPEN = "[One {noun} was shown here. Its number no longer applies.]"
LINE_EMPTY = "[An empty list of {nouns} was shown here{what}.]"
# A change by hand, as the model reads it. The line in the chat speaks to the person
# ("You deleted …"); read by the model, that "you" was itself, and it took the change for
# its own doing.
HAND_SEEN = "[By hand in the app, not by you: the person {did}]"
# What a tool is told when a number names nothing (`number`): no such row, or no list in
# view, about which the model asks.
NO_SUCH_ROW = (
    "There is no {noun} {n} on the list the user was looking at. It has {count}."
)
NOTHING_NAMED = (
    "There is no list of {nouns} on the screen, so {n} names nothing. Ask the user "
    "whether they mean the list of {count} you showed a moment ago ({label}), or "
    "something else."
)
NOTHING_OPENED = (
    "There is no list of {nouns} on the screen, so {n} names nothing. Ask the user "
    "whether they mean the list of {count} they had open a moment ago ({label}), or "
    "something else."
)
NOTHING_AT_ALL = (
    "There is no list of {nouns} on the screen, so {n} names nothing. Ask the user "
    "which one they mean."
)
# The quiet line a change by hand leaves in the chat, by action (`hand_line`).
HAND_LINES = {
    "done": 'You marked "{name}" done.',
    "undone": 'You marked "{name}" not done.',
    # a memory's text is never written into the chat (Knowledge's actions)
    "correct": "You corrected a memory.",
    "erase": "You erased a memory.",
    # a file added to Knowledge (`api.app`'s add_file); its name is not written either
    "add_file": "You added a file.",
}
# An edit, a delete or a send, by the kind of its item and the action: an item edited
# is named as it is after, one deleted or sent as it was; a draft by whom it is to,
# never by its text.
HAND_EDITS = {
    ("draft", "edit"): "You edited the draft to {name}.",
    ("draft", "delete"): "You deleted the draft to {name}.",
    ("draft", "send"): "You sent the email to {name}.",
    ("reminder", "edit"): 'You changed the reminder "{name}".',
    ("reminder", "delete"): 'You deleted the reminder "{name}".',
    ("event", "edit"): 'You changed the event "{name}".',
    ("event", "delete"): 'You deleted the event "{name}".',
    # a space by its name (Knowledge's Spaces; a space made is `api.app`'s make_space);
    # an edit that kept the name changed what the space is about (`HAND_RENAMED`)
    ("space", "make"): "You made the space {name}.",
    ("space", "edit"): "You changed what {name} is about.",
    ("space", "archive"): "You archived {name}.",
    ("space", "restore"): "You brought {name} back.",
    ("space", "delete"): "You deleted the space {name}.",
    # a thing filed into a space or taken out of it, the space named by its name
    # (`{space}`, the change's second ref); a memory never by its text
    ("memory", "file"): "You added a memory to {space}.",
    ("person", "file"): "You added {name} to {space}.",
    ("file", "file"): "You added a file to {space}.",
    ("memory", "unfile"): "You took a memory out of {space}.",
    ("person", "unfile"): "You took {name} out of {space}.",
    ("file", "unfile"): "You took a file out of {space}.",
    # several things filed into a space at once, by how many (`{n}`, the refs after the
    # space's); and the spaces of a thing set at once (one filing or one taking out
    # alone is told as that, `app_view.Told`)
    ("space", "add"): "You added {n} things to {name}.",
    ("memory", "spaces"): "You changed which spaces a memory is in.",
    ("person", "spaces"): "You changed which spaces {name} is in.",
    ("file", "spaces"): "You changed which spaces a file is in.",
}
# An edit that renamed its item, by the kind of its item and the action: named as it was
# (`{before}`) and as it is.
HAND_RENAMED = {("space", "edit"): "You renamed {before} to {name}."}
# An edit or a delete of an item whose text others wrote (`Item.outside_text`), which
# the line can not quote unfenced: an invitation (its row names who invited), or another
# event whose title may be someone else's words. Named by what it is, never by its text.
HAND_UNNAMED = {
    ("invitation", "edit"): "You changed an invitation.",
    ("invitation", "delete"): "You deleted an invitation.",
    ("event", "edit"): "You changed an event.",
    ("event", "delete"): "You deleted an event.",
}
HAND_OTHER = 'You changed "{name}" ({action}).'
# The field of an item's row that names it in its quiet line, by its kind (`named`):
# a draft's recipient; any other item's text, title or subject, the first it has.
NAMED_BY = {"draft": ("to",)}
NAMED = ("text", "title", "subject")

# A tool's ``data["shown"]`` that closes the app on the screen, and the data of the
# ``show`` event that tells the page so.
CLOSED = {"app": None, "open": None}


@dataclass(frozen=True)
class Snapshot:
    """What was on the screen, or shown: `id` (sent back by the page as ``{"shown":
    id}``), `source` ("screen": the message's; "tool": a tool's result, `request_id`
    its request), the `app` (None: a tool closed the app, and nothing is on the
    screen), what the list is (`what`; None for an item opened with no list), its rows
    by ref with their list positions, and the open item's ref."""

    id: str
    source: str
    request_id: str | None
    app: str | None
    what: What | None
    rows: tuple[tuple[Ref, int], ...]
    open: Ref | None

    def data(self) -> dict:
        """The snapshot as its note keeps it."""
        return {
            "id": self.id,
            "source": self.source,
            "request_id": self.request_id,
            "app": self.app,
            "what": None if self.what is None else self.what.page(),
            "rows": [{"ref": ref.page(), "pos": pos} for ref, pos in self.rows],
            "open": None if self.open is None else self.open.page(),
        }

    @classmethod
    def of(cls, data: dict) -> "Snapshot":
        """The snapshot a note kept (`data`)."""
        what = data["what"]
        return cls(
            id=data["id"],
            source=data["source"],
            request_id=data["request_id"],
            app=data["app"],
            what=None if what is None else What(what["tab"], what["q"], what["label"]),
            rows=tuple((Ref(**row["ref"]), row["pos"]) for row in data["rows"]),
            open=None if data["open"] is None else Ref(**data["open"]),
        )


@dataclass(frozen=True)
class Part:
    """One part of a snapshot, its list or its open item, as the model reads it in full
    (`text`), and the tool whose text written by others it holds, None for the user's
    own (`outside`: the app's list or open tool, as their results are named, else the
    app's name, as its fence is). What tells whether the model has read it already: of a
    list its `rows`, each by its position with the line the model reads of it; of an open
    item its own `words`. Both are empty for a part that says one thing in short (a list
    that is empty, an item that is gone)."""

    text: str
    outside: str | None = None
    rows: Mapping[int, tuple[Ref, str]] = field(default_factory=dict)
    words: str = ""


@dataclass(frozen=True)
class Rendered:
    """A snapshot as the model reads it in full (`render`): its list and its open item,
    each None when it has none, and the refs that are gone."""

    rows: Part | None
    opened: Part | None
    gone: tuple[Ref, ...] = ()

    @property
    def text(self) -> str:
        return "\n\n".join(part.text for part in (self.rows, self.opened) if part)

    @property
    def outside_text(self) -> tuple[str, ...]:
        """The tools whose text written by others it holds."""
        read = (part.outside for part in (self.rows, self.opened) if part)
        return tuple(dict.fromkeys(name for name in read if name))


class NoScreen:
    """What a message from a surface with no screen at all says is on it (the
    terminal, the evals, the replay worker, a turn its caller starts with no
    `screen`): the chat's newest snapshot counts as its screen (`as_screen`)."""

    def __repr__(self) -> str:
        return "NO_SCREEN"


NO_SCREEN = NoScreen()


def new_id() -> str:
    return f"s_{secrets.token_hex(4)}"


def _words(app: str) -> App | None:
    return apps.APPS.get(app)


def _words_of(snapshot: "Snapshot") -> App | None:
    """The words of the list `snapshot` is of: its tab's own (Mail's drafts,
    `App.of`), else its app's; None for an app with none."""
    words = _words(snapshot.app)
    return None if words is None else words.of(snapshot.what)


def _nouns(app: str) -> str:
    words = _words(app)
    return words.nouns if words is not None else "items"


# ---------- a message's screen ----------


def _ref(value: object, kinds: Sequence[str]) -> Ref | None:
    """`value` as a ref of one of `kinds` (``{"kind", "id"}``, nothing else), or
    None."""
    if not isinstance(value, dict) or set(value) != {"kind", "id"}:
        return None
    if value["kind"] not in kinds or value["kind"] not in KINDS:
        return None
    if not isinstance(value["id"], str) or not value["id"].strip():
        return None
    return Ref(value["kind"], value["id"])


def _what(
    thread_id: str, app: str, given: object, db_path: Path
) -> tuple[What | None] | None:
    """The `what` of a message's screen read and checked, in a one-item tuple (its
    value may be None, for a list shown of an item opened alone); None when it is not
    one of the three forms."""
    provider = apps.PROVIDERS[app]
    if not isinstance(given, dict) or len(given) != 1:
        return None
    [(form, value)] = given.items()
    if form == "tab":
        if value is None:
            if provider.tabs or provider.search:
                return None
            words = _words(app)
            return (What(None, None, words.title if words else app),)
        if not isinstance(value, str) or value not in provider.tabs:
            return None
        return (What(value, None, provider.labels[value]),)
    if form == "q":
        if not isinstance(value, str) or not value.strip() or not provider.search:
            return None
        words = value.strip()
        # the person's words reach the model as the list's label: made plain (no
        # quotes, `ITEM_CHARS` at most), as a line code writes quotes them
        return (What(None, words, f'{_nouns(app)} matching "{plain(words)}"'),)
    if form == "shown":
        kept = _kept(thread_id, value, db_path) if isinstance(value, str) else None
        if kept is None or kept.app != app:
            return None
        return (kept.what,)
    return None


def from_screen(thread_id: str, screen: object, *, db_path: Path) -> Snapshot | None:
    """A message's `screen` read and checked (web/API.md; at most `MOST_ROWS` rows, each
    of one of the app's kinds, positions whole numbers from 1 and none twice), as the
    snapshot to record with its turn; None when it is not that shape: the 422
    ``screen``. A ref is not looked up here: one that is gone is told when the
    snapshot is rendered."""
    if not isinstance(screen, dict):
        return None
    if not {"app", "what", "rows"} <= set(screen) <= {"app", "what", "rows", "open"}:
        return None
    app = screen["app"]
    provider = apps.PROVIDERS.get(app) if isinstance(app, str) else None
    if provider is None:
        return None
    what = _what(thread_id, app, screen["what"], db_path)
    rows = screen["rows"]
    if what is None or not isinstance(rows, list) or len(rows) > MOST_ROWS:
        return None
    kept: list[tuple[Ref, int]] = []
    for row in rows:
        if not isinstance(row, dict) or set(row) != {"ref", "pos"}:
            return None
        ref, pos = _ref(row["ref"], provider.kinds), row["pos"]
        if ref is None or not isinstance(pos, int) or isinstance(pos, bool):
            return None
        if pos < 1 or pos in (p for _, p in kept):
            return None
        kept.append((ref, pos))
    opened = screen.get("open")
    open_ref = None
    if opened is not None:
        open_ref = _ref(opened, provider.kinds)
        if open_ref is None or not provider.opens:
            return None
    return Snapshot(new_id(), "screen", None, app, what[0], tuple(kept), open_ref)


def from_tool(request_id: str, shown: dict) -> Snapshot:
    """A tool's ``data["shown"]`` (``{"app", "what", "rows": [(Ref, pos)], "open"}``;
    each of `what`, a row and `open` may also be in its page form; `CLOSED` for a
    close) as the snapshot to record with its result."""
    what = shown.get("what")
    if isinstance(what, dict):
        what = What(what.get("tab"), what.get("q"), what["label"])
    rows = []
    for row in shown.get("rows", ()):
        ref, pos = (row["ref"], row["pos"]) if isinstance(row, dict) else row
        rows.append((ref if isinstance(ref, Ref) else Ref(**ref), pos))
    opened = shown.get("open")
    if isinstance(opened, dict):
        opened = Ref(**opened)
    return Snapshot(
        new_id(), "tool", request_id, shown["app"], what, tuple(rows), opened
    )


# ---------- kept with the conversation ----------


def record(thread_id: str, turn_id: str, snapshot: Snapshot, *, db_path: Path) -> None:
    """Keep `snapshot` with the turn `turn_id` as a ``snapshot`` note."""
    thread_record.append_note(
        thread_id, turn_id, NOTE, snapshot.data(), db_path=db_path
    )


def _kept(thread_id: str, snapshot_id: str, db_path: Path) -> Snapshot | None:
    """The snapshot of the chat whose id is `snapshot_id`, or None."""
    for entry in reversed(thread_record.entries(thread_id, db_path=db_path)):
        if _is(entry, NOTE) and entry.payload["data"]["id"] == snapshot_id:
            return Snapshot.of(entry.payload["data"])
    return None


def _is(entry: thread_record.Entry, what: str) -> bool:
    return entry.kind == "note" and entry.payload["what"] == what


def _before_reply(
    thread_id: str, request_id: str, db_path: Path
) -> tuple[list[thread_record.Entry], str | None]:
    """The chat's entries before the reply holding `request_id`, and that reply's turn;
    none, and None, when no reply holds it."""
    entries = thread_record.entries(thread_id, db_path=db_path)
    for at, e in enumerate(entries):
        if e.kind == "assistant" and any(
            r["id"] == request_id for r in e.payload["requests"]
        ):
            return entries[:at], e.turn_id
    return [], None


def written_from(thread_id: str, request_id: str, *, db_path: Path) -> Snapshot | None:
    """The snapshot the reply holding `request_id` was written from: the newest one
    recorded in its turn before it; None when its turn had none."""
    entries, turn_id = _before_reply(thread_id, request_id, db_path)
    return None if turn_id is None else latest_in(entries, turn_id)


def latest_in(entries: Sequence[thread_record.Entry], turn_id: str) -> Snapshot | None:
    """The newest snapshot recorded among `entries` in the turn `turn_id`: the one a
    reply of that turn written after them is written from; None when it has none."""
    return next(
        (
            Snapshot.of(e.payload["data"])
            for e in reversed(entries)
            if e.turn_id == turn_id and _is(e, NOTE)
        ),
        None,
    )


def resolve(snapshot: Snapshot | None, number: int, kind: str | None) -> Ref | None:
    """The ref at position `number` of `snapshot`, of `kind` (None: of any); None: the
    turn asks."""
    if snapshot is None:
        return None
    return next(
        (r for r, pos in snapshot.rows if pos == number and kind in (None, r.kind)),
        None,
    )


def last(thread_id: str, *, db_path: Path) -> Snapshot | None:
    """The chat's most recent snapshot, which the question about a bare number
    names."""
    note = thread_record.latest_note(thread_id, NOTE, db_path=db_path)
    return None if note is None else Snapshot.of(note.payload["data"])


def as_screen(thread_id: str, *, db_path: Path) -> Snapshot | None:
    """For a message from a surface with no screen (`NO_SCREEN`): the chat's newest
    snapshot (`last`) as the screen of the message's turn, under an id of its own, so
    it is kept with that turn and read beside the message, and a number in its
    replies names its rows; None when the chat was shown nothing, or its app was
    closed since."""
    newest = last(thread_id, db_path=db_path)
    if newest is None or newest.app is None:
        return None
    return replace(newest, id=new_id(), source="screen", request_id=None)


# The request a tool is run, checked or asked about for (`request`), for `number`.
_running: ContextVar[tuple[str, str, Path] | None] = ContextVar(
    "snapshot_request", default=None
)


@contextmanager
def request(thread_id: str, request_id: str, db_path: Path) -> Iterator[None]:
    """For the block: the tool calls inside it are for the request `request_id` of
    the chat `thread_id` (`number` reads it)."""
    token = _running.set((thread_id, request_id, db_path))
    try:
        yield
    finally:
        _running.reset(token)


# The snapshot the reply whose requests are being settled was written from
# (`settling`), and its chat: that reply is not recorded yet, so `written_from` can not
# find it.
_settling: ContextVar[tuple[Snapshot | None, tuple[str, Path] | None] | None] = (
    ContextVar("snapshot_settling", default=None)
)


@contextmanager
def settling(
    written: Snapshot | None, chat: tuple[str, Path] | None = None
) -> Iterator[None]:
    """For the block: the requests settled in it (`registry.settle`) are of a reply
    written from `written` (`latest_in`), which `seen` gives them, in the chat `chat`
    (its id and database), which `number`, `results_of` and `said_last` read."""
    token = _settling.set((written, chat))
    try:
        yield
    finally:
        _settling.reset(token)


def current_chat() -> tuple[str, Path] | None:
    """The chat of the request being run (`request`) or settled (`settling`)."""
    place = _running.get()
    if place is not None:
        return place[0], place[2]
    settled = _settling.get()
    return None if settled is None else settled[1]


def results_of(names: Collection[str]) -> list[str]:
    """What the tools `names` gave back in the chat of the request being run or
    settled, newest first; none outside one."""
    chat = current_chat()
    if chat is None:
        return []
    return [
        entry.payload["result"]
        for entry in reversed(thread_record.entries(chat[0], db_path=chat[1]))
        if entry.kind == "tool"
        and entry.payload["tool_name"] in names
        and entry.payload["ms"] is not None
    ]


def said_last() -> str | None:
    """The person's newest message in the chat of the request being run or settled; None
    outside one, and when it has no words."""
    chat = current_chat()
    if chat is None:
        return None
    said = [
        entry.payload["text"]
        for entry in thread_record.entries(chat[0], db_path=chat[1])
        if entry.kind == "user"
    ]
    return said[-1].strip() or None if said else None


def running() -> str | None:
    """The id of the request being run (`request`), or None outside one."""
    place = _running.get()
    return None if place is None else place[1]


def seen() -> Snapshot | None:
    """The snapshot the reply holding the request being run was written from
    (`written_from`), under `request`; under `settling`, the one the reply whose
    requests are settled was written from; None outside both, or when it was written
    from none. A tool that opens an item keeps the list it was opened from with it."""
    place = _running.get()
    if place is None:
        settled = _settling.get()
        return None if settled is None else settled[0]
    thread_id, request_id, db_path = place
    return written_from(thread_id, request_id, db_path=db_path)


def in_view(kind: str) -> tuple[tuple[Ref, ...], ...]:
    """Under `request`: the items of `kind` in front of the turn of the request being
    run, before its reply, in three groups, each item once: the item open on the
    screen as the turn began, the items the turn's tools opened, and the rows of the
    list the reply was written from (`latest_in`). Empty outside a request."""
    place = _running.get()
    if place is None:
        return ((), (), ())
    entries, turn_id = _before_reply(*place)
    kept = [
        Snapshot.of(e.payload["data"])
        for e in entries
        if e.turn_id == turn_id and _is(e, NOTE)
    ]
    seen: list[Ref] = []

    def group(refs: Iterable[Ref | None]) -> tuple[Ref, ...]:
        found = []
        for ref in refs:
            if ref is not None and ref.kind == kind and ref not in seen:
                seen.append(ref)
                found.append(ref)
        return tuple(found)

    rows = kept[-1].rows if kept else ()
    return (
        group(s.open for s in kept if s.source == "screen"),
        group(s.open for s in kept if s.source == "tool"),
        group(ref for ref, _ in rows),
    )


def numbered_list(kind: str | None = None) -> Snapshot | None:
    """Under `request` or `settling`: the list whose rows a number of the request names,
    with items of `kind` among them (None: of any). It is the one on the screen the reply
    was written from (`seen`), with the rows of it the chat was shown before that are out
    of sight now; with no row of that kind there, the newest list with one that the model
    still has in view: closed since, or behind another app. None when there is none."""

    def of_kind(listed: Snapshot | None) -> bool:
        return listed is not None and any(
            kind in (None, ref.kind) for ref, _ in listed.rows
        )

    on_screen, before = seen(), _lists_in_view()
    if on_screen is not None and on_screen.rows:
        whole = _whole_list(on_screen, before)
        if of_kind(whole):
            return whole
        before = [
            shown
            for shown in before
            if (shown.app, shown.what) != (on_screen.app, on_screen.what)
        ]
    for at, shown in enumerate(before):
        if of_kind(shown):
            return _whole_list(shown, before[at + 1 :])
    return None


def _lists_in_view() -> list[Snapshot]:
    """Under `request` or `settling`: what the chat was shown before the reply, newest
    first, without what a ``shortened`` note or a summary covers."""
    place, chat = _running.get(), current_chat()
    if place is not None:
        entries, _ = _before_reply(*place)
    elif chat is not None:
        entries = thread_record.entries(chat[0], db_path=chat[1])
    else:
        return []
    through = max(builder.shortened_through(entries), _summarised(entries))
    return [
        Snapshot.of(entry.payload["data"])
        for entry in reversed(entries)
        if entry.id > through and _is(entry, NOTE)
    ]


def _whole_list(listed: Snapshot, before: Iterable[Snapshot]) -> Snapshot:
    """The list `listed` with the rows of it shown `before` (newest first), as long as no
    position in it holds another item by now."""
    rows = {pos: ref for ref, pos in listed.rows}
    for shown in before:
        if (shown.app, shown.what) != (listed.app, listed.what):
            continue
        earlier = {pos: ref for ref, pos in shown.rows}
        if any(rows.get(pos, ref) != ref for pos, ref in earlier.items()):
            break
        rows |= earlier
    return replace(listed, rows=tuple((rows[pos], pos) for pos in sorted(rows)))


def listed_before(app: str, what: What) -> Snapshot | None:
    """Under `request`: the chat's newest snapshot of the list `what` of `app` that
    holds rows (the page sends none while an item is open on it); None outside a
    request, or when the chat was shown none."""
    place = _running.get()
    if place is None:
        return None
    thread_id, _, db_path = place
    for entry in reversed(thread_record.entries(thread_id, db_path=db_path)):
        if _is(entry, NOTE):
            kept = Snapshot.of(entry.payload["data"])
            if kept.app == app and kept.what == what and kept.rows:
                return kept
    return None


def asked() -> tuple[Ref, ...] | None:
    """The items the question asked about the request being run names (its card's
    ``refs``, as its ``approval_requested`` note keeps them, or for a change made
    without asking its ``at_once`` note), under `request`: what a yes to it acts on, and
    nothing else. None outside a request, or before any question was asked about it (its
    check, its card being made); none at all for a question kept without them."""
    place = _running.get()
    if place is None:
        return None
    thread_id, request_id, db_path = place
    for entry in reversed(thread_record.entries(thread_id, db_path=db_path)):
        data = entry.payload.get("data") if entry.kind == "note" else None
        asked = entry.kind == "note" and entry.payload["what"] in (
            "approval_requested",
            "at_once",
        )
        if asked and data.get("request_id") == request_id:
            decision = data.get("decision") or {}
            return tuple(Ref(**ref) for ref in decision.get("refs", []))
    return None


def number(n: int, kind: str | None) -> Ref:
    """The item of `kind` (None: of any) that the number `n` of the request being run
    names, in the list of that kind the model has in view (`numbered_list`). Naming none
    is a `Failure` the model reads: no such row (`NO_SUCH_ROW`), or, with no such list in
    view, a question for the user that names the chat's last list of that kind
    (`_last_of`): one Splash showed (`NOTHING_NAMED`), or one the person had open
    (`NOTHING_OPENED`)."""
    chat = current_chat()
    listed = numbered_list(kind)
    ref = resolve(listed, n, kind)
    if ref is not None:
        return ref
    if listed is not None:
        words = _words_of(listed)
        refs = [ref for ref, _ in listed.rows]
        named = {kind} if kind is not None else {ref.kind for ref in refs}
        if words is not None and (len(named) == 1 or not words.kinds):
            noun = words.called(next(iter(named), None))[0]
        else:
            noun = kind or "item"
        count = words.count(refs) if words else str(len(refs))
        raise Failure(NO_SUCH_ROW.format(noun=noun, n=n, count=count))
    if kind is None:
        on_screen = seen()
        words = None if on_screen is None else _words_of(on_screen)
        nouns = words.nouns if words else "items"
    else:
        nouns = next(
            (
                app.called(kind)[1]
                for app in apps.APPS.values()
                if kind in kinds_of(app.name)
            ),
            "items",
        )
    shown = None if chat is None else _last_of(chat[0], kind, db_path=chat[1])
    if shown is None:
        raise Failure(NOTHING_AT_ALL.format(nouns=nouns, n=n))
    words = _words(shown.app)
    refs = [ref for ref, _ in shown.rows]
    said = NOTHING_OPENED if shown.source == "screen" else NOTHING_NAMED
    raise Failure(
        said.format(
            nouns=nouns,
            n=n,
            count=words.count(refs) if words else len(refs),
            label=shown.what.label if shown.what is not None else shown.app,
        )
    )


def _last_of(thread_id: str, kind: str | None, *, db_path: Path) -> Snapshot | None:
    """The chat's most recent snapshot with rows of `kind` (None: of any), which the
    question about a bare number of that kind names; None when it showed none."""
    for entry in reversed(thread_record.entries(thread_id, db_path=db_path)):
        if _is(entry, NOTE):
            kept = Snapshot.of(entry.payload["data"])
            if any(kind in (None, ref.kind) for ref, _ in kept.rows):
                return kept
    return None


def kinds_of(app: str) -> tuple[str, ...]:
    """The kinds of the items the lists of `app` hold; none for an app not offered."""
    provider = apps.PROVIDERS.get(app)
    return provider.kinds if provider is not None else ()


# ---------- what the model reads ----------


def _fence(tool: str, text: str) -> tuple[str, str]:
    """The untrusted-data fence around `text`, written by others, made by
    `record.fence_for` for `tool` (the app's list or open tool, as for its results;
    the app's name for an app with none, Knowledge). The same text gets the same fence:
    what is read while the person speaks then begins what their message sends."""
    fence = thread_record.fence_for(tool, security.nonce_of(text))
    return (fence[0], fence[1]) if fence else ("", "")


def render(snapshot: Snapshot) -> Rendered:
    """The snapshot in full, as the model reads it: its rows with their
    list positions between its app's lines (inside the untrusted-data fence for a kind
    of `OUTSIDE_KINDS`, and when one row shown is others' text: `Item.outside_text`),
    a line for each ref that is gone, then the open item's text as its provider gives
    it (others' words line-quoted there) between its app's lines. Read from the app's
    provider; when that can not be read, one line says so."""
    words = _words_of(snapshot)
    provider = apps.PROVIDERS.get(snapshot.app)
    if words is None:
        raise ValueError(f"no app is called {snapshot.app!r}")
    try:
        if provider is None:
            raise NotConnected(snapshot.app)
        wanted = [ref.id for ref, _ in snapshot.rows]
        found: dict[str, Item] = provider.get(wanted, snapshot.what) if wanted else {}
    except (Unreachable, NotConnected) as exc:
        log.warning("the rows of a %s snapshot could not be read: %r", words.name, exc)
        text = UNREADABLE.format(title=words.title, nouns=words.nouns)
        return Rendered(Part(text), None)
    shown: list[tuple[int, Item]] = []
    gone: list[Ref] = []
    gone_lines: list[str] = []
    read: dict[int, tuple[Ref, str]] = {}
    for ref, pos in snapshot.rows:
        item = found.get(ref.id)
        if item is None or item.ref.kind != ref.kind:
            gone.append(ref)
            noun = words.called(ref.kind)[0].capitalize()
            gone_lines.append(GONE_ROW.format(noun=noun, pos=pos))
            read[pos] = (ref, gone_lines[-1])
        else:
            shown.append((pos, item))
            read[pos] = (ref, f"{pos}. {item.line}{item.more}")
    # rows of a kind of others' text, or one row that is (an invitation): fenced whole
    outside = any(item.has_outside_text for _, item in shown)
    source = words.list_tool or words.name
    listed = None
    if words.face is not None and not snapshot.rows and snapshot.open is None:
        # an app whose screen draws no list (Clock): its one line
        listed = words.face
    elif not snapshot.rows and snapshot.open is None and not _empty(provider, snapshot):
        # no rows given, and the list is not known to be empty: still loading, say
        label = snapshot.what.label if snapshot.what is not None else words.nouns
        listed = ROWS_NOT_KNOWN.format(title=words.title, what=label, nouns=words.nouns)
    elif shown or snapshot.open is None:
        if not shown and words.empty is not None and snapshot.what is not None:
            listed = words.empty.format(what=snapshot.what.label)
        else:
            head = words.rows_head.format(
                count=words.count([item.ref for _, item in shown])
            )
            lines = "\n".join(read[pos][1] for pos, _ in shown)
            opening, closing = _fence(source, lines) if outside else ("", "")
            listed = f"{head}\n{opening}{lines}{closing}\n{words.rows_tail}"
    rows = None
    if listed is not None or gone_lines:
        rows = Part(
            text="\n\n".join([*([listed] if listed else []), *gone_lines]),
            outside=source if outside else None,
            rows=read,
        )
    opened = None
    if snapshot.open is not None:
        opened = _open_part(snapshot, words, provider)
        if opened is None:
            gone.append(snapshot.open)
            opened = Part(GONE_OPEN.format(noun=words.noun))
    return Rendered(rows, opened, tuple(gone))


def _open_part(snapshot: Snapshot, words: App, provider) -> Part | None:
    """The open item of `snapshot` between its app's lines, its `words` the item's text
    alone; None when it is gone (or can not be read, which is logged)."""
    found = _opened_text(provider, snapshot.open)
    if found is None:
        return None
    text, outside = found
    pos = next((p for r, p in snapshot.rows if r == snapshot.open), None)
    head = (
        words.open_head.format(n=pos)
        if pos is not None and words.open_head
        else OPEN_ALONE.format(noun=words.noun)
    )
    source = words.open_tool or words.name
    opening, closing = _fence(source, text) if outside else ("", "")
    return Part(
        text=f"{head}\n{opening}{text}{closing}\n{words.open_tail}",
        outside=source if outside else None,
        words=text,
    )


def _empty(provider, snapshot: Snapshot) -> bool:
    """Whether the app's own list that `snapshot` is of (a tab, or the one list of an
    app with none) has nothing on it now. False when that is not known: a list Splash
    made, the person's search (known only by searching again, which a request is not
    made to wait on), or one that can not be read (which is logged). A screen with no
    rows is also sent while a list is loading or an email is open."""
    what = snapshot.what
    if what is None or provider is None or what.q is not None:
        return False
    if what.tab is None and (provider.tabs or provider.search):
        return False
    try:
        listed = provider.list(what.tab, what.q, None)
    except (BadRequest, NotFound, Unreachable, NotConnected) as exc:
        log.warning("the list of a %s snapshot could not be read: %r", what.label, exc)
        return False
    return not listed.items


def _opened_text(provider, ref: Ref) -> tuple[str, bool] | None:
    """The open item's text as the model reads it, or None when it is gone (or can not
    be read, which is logged)."""
    try:
        opened = provider.open(ref.id)
    except NotFound:
        return None
    except (Unreachable, NotConnected) as exc:
        log.warning("an open %s could not be read: %r", ref.kind, exc)
        return None
    if opened is None:
        return None
    outside = ref.kind in OUTSIDE_KINDS or bool(opened.get("outside_text"))
    return str(opened.get("text", "")), outside


def line(snapshot: Snapshot) -> str:
    """The one-line form of a snapshot shown earlier: "[A list of 8 emails was
    shown here (unread). Its numbers no longer apply.]"; a list with no rows and
    nothing open is said to be empty (`LINE_EMPTY`). Read from the snapshot alone, so
    it is the same on every later request."""
    words = _words_of(snapshot)
    label = snapshot.what.label if snapshot.what is not None else ""
    if not snapshot.rows and snapshot.open is None:
        nouns = words.nouns if words else "items"
        return LINE_EMPTY.format(nouns=nouns, what=f" ({label})" if label else "")
    if not snapshot.rows or (snapshot.source == "tool" and snapshot.open is not None):
        # an item a tool opened: the list it was opened from has a line of its own
        return LINE_OPEN.format(noun=words.noun if words else "item")
    refs = [ref for ref, _ in snapshot.rows]
    count = words.count(refs) if words else f"{len(refs)} items"
    return LINE.format(count=count, what=f" ({label})" if label else "")


# ---------- the texts kept in memory ----------

# What was rendered, by chat and by the snapshot's id (or, for the item open in Today,
# the id of the message it stood beside), oldest first. It holds others' text, so it is
# never written anywhere; a private chat keeps its own on its `volatile.Privacy`.
_texts: dict[tuple[str, str], Rendered] = {}
_texts_lock = threading.Lock()
MOST_KEPT = 400  # texts, the oldest dropped first


def _memory() -> dict[tuple[str, str], Rendered]:
    privacy = volatile.current.get()
    return _texts if privacy is None else privacy.texts


def keep(thread_id: str, key: str, rendered: Rendered) -> Rendered:
    """Keep `rendered` as the text of `key` (a snapshot's id) in the chat `thread_id`,
    and give back the one kept: the first, which every request reads from then on."""
    memory = _memory()
    with _texts_lock:
        kept = memory.setdefault((thread_id, key), rendered)
        while len(memory) > MOST_KEPT:
            del memory[next(iter(memory))]
    return kept


def kept(thread_id: str, key: str) -> Rendered | None:
    """The text kept of `key` in the chat `thread_id`, or None."""
    memory = _memory()
    with _texts_lock:
        return memory.get((thread_id, key))


def forget(thread_id: str, keys: Collection[str] | None = None) -> None:
    """Drop the texts kept of the chat `thread_id`: all of them (it was deleted), or
    those of `keys` (`keys_of` the turn that was taken back)."""
    memory = _memory()
    with _texts_lock:
        for key in [key for key in memory if key[0] == thread_id]:
            if keys is None or key[1] in keys:
                del memory[key]


def keys_of(entries: Sequence[thread_record.Entry]) -> list[str]:
    """The keys the texts put beside `entries` are kept under."""
    return [
        e.payload["data"]["id"] if _is(e, NOTE) else str(e.id)
        for e in entries
        if e.kind == "user" or _is(e, NOTE)
    ]


def keep_beside(thread_id: str, message_id: int, text: str, outside: str) -> None:
    """Keep `text`, written by others and called `outside`, to stand beside the message
    `message_id` until it goes short (the item open in Today)."""
    keep(thread_id, str(message_id), Rendered(None, Part(text, outside)))


def keep_opened(
    thread_id: str, shown: Snapshot, name: str, arguments: dict[str, object]
) -> None:
    """Keep the text of the item the tool `name` just opened (`shown`), as its provider
    gives it now, when the tool's result holds that text (`_holds_item`): what the model
    has read of the item. Not when the result is only the passages about some words
    (`read_email`'s ``find``)."""
    if shown.open is None or not _holds_item(name) or arguments.get("find"):
        return
    words, provider = _words_of(shown), apps.PROVIDERS.get(shown.app)
    if words is None or provider is None:
        return
    part = _open_part(shown, words, provider)
    if part is not None:
        keep(thread_id, shown.id, Rendered(None, part))


def held(thread_id: str, entries: Sequence[thread_record.Entry]) -> list[str]:
    """Every text kept of what was put beside `entries` of the chat, in short form in
    its requests by now or not."""
    found = (kept(thread_id, key) for key in keys_of(entries))
    return [rendered.text for rendered in found if rendered is not None]


def _every_words() -> list[App]:
    return [words for app in apps.APPS.values() for words in (app, *app.lists.values())]


def _holds_item(name: str) -> bool:
    """Whether the result of the tool `name` holds the text of what it shows."""
    return any(name == w.open_tool or name in w.opened_by for w in _every_words())


def _by_hand(e: thread_record.Entry) -> str | None:
    """What the person did by hand, when `e` is the note of that: a change in an app
    (`HAND`), or one of Splash's they took back with its button (``undone``,
    `agent.changes`)."""
    if _is(e, HAND):
        return e.payload["data"]["line"].removeprefix("You ")
    if _is(e, "undone") and e.payload["data"]["by_hand"]:
        return e.payload["data"]["line"]
    return None


def texts(
    thread_id: str,
    entries: Sequence[thread_record.Entry],
    settings: builder.Settings,
    *,
    running: str | None,
    keeping: bool = True,
) -> dict[int, builder.Beside]:
    """What the model reads, by entry id, of what was on the screen and shown
    (`builder.build`'s `snapshots`): before a message, the quiet lines of the changes
    by hand made since the message before it (`_by_hand`), then its screen's snapshot, or
    the item open in Today; after a result, the snapshot of the list or item it showed.

    A snapshot reads as the text kept of it (`kept`). Only one of the turn `running`
    (None between turns) is rendered (`render`), the first time it is needed, and kept,
    unless `keeping` is off: for a turn that has not begun and may never. One of an
    earlier turn with no text in memory, and one a ``shortened`` note or a summary
    covers, reads as one line (`line`).

    Each of its two parts is written in full only when the model has not read it and
    still has it in view; else one line stands for it, when that is shorter. Of a list
    (`_same_rows`) that is so when every row it shows, at its position and in its words,
    was read of the same list of the same app, and no other list was read in full since:
    a page sends the rows in sight, some of those a tool listed. Of an open item, when
    it, in its words, is the one last read in full.

    Nothing is added by a tool whose result holds the text of what it showed
    (`_holds_item`: Mail's `read_email`, `draft_email`, Calendar's `day`): its result
    already does, and an item it opened (`keep_opened`) counts as read in full there,
    as long as that result is in full and was not cut. Neither do a close and the empty
    list of an app's list tool: their results say it."""
    through = max(builder.shortened_through(entries), _summarised(entries))
    tools = {
        request["id"]: request["name"]
        for e in entries
        if e.kind == "assistant"
        for request in e.payload["requests"]
    }
    listing = {
        request_id
        for request_id, name in tools.items()
        if any(name == words.list_tool for words in _every_words())
    }
    messages: dict[str, int] = {}
    results: dict[str, thread_record.Entry] = {}
    for e in entries:
        if e.kind == "user" and e.turn_id not in messages:
            messages[e.turn_id] = e.id
        elif e.kind == "tool":
            results[e.payload["request_id"]] = e
    users = [e.id for e in entries if e.kind == "user"]
    beside: dict[int, _Laid] = {}
    list_read: tuple | None = None  # the list last read in full, and what was read of
    rows_read: dict[int, tuple[Ref, str]] = {}  # its rows, by position, newest reading
    open_read: tuple | None = None  # the open item last read in full

    for e in entries:
        if did := _by_hand(e):
            after = next((u for u in users if u > e.id), None)
            if after is not None:
                seen = HAND_SEEN.format(did=did)
                beside.setdefault(after, _Laid()).add([seen], [seen])
            continue
        if not _is(e, NOTE):
            continue
        snapshot = Snapshot.of(e.payload["data"])
        if snapshot.app is None:
            continue
        result = None
        if snapshot.source == "screen":
            target = messages.get(e.turn_id)
        else:
            result = results.get(snapshot.request_id)
            target = None if result is None else result.id
        if target is None:
            continue
        laid = beside.setdefault(target, _Laid())
        short = [line(snapshot)]
        if target <= through:
            laid.add(short, short)
            continue
        text = kept(thread_id, snapshot.id)
        if result is not None and _holds_item(tools.get(snapshot.request_id, "")):
            if text is not None and builder.shown_whole(result.payload, settings):
                open_read = (snapshot.open, text.opened.words)
            laid.add([], short)
            continue
        if (
            snapshot.request_id in listing
            and not snapshot.rows
            and snapshot.open is None
        ):
            laid.add([], short)
            continue
        if text is None and e.turn_id == running:
            text = render(snapshot)
            if keeping:
                text = keep(thread_id, snapshot.id, text)
        if text is None:
            laid.add(short, short)
            continue
        words = _words_of(snapshot)
        full: list[str] = []
        outside: list[str] = []
        if text.rows is not None:
            if (snapshot.app, snapshot.what) != list_read:
                list_read, rows_read = (snapshot.app, snapshot.what), {}
            _lay_part(text.rows, _same_rows(text.rows, rows_read, words), full, outside)
            rows_read.update(text.rows.rows)
        if text.opened is not None:
            now = (snapshot.open, text.opened.words)
            same = now == open_read and bool(text.opened.words) and words is not None
            line_ = SAME_OPEN.format(noun=words.noun) if same else ""
            _lay_part(text.opened, line_, full, outside)
            open_read = now
        laid.add(full, short, outside)

    for user in users:  # the item open in Today
        text = kept(thread_id, str(user))
        if text is not None and user > through:
            laid = beside.setdefault(user, _Laid())
            laid.add([text.text], [], text.outside_text)
    return {target: laid.beside() for target, laid in beside.items()}


@dataclass
class _Laid:
    """What stands beside one entry, as it is gathered (`builder.Beside`)."""

    full: list[str] = field(default_factory=list)
    short: list[str] = field(default_factory=list)
    outside: list[str] = field(default_factory=list)

    def add(
        self, full: Iterable[str], short: Iterable[str], outside: Iterable[str] = ()
    ) -> None:
        self.full += full
        self.short += short
        self.outside += outside

    def beside(self) -> builder.Beside:
        return builder.Beside(
            text="\n\n".join(self.full),
            short="\n\n".join(self.short),
            outside_text=tuple(dict.fromkeys(self.outside)),
        )


def _same_rows(
    part: Part, read: Mapping[int, tuple[Ref, str]], words: App | None
) -> str:
    """The line that stands for the list `part`, when every row of it is as the model has
    `read` it: of all those rows, or which of them are in sight; else ""."""
    if words is None or not part.rows or not part.rows.items() <= read.items():
        return ""
    refs = [ref for ref, _ in read.values()]
    if len(part.rows) == len(read):
        return SAME_ROWS.format(count=words.count(refs))
    return SAME_SOME.format(nouns=words.many(refs), numbers=_runs(part.rows))


def _runs(positions: Iterable[int]) -> str:
    """Positions in words: "1 to 6", "3", "1 to 2, 4 to 6"."""
    runs: list[list[int]] = []
    for pos in sorted(positions):
        if runs and pos == runs[-1][1] + 1:
            runs[-1][1] = pos
        else:
            runs.append([pos, pos])
    return ", ".join(str(a) if a == b else f"{a} to {b}" for a, b in runs)


def _lay_part(part: Part, same: str, full: list[str], outside: list[str]) -> None:
    """Add `part` as it is read: the line `same` that stands for it ("" when none does),
    when it is shorter; else in full."""
    if same and len(same) < len(part.text):
        full.append(same)
        return
    full.append(part.text)
    if part.outside is not None:
        outside.append(part.outside)


def _summarised(entries: Sequence[thread_record.Entry]) -> int:
    """The id up to which a summary covers `entries`: those are not in view."""
    return next(
        (e.payload["data"]["through"] for e in reversed(entries) if _is(e, "summary")),
        0,
    )


# ---------- what the page is sent ----------


def _rows(snapshot: Snapshot, *, fetch: bool = True) -> list[dict]:
    """The rows of `snapshot` still there, as the page draws them; without `fetch`,
    only those this Mac holds (`Provider.get`)."""
    provider = apps.PROVIDERS.get(snapshot.app)
    wanted = [ref.id for ref, _ in snapshot.rows]
    if provider is None or not wanted:
        return []
    try:
        found = provider.get(wanted, snapshot.what, fetch=fetch)
    except (Unreachable, NotConnected) as exc:
        log.warning(
            "the rows of a %s snapshot could not be read: %r", snapshot.app, exc
        )
        return []
    return [
        {"ref": ref.page(), "pos": pos, **found[ref.id].fields}
        for ref, pos in snapshot.rows
        if ref.id in found and found[ref.id].ref.kind == ref.kind
    ]


def _page(snapshot: Snapshot, opened: dict | None, *, fetch: bool = True) -> dict:
    return {
        "id": snapshot.id,
        "app": snapshot.app,
        "what": None if snapshot.what is None else snapshot.what.page(),
        "rows": _rows(snapshot, fetch=fetch),
        "next": None,
        "open": opened,
    }


def show(snapshot: Snapshot) -> Event:
    """The ``show`` event: the rows still there with their fields, the open item in
    full as the page shows it (without the model's text); `CLOSED` for a close."""
    if snapshot.app is None:
        return Event("show", data=dict(CLOSED))
    opened = None
    if snapshot.open is not None:
        provider = apps.PROVIDERS.get(snapshot.app)
        try:
            item = provider.open(snapshot.open.id) if provider is not None else None
        except (NotFound, Unreachable, NotConnected) as exc:
            log.warning("an open %s could not be read: %r", snapshot.open.kind, exc)
            item = None
        if item is not None:
            opened = opened_page(item)
    return Event("show", data=_page(snapshot, opened))


def shown_part(snapshot: Snapshot) -> dict:
    """A tool's snapshot of a list or an item (not a close, which is no part) as a part
    of its turn read back: its rows resolved now from what this Mac holds, with no call
    out (an item gone since, or not held, is left out; `count` keeps how many were
    shown), the open item by its ref."""
    opened = None if snapshot.open is None else snapshot.open.page()
    return {
        "type": "shown",
        "show": _page(snapshot, opened, fetch=False),
        "count": len(snapshot.rows),
    }


def changed(refs: Sequence[Ref | dict]) -> Event | None:
    """The ``changed`` event for `refs` (each a `Ref` or its page form), of the kinds
    of `KINDS` only; None when none is left."""
    given = [ref if isinstance(ref, Ref) else Ref(**ref) for ref in refs]
    kept = [ref.page() for ref in given if ref.kind in KINDS]
    return Event("changed", data={"refs": kept}) if kept else None


# ---------- a change by hand ----------


def named(item: Item) -> str | None:
    """What `item` is called in a quiet line (`NAMED_BY`, `NAMED`), or None."""
    for key in NAMED_BY.get(item.ref.kind, NAMED):
        if isinstance(item.fields.get(key), str):
            return item.fields[key]
    return None


def _now(app: str, ref: Ref) -> Item | None:
    """The item `ref` as it is now, or None when it is not there."""
    provider = apps.PROVIDERS.get(app)
    if provider is None:
        return None
    try:
        return provider.get([ref.id]).get(ref.id)
    except (Unreachable, NotConnected) as exc:
        log.warning("a %s changed by hand could not be read: %r", ref.kind, exc)
        return None


def _unnamed(item: Item, action: str) -> str | None:
    """The line of a change by hand to `item` when its text is others'
    (`HAND_UNNAMED`), else None."""
    if not item.outside_text:
        return None
    kind = "invitation" if item.fields.get("invited_by") else item.ref.kind
    return HAND_UNNAMED.get((kind, action))


def hand_line(
    thread_id: str | None,
    app: str,
    action: str,
    refs: Sequence[Ref],
    *,
    db_path: Path,
    before: Item | None = None,
) -> str | None:
    """Write the quiet line of a change by hand into the chat `thread_id`, under its
    latest turn, as a ``hand_change`` note (``{"app", "action", "refs", "line"}``),
    written by code from the item's own text as it is after the change, or, when it is
    gone (deleted), as it was (`before`, the item read before the change); an item
    whose text others wrote is named by what it is (`HAND_UNNAMED`). An edit that
    renamed it names it as it was too (`HAND_RENAMED`); a change of a second item
    (`refs[1]`: the space a thing is filed into) names that one as it is after. Only
    while the chat is still there (`record.append_note`'s `existing`). The line
    written; None with no chat, a chat that is gone or has no turn yet, or no item to
    name."""
    if thread_id is None or not refs:
        return None
    thread = conversations.get_thread(thread_id, db_path=db_path)
    if thread is None or thread.status == "deleted":
        return None
    turn_id = next(
        (
            e.turn_id
            for e in reversed(thread_record.entries(thread_id, db_path=db_path))
            if e.turn_id is not None
        ),
        None,
    )
    if turn_id is None:
        return None
    item = _now(app, refs[0]) or before
    written = None if item is None else _unnamed(item, action)
    if written is None:
        name = None if item is None else named(item)
        was = None if before is None else named(before)
        said = HAND_EDITS.get((refs[0].kind, action)) or HAND_LINES.get(
            action, HAND_OTHER
        )
        if was is not None and name is not None and was != name:
            said = HAND_RENAMED.get((refs[0].kind, action), said)
        second = _now(app, refs[1]) if len(refs) > 1 else None
        into = None if second is None else named(second)
        written = said.format(
            name=plain(name or refs[0].kind),
            action=action,
            before=plain(was or ""),
            space=plain(into or refs[-1].kind),
            n=len(refs) - 1,
        )
    data = {
        "app": app,
        "action": action,
        "refs": [ref.page() for ref in refs],
        "line": written,
    }
    try:
        thread_record.append_note(
            thread_id, turn_id, HAND, data, existing=True, db_path=db_path
        )
    except thread_record.RecordError:
        thread = conversations.get_thread(thread_id, db_path=db_path)
        if thread is not None and thread.status != "deleted":
            raise
        return None  # deleted meanwhile
    return written


def hand_part(data: dict) -> dict:
    """A ``hand_change`` note's data as a part of its turn read back."""
    return {"type": "hand", "line": data["line"], "refs": data["refs"]}


# ---------- the questions waiting ----------


def waiting(*, db_path: Path) -> list[dict]:
    """The questions waiting across chats, oldest first, as ``GET /v0/waiting`` lists
    them: ``{"thread_id", "request_id", "title", "thread_title", "refs"}``, the
    question's title and the items it acts on as its card was made."""
    with conversations.connect(db_path) as db:
        rows = db.execute(
            "SELECT e.thread_id, e.payload, c.title FROM thread_entries e "
            "JOIN conversations c ON c.thread_id = e.thread_id "
            "WHERE e.kind = 'note' "
            "AND json_extract(e.payload, '$.what') = 'approval_requested' "
            "AND c.status != 'deleted' ORDER BY e.id"
        ).fetchall()
    open_requests: dict[str, dict[str, thread_record.ToolRequest]] = {}
    found = []
    for row in rows:
        thread_id = row["thread_id"]
        if thread_id not in open_requests:
            open_requests[thread_id] = {
                r.id: r
                for r in thread_record.unanswered_requests(thread_id, db_path=db_path)
                if r.still_open
            }
        data = json.loads(row["payload"])["data"]
        asked = open_requests[thread_id].get(data["request_id"])
        if asked is None or not between_turns.undecided(thread_id, asked, db_path):
            continue
        decision = data.get("decision") or {}
        found.append(
            {
                "thread_id": thread_id,
                "request_id": data["request_id"],
                "title": decision.get("title", ""),
                "thread_title": row["title"],
                "refs": decision.get("refs", []),
            }
        )
    return found


def is_waiting(ref: Ref, *, db_path: Path) -> bool:
    """Whether a waiting question acts on `ref` (its card's `refs`)."""
    return any(ref.page() in asked["refs"] for asked in waiting(db_path=db_path))
