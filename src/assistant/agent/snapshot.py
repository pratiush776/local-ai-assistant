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

The model reads a snapshot in full only in its own turn: beside the person's message,
or after the result of the tool that made it (`render`, the one place its wording
lives, the rows read from the app's provider). From the end of its turn on (its turn's
``cleared`` note) it reads as one line (`line`), so what comes before the newest
message stays as the model server read it. `texts` lays both out for the request
builder. A number in a request names a row of the snapshot its reply was written from
(`written_from`, `resolve`): a tool asks for it through `number`, and reads that
snapshot through `seen` (and the rows of a list as the chat was last shown it through
`listed_before`), under the request the turn engine runs (`request`); with
none, Splash asks, naming the chat's last list of that kind. A question asked before a
change names the items its yes acts on (`asked`).

Here too: the ``show`` and ``changed`` events of a turn's stream (`show`, `changed`),
the ``shown`` and ``hand`` parts of a chat read back (`shown_part`, `hand_part`), the
quiet line a change by hand leaves in the chat (`hand_line`), and the questions waiting
across chats (`waiting`, `is_waiting`).
"""

import json
import logging
import secrets
from collections.abc import Callable, Collection, Iterable, Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from pathlib import Path

from assistant import apps
from assistant.agent import between_turns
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
from assistant.conversations import record as thread_record
from assistant.conversations import store as conversations
from assistant.events import Event
from assistant.tools.tool import Failure

log = logging.getLogger(__name__)

MOST_ROWS = 20  # rows a message's screen may name at most
NOTE = "snapshot"  # the note that keeps a snapshot with its turn
HAND = "hand_change"  # the note that keeps the quiet line of a change by hand
# The note that keeps, for a turn, the tools whose text written by others its requests
# carried (the rows and open item of a snapshot of outside text, a picture, earlier web
# sentences in a reply hint): read as part of what the turn has read, across a pause at
# a question.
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
LINE = "[A list of {count} was shown here{what}. Its numbers no longer apply.]"
LINE_OPEN = "[One {noun} was shown here. Its number no longer applies.]"
LINE_EMPTY = "[An empty list of {nouns} was shown here{what}.]"
HAND_SEEN = "[On the user's screen, by hand: {line}]"
# What a tool is told when a number names nothing (`number`): the model asks.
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
class Rendered:
    """A snapshot as the model reads it in full (`render`): its `text`; whether that
    carries outside words in the list or open item, and the refs that are gone.
    Keep both sources so the approval warning matches what the model read."""

    text: str
    rows_outside: bool
    open_outside: bool
    gone: tuple[Ref, ...]

    @property
    def outside_text(self) -> bool:
        return self.rows_outside or self.open_outside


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


def written_from(thread_id: str, request_id: str, *, db_path: Path) -> Snapshot | None:
    """The snapshot the reply holding `request_id` was written from: the newest one
    recorded in its turn before it (the one it read in full); None when its turn had
    none (an older turn's reads as one line, and names nothing)."""
    entries = thread_record.entries(thread_id, db_path=db_path)
    reply = next(
        (
            e
            for e in entries
            if e.kind == "assistant"
            and any(r["id"] == request_id for r in e.payload["requests"])
        ),
        None,
    )
    if reply is None:
        return None
    return latest_in([e for e in entries if e.id < reply.id], reply.turn_id)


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


def resolve(snapshot: Snapshot | None, number: int, kind: str) -> Ref | None:
    """The ref at position `number` of `snapshot`, of `kind`; None: the turn asks."""
    if snapshot is None:
        return None
    return next(
        (ref for ref, pos in snapshot.rows if pos == number and ref.kind == kind), None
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
    (its id and database), which `number` and `results_of` read."""
    token = _settling.set((written, chat))
    try:
        yield
    finally:
        _settling.reset(token)


def _chat() -> tuple[str, Path] | None:
    """The chat of the request being run (`request`) or settled (`settling`)."""
    place = _running.get()
    if place is not None:
        return place[0], place[2]
    settled = _settling.get()
    return None if settled is None else settled[1]


def results_of(names: Collection[str]) -> list[str]:
    """What the tools `names` gave back in the chat of the request being run or
    settled, newest first; none outside one."""
    chat = _chat()
    if chat is None:
        return []
    return [
        entry.payload["result"]
        for entry in reversed(thread_record.entries(chat[0], db_path=chat[1]))
        if entry.kind == "tool"
        and entry.payload["tool_name"] in names
        and entry.payload["ms"] is not None
    ]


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
    thread_id, request_id, db_path = place
    entries = thread_record.entries(thread_id, db_path=db_path)
    reply = next(
        (
            e
            for e in entries
            if e.kind == "assistant"
            and any(r["id"] == request_id for r in e.payload["requests"])
        ),
        None,
    )
    if reply is None:
        return ((), (), ())
    kept = [
        Snapshot.of(e.payload["data"])
        for e in entries
        if e.id < reply.id and e.turn_id == reply.turn_id and _is(e, NOTE)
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
    ``refs``, as its ``approval_requested`` note keeps them), under `request`: what a
    yes to it acts on, and nothing else. None outside a request, or before any
    question was asked about it (its check, its card being made); none at all for a
    question kept without them."""
    place = _running.get()
    if place is None:
        return None
    thread_id, request_id, db_path = place
    for entry in reversed(thread_record.entries(thread_id, db_path=db_path)):
        data = entry.payload.get("data") if entry.kind == "note" else None
        if _is(entry, "approval_requested") and data.get("request_id") == request_id:
            decision = data.get("decision") or {}
            return tuple(Ref(**ref) for ref in decision.get("refs", []))
    return None


def number(n: int, kind: str) -> Ref:
    """The item of `kind` that the number `n` of the request being run names, in the
    snapshot its reply was written from (`seen`, `resolve`). Naming none is a
    `Failure` the model reads: no such row (`NO_SUCH_ROW`), or, when its reply was
    written from no list of that kind, a question for the user that names the chat's
    last list of that kind (`_last_of`): one Splash showed (`NOTHING_NAMED`), or one
    the person had open (`NOTHING_OPENED`); there is no silent fall-back to an older
    list."""
    chat = _chat()
    seen_from = seen()
    ref = resolve(seen_from, n, kind)
    if ref is not None:
        return ref
    of_kind = seen_from is not None and any(r.kind == kind for r, _ in seen_from.rows)
    if of_kind:
        words = _words(seen_from.app)
        noun = words.noun if words else kind
        rows = len(seen_from.rows)
        count = words.count(rows) if words else str(rows)
        raise Failure(NO_SUCH_ROW.format(noun=noun, n=n, count=count))
    nouns = next(
        (app.nouns for app in apps.APPS.values() if kind in _kinds_of(app.name)),
        "items",
    )
    shown = None if chat is None else _last_of(chat[0], kind, db_path=chat[1])
    if shown is None:
        raise Failure(NOTHING_AT_ALL.format(nouns=nouns, n=n))
    words = _words(shown.app)
    said = NOTHING_OPENED if shown.source == "screen" else NOTHING_NAMED
    raise Failure(
        said.format(
            nouns=nouns,
            n=n,
            count=words.count(len(shown.rows)) if words else len(shown.rows),
            label=shown.what.label if shown.what is not None else shown.app,
        )
    )


def _last_of(thread_id: str, kind: str, *, db_path: Path) -> Snapshot | None:
    """The chat's most recent snapshot with rows of `kind`, which the question about
    a bare number of that kind names; None when it showed none."""
    for entry in reversed(thread_record.entries(thread_id, db_path=db_path)):
        if _is(entry, NOTE):
            kept = Snapshot.of(entry.payload["data"])
            if any(ref.kind == kind for ref, _ in kept.rows):
                return kept
    return None


def _kinds_of(app: str) -> tuple[str, ...]:
    provider = apps.PROVIDERS.get(app)
    return provider.kinds if provider is not None else ()


# ---------- what the model reads ----------


def _fence(tool: str | None) -> tuple[str, str]:
    """The untrusted-data fence around text written by others, made by
    `record.fence_for` for `tool` (the app's list or open tool, as for its results;
    the app's name for an app with none, Knowledge)."""
    fence = thread_record.fence_for(tool) if tool else None
    return (fence[0], fence[1]) if fence else ("", "")


def render(snapshot: Snapshot) -> Rendered:
    """The snapshot in full, as the model reads it in its own turn: its rows with their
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
        return Rendered(text, False, False, ())
    shown: list[tuple[int, Item]] = []
    gone: list[Ref] = []
    gone_lines: list[str] = []
    for ref, pos in snapshot.rows:
        item = found.get(ref.id)
        if item is None or item.ref.kind != ref.kind:
            gone.append(ref)
            gone_lines.append(GONE_ROW.format(noun=words.noun.capitalize(), pos=pos))
        else:
            shown.append((pos, item))
    # rows of a kind of others' text, or one row that is (an invitation): fenced whole
    outside = any(item.has_outside_text for _, item in shown)
    parts: list[str] = []
    if words.face is not None and not snapshot.rows and snapshot.open is None:
        # an app whose screen draws no list (Clock): its one line
        parts.append(words.face)
    elif not snapshot.rows and snapshot.open is None and not _empty(provider, snapshot):
        # no rows given, and the list is not known to be empty: still loading, say
        label = snapshot.what.label if snapshot.what is not None else words.nouns
        parts.append(
            ROWS_NOT_KNOWN.format(title=words.title, what=label, nouns=words.nouns)
        )
    elif shown or snapshot.open is None:
        if not shown and words.empty is not None and snapshot.what is not None:
            parts.append(words.empty.format(what=snapshot.what.label))
        else:
            head = words.rows_head.format(count=words.count(len(shown)))
            fence = words.list_tool or words.name
            opening, closing = _fence(fence) if outside else ("", "")
            lines = "\n".join(f"{pos}. {item.line}{item.more}" for pos, item in shown)
            parts.append(f"{head}\n{opening}{lines}{closing}\n{words.rows_tail}")
    parts += gone_lines
    open_outside = False
    if snapshot.open is not None:
        opened = _opened_text(provider, snapshot.open)
        if opened is None:
            gone.append(snapshot.open)
            parts.append(GONE_OPEN.format(noun=words.noun))
        else:
            pos = next((p for r, p in snapshot.rows if r == snapshot.open), None)
            head = (
                words.open_head.format(n=pos)
                if pos is not None and words.open_head
                else OPEN_ALONE.format(noun=words.noun)
            )
            opened_text, open_outside = opened
            fence = words.open_tool or words.name
            opening, closing = _fence(fence) if open_outside else ("", "")
            parts.append(f"{head}\n{opening}{opened_text}{closing}\n{words.open_tail}")
    return Rendered("\n\n".join(parts), outside, open_outside, tuple(gone))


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
    """The one-line form of a snapshot whose turn has ended: "[A list of 8 emails was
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
    count = words.count(len(snapshot.rows)) if words else f"{len(snapshot.rows)} items"
    return LINE.format(count=count, what=f" ({label})" if label else "")


def _reads(snapshot: Snapshot, rendered: Rendered) -> list[str]:
    """The tools whose text written by others `rendered` carries: the app's list tool
    for its rows, its open tool for its open item (as their results are named); the
    app's name for an app with no such tool (Knowledge), as its fence is."""
    words = _words_of(snapshot)
    if not rendered.outside_text or words is None:
        return []
    read = []
    if rendered.rows_outside:
        read.append(words.list_tool or words.name)
    if rendered.open_outside:
        name = words.open_tool or words.name
        if name not in read:
            read.append(name)
    return read


def texts(
    entries: Sequence[thread_record.Entry], rendered: Callable[[Snapshot], Rendered]
) -> tuple[dict[int, str], list[str]]:
    """What the model reads, by entry id, of what was on the screen and shown
    (`builder.build`'s `snapshots`): before a message, the quiet lines of the changes
    by hand made since the message before it, then its screen's snapshot; after a
    result, the snapshot of the list or item it showed. A snapshot is read in full
    (`rendered`, the caller's `render` kept for the turn) until its turn's ``cleared``
    note, as one line (`line`) from then on. Nothing is added in its turn by the item
    an app's open tool opened (Mail's `read_email`), or a tool whose result holds its text
    (`App.opened_by`: Mail's `draft_email`), beside the list it was opened from: its
    result already holds the one, and its turn already read the other. Neither do
    a close and the empty list of an app's list tool: their results say it. Also: the
    tools whose text written by others the full ones carry (`_reads`)."""
    ended = {e.turn_id for e in entries if _is(e, "cleared")}
    tools = {
        request["id"]: request["name"]
        for e in entries
        if e.kind == "assistant"
        for request in e.payload["requests"]
    }
    every = [
        words for app in apps.APPS.values() for words in (app, *app.lists.values())
    ]
    opened = {
        request_id
        for request_id, name in tools.items()
        if any(name == words.open_tool or name in words.opened_by for words in every)
    }
    listing = {
        request_id
        for request_id, name in tools.items()
        if any(name == words.list_tool for words in every)
    }
    messages: dict[str, int] = {}
    results: dict[str, int] = {}
    for e in entries:
        if e.kind == "user" and e.turn_id not in messages:
            messages[e.turn_id] = e.id
        elif e.kind == "tool":
            results[e.payload["request_id"]] = e.id
    users = [e.id for e in entries if e.kind == "user"]
    beside: dict[int, list[str]] = {}
    reads: list[str] = []
    for e in entries:
        if _is(e, HAND):
            after = next((u for u in users if u > e.id), None)
            if after is not None:
                seen = HAND_SEEN.format(line=e.payload["data"]["line"])
                beside.setdefault(after, []).append(seen)
            continue
        if not _is(e, NOTE):
            continue
        snapshot = Snapshot.of(e.payload["data"])
        if snapshot.app is None:
            continue
        if snapshot.source == "screen":
            target = messages.get(e.turn_id)
        else:
            target = results.get(snapshot.request_id)
        if target is None:
            continue
        found_none = (
            snapshot.request_id in listing
            and not snapshot.rows
            and snapshot.open is None
        )
        if e.turn_id in ended:
            beside.setdefault(target, []).append(line(snapshot))
        elif snapshot.source == "screen" or not (
            snapshot.request_id in opened or found_none
        ):
            full = rendered(snapshot)
            beside.setdefault(target, []).append(full.text)
            reads += [name for name in _reads(snapshot, full) if name not in reads]
    return {target: "\n\n".join(lines) for target, lines in beside.items()}, reads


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
    for field in NAMED_BY.get(item.ref.kind, NAMED):
        if isinstance(item.fields.get(field), str):
            return item.fields[field]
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
