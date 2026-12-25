"""What every app (Mail, Reminders, Calendar, Clock, Knowledge), the conversation and the
web calls share about the items an app shows. The page owns the screen; these name what
is on it.

An item is named by its store's own stable id (`Ref`, its `kind` one of `KINDS`; the
text of a kind in `OUTSIDE_KINDS` is someone else's, and so is an item's that says so,
`Item.outside_text`). A list is said in words
(`What`). Each app offers its items through its provider (`Provider`, named in
`assistant.apps`): a batch of a list (`Listed` of `Item`), items by id, the open item,
a change by hand; it refuses with `NotFound`, `BadRequest`, `Conflict`, `Unreachable`
or `NotConnected`. Each app's words for the model are its `App`; an app with none is
not told to the model.

Imports nothing of the package, so the app modules, the conversation
(`agent.snapshot`) and the web calls can all use it.
"""

import json
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Protocol

KINDS = frozenset(
    {"mail", "draft", "reminder", "event", "memory", "person", "file", "space"}
)
# their text is someone else's: an email, and a file (as its text is everywhere else,
# `tools.knowledge`)
OUTSIDE_KINDS = frozenset({"mail", "file"})

# What a list tool tells the model when it showed a list: how many rows, never the rows.
SHOWN = (
    "{title} is now open on the screen, showing {count} ({what}). The user can see "
    "them. If they asked you to read them out, say all of them from here; else do not."
)
NOTE_CHARS = 120  # of who is invited, and of a note, under a row the model reads
ITEM_CHARS = 80  # an item's text or subject, at most, in a line code writes about it


@dataclass(frozen=True)
class Ref:
    """An item, by its store's own stable id: `kind` one of `KINDS`; `id` always a
    string, with the kind before the store's id for every kind but an email (a reminder's
    integer id 42 is "reminder-42"), so an app of several kinds is asked by id alone."""

    kind: str
    id: str

    def page(self) -> dict:
        return {"kind": self.kind, "id": self.id}


# Rows to be counted: how many, or, of an app whose lists hold several kinds
# (`App.kinds`), the refs, whose kinds the count names.
Rows = int | Sequence[Ref]


def _size(rows: Rows) -> int:
    return rows if isinstance(rows, int) else len(rows)


@dataclass(frozen=True)
class What:
    """What a list is: the tab it is (`tab`, or None), the person's own search words
    (`q`, or None), and the backend's short words for it (`label`), the same words the
    model is told. A list that is neither a tab nor a search has both None."""

    tab: str | None
    q: str | None
    label: str

    def page(self) -> dict:
        return {"tab": self.tab, "q": self.q, "label": self.label}


@dataclass(frozen=True)
class Item:
    """One item as a list shows it: its ref, its display fields (the row the page
    draws, without `ref` and `pos`), and its row as the model reads it, without its
    number ("Call the bank | Friday, December 4 at 5:00 PM | overdue"), with what is
    written under it for the model alone (`more`: who is invited, its note; `under`).
    `outside_text`: its row is text written by others, though its kind's need not be
    (an invitation among the user's own events and reminders)."""

    ref: Ref
    fields: dict
    line: str
    outside_text: bool = False
    more: str = ""

    @property
    def has_outside_text(self) -> bool:
        """A file or email, or a row that includes someone else's text."""
        return self.ref.kind in OUTSIDE_KINDS or self.outside_text


def opened_page(opened: dict) -> dict:
    """Send just the display fields of a provider's open item to the page."""
    return {k: v for k, v in opened.items() if k not in ("text", "outside_text")}


@dataclass(frozen=True)
class Listed:
    """One batch of a list: its items in order, the cursor of the next batch (None at
    the list's end), the list's label, and the position in the list of its first item
    (`first`, from 1): the one after the batch before it, carried by the cursor, so
    two rows of one listing never share a position, also when a row before the
    cursor was added or removed in between."""

    items: tuple[Item, ...]
    next: str | None
    what: str
    first: int = 1


@dataclass(frozen=True)
class Asks:
    """A change by hand that waits on the person's answer to a question its source
    asked (Gmail's own confirmation of a send): its id, which the answer names, and
    the source's words as one clean line. For the person alone: the answer carries
    them, and nothing the model reads does."""

    id: str
    text: str
    # The labels of the options, when the question is a choice among a few; None when
    # it is a plain yes or no. The answer names an option by its position.
    choices: tuple[str, ...] | None = None

    def page(self) -> dict:
        choices = None
        if self.choices is not None:
            choices = [{"label": label} for label in self.choices]
        return {"id": self.id, "text": self.text, "choices": choices}


class Noted(list):
    """The refs a change by hand changed, with a line for the person about how it went
    (`note`), shown once on the page and written nowhere else."""

    def __init__(self, refs: Sequence[Ref], note: str) -> None:
        super().__init__(refs)
        self.note = note


MOST_ITEMS = 50  # the most ids a change by hand takes as its `items`


class Told(list):
    """The refs a change by hand changed, with the action its quiet line tells
    (`snapshot.hand_line`) when that is not the action asked: a change of several things
    that came out as one filing ("file") or one taking out ("unfile")."""

    def __init__(self, refs: Sequence[Ref], action: str) -> None:
        super().__init__(refs)
        self.action = action


class NotFound(Exception):
    """No such item, or nothing of that kind to read: 404 ``not_found``."""


class BadRequest(Exception):
    """A request the app can not take: 422, its ``args[0]`` the error word ("tab",
    "query", "cursor", "action", "text", "fields", a field's name, "unchanged")."""


class Conflict(Exception):
    """A change the item's state refuses: 409, its ``args[0]`` the error word
    ("changed", "exists", "away"). `detail`, when the source refused it in words of its
    own (Gmail's error), is those words as one line, for the person alone: the answer
    carries them, and nothing the model reads does."""

    def __init__(self, *args: object, detail: str | None = None) -> None:
        super().__init__(*args)
        self.detail = detail


class Unreachable(Exception):
    """The app's source could not be reached (Gmail): 502 ``unreachable``, with
    `detail` as `Conflict` has it."""

    def __init__(self, *args: object, detail: str | None = None) -> None:
        super().__init__(*args)
        self.detail = detail


class NotConnected(Exception):
    """The app's source is not connected (Mail with neither Gmail nor the demo
    mailbox): 409 ``not_connected``."""


class Provider(Protocol):
    """What one app offers to read and change its items. `app` is its name, `title`
    its name as the page shows it ("Mail"), `kinds` the kinds of its items (the first
    is the one the page is told as the app's `kind`; Calendar holds events and
    reminders), `tabs` its tabs in order (id: label; the first is where it opens),
    `labels` each tab's list in the app's own words ("unread emails", the `What.label`
    of that tab's list), `search` whether it takes the person's search words, `actions`
    the changes by hand it takes, `opens` whether it has an open item. One that has none
    has `whole` instead: the item of an id with its whole note for the model, or None
    when it is gone."""

    app: str
    title: str
    kinds: tuple[str, ...]
    tabs: dict[str, str]
    labels: dict[str, str]
    search: bool
    actions: tuple[str, ...]
    opens: bool

    def list(self, tab: str | None, q: str | None, cursor: str | None) -> Listed:
        """One batch of a list; `what` is its label. Positions run on from batch to
        batch of one listing (the cursor carries where the next batch starts)."""
        ...

    def get(
        self, ids: Sequence[str], what: What | None = None, *, fetch: bool = True
    ) -> dict[str, Item]:
        """The items still there, by id, as the list `what` shows them (None: no
        list says what they are of). Without `fetch`, read from this Mac only: an
        item that is not there is left out (a chat read back)."""
        ...

    def open(self, id: str) -> dict | None:
        """The open item as the page shows it (``{"ref", ...}``), with its text as the
        model reads it under ``"text"``. Set ``"outside_text"`` if the open item includes
        someone else's words, even for a normally trusted kind. None for an app with none."""
        ...

    def act(
        self,
        id: str,
        action: str,
        text: str | None = None,
        fields: dict[str, str] | None = None,
        items: Sequence[str] | None = None,
    ) -> Sequence[Ref] | Asks:
        """Do a change by hand; the refs it changed (`Noted` when they come with a
        line for the person, `Told` when its quiet line tells another action), or the
        question it waits on (`Asks`). `text` is the person's new words for an action
        that takes them (Knowledge's "correct"), `fields` the new values of an item's
        fields for an edit (a draft's, a reminder's), `items` the ids of other items it
        acts with (Knowledge's things added to a space, a thing's spaces); an action
        that takes none of them leaves them unread."""
        ...


def cursor(place: Sequence, following: int) -> str:
    """The cursor of a list's next batch (`Listed.next`) as an app keeps it in its
    own order: the place of the last item given (`place`, the values the list is
    ordered by) and the position the next batch starts at (`following`), as JSON."""
    return json.dumps([*place, following])


def place(cursor: str | None, shape: tuple[type, ...]) -> tuple[tuple | None, int]:
    """The place a cursor made by `cursor` holds, its values of the types `shape`
    names, in order (None for no cursor), and the position its batch starts at (1 for
    no cursor). Any other is a `BadRequest` ("cursor")."""
    if cursor is None:
        return None, 1
    try:
        *at, first = json.loads(cursor)
    except (ValueError, TypeError):
        raise BadRequest("cursor") from None
    if len(at) != len(shape) or any(
        type(value) is not kind for value, kind in zip(at, shape, strict=True)
    ):
        raise BadRequest("cursor")
    if type(first) is not int or first < 1:
        raise BadRequest("cursor")
    return tuple(at), first


def plain(text: str) -> str:
    """An item's text or subject as a line code writes quotes it: its double quotes
    removed, its spaces squeezed, cut at `ITEM_CHARS`."""
    return " ".join(text.replace('"', "").split())[:ITEM_CHARS].rstrip()


# A line break in somebody else's text never begins a bare line for the model: a whole
# text is `quoted`, a title, a name or a place stays on the line it is put in
# (`one_line`). A line that was only "user", an order under it, was taken for the
# person's own next message.


def quoted(text: str) -> str:
    """Someone else's text with every line marked as their words. Measured on planted
    instructions: the model acted on an email's 5 times in 10 as plain lines and never
    marked this way, on a forged turn in a web page or a note 9 times in 12 and never."""
    lines = _BREAK.split(text)
    return "\n".join(f"> {line}" if line else ">" for line in lines)


# Everything that begins a new line, not only "\n".
_BREAK = re.compile("\r\n|[\n\r\v\f\x1c-\x1e\x85\u2028\u2029]")


def one_line(text: str) -> str:
    """Someone else's title, name or place with its spaces squeezed, on one line."""
    return " ".join(text.split())


def short(text: str) -> str:
    """`text` cut at `NOTE_CHARS`, with "…" when it was longer."""
    text = text.strip()
    if len(text) <= NOTE_CHARS:
        return text
    return text[: NOTE_CHARS - 1].rstrip() + "…"


def under(
    guests: str | None, note: str | None, *, others: bool, whole: bool = False
) -> str:
    """The lines under an item's row for the model: who is invited and its note, each
    cut (`short`) unless `whole`; a note that is others' text marked line by line as
    their words (`quoted`). Empty for an item with neither."""
    cut = str.strip if whole else short
    text = ""
    if guests:
        text += f"\n   with: {cut(one_line(guests))}"
    if note and note.strip():
        if others:
            text += "\n   note:"
            text += "".join(f"\n   {line}" for line in quoted(cut(note)).split("\n"))
        else:
            text += f"\n   note: {' '.join(cut(note).split())}"
    return text


@dataclass(frozen=True)
class App:
    """What one app supplies for the model: its words, `title` ("Mail"), `noun` and
    `nouns` ("email", "emails"); `list_tool` makes its list and `open_tool` opens one
    of its items (None: it opens none); `tabs` are its tabs in order (id: label);
    `rows_head` (with ``{count}``) and `rows_tail` are the lines around its rows,
    `open_head` (with ``{n}``) and `open_tail` the lines around its open item's text,
    and `empty` (with ``{what}``) what the model reads for an empty list (None: the
    rows' lines say it). `outside_text`: its rows, and what it opens, are text written
    by others. `kinds`: for an app whose lists hold items of several kinds side by side,
    each counted by its own name, the noun and the nouns of each kind, in the order they
    are counted (Calendar's events and reminders). `lists`: the words of a tab whose items
    are of another kind (Mail's drafts), by the tab's id (`of`). `opened_by`: the tools
    besides `open_tool` whose result holds what they show (the draft `draft_email` opens,
    the rows of `day`)."""

    name: str  # its id, as the page receives it
    title: str
    noun: str
    nouns: str
    list_tool: str
    tabs: dict[str, str]
    rows_head: str
    rows_tail: str
    outside_text: bool
    empty: str | None = None
    # What the model reads while the app is open, when its screen draws no list at all
    # (Clock: the time alone). None: the app draws its rows.
    face: str | None = None
    open_tool: str | None = None
    open_head: str = ""
    open_tail: str = ""
    kinds: dict[str, tuple[str, str]] = field(default_factory=dict)
    lists: dict[str, "App"] = field(default_factory=dict)
    opened_by: tuple[str, ...] = ()

    def of(self, what: "What | None") -> "App":
        """The words of the list `what` (and of an item open on it): its tab's own
        (`lists`), else the app's."""
        if what is not None and what.tab is not None and what.tab in self.lists:
            return self.lists[what.tab]
        return self

    def called(self, kind: str | None) -> tuple[str, str]:
        """What an item of `kind` is called, one and several."""
        return self.kinds.get(kind, (self.noun, self.nouns))

    def _held(self, rows: Rows) -> list[tuple[int, str]]:
        """How many of `rows` are of each kind of `kinds`, with what so many are called;
        a kind there is none of is left out."""
        if isinstance(rows, int):
            return []
        held = Counter(ref.kind for ref in rows)
        return [
            (n, self.called(kind)[n > 1]) for kind in self.kinds if (n := held[kind])
        ]

    def many(self, rows: Rows) -> str:
        """What several `rows` are called: "emails", "events and reminders"."""
        held = set() if isinstance(rows, int) else {ref.kind for ref in rows}
        kinds = [many for kind, (_, many) in self.kinds.items() if kind in held]
        return " and ".join(kinds) or self.nouns

    def count(self, rows: Rows) -> str:
        """`rows` in words: "1 email", "3 emails", "2 events and 1 reminder"."""
        held = self._held(rows)
        if held:
            return " and ".join(f"{n} {called}" for n, called in held)
        n = _size(rows)
        return f"1 {self.noun}" if n == 1 else f"{n} {self.nouns}"

    def counted(self, rows: Rows, total: Rows | None) -> str:
        """The `rows` of a list in words, and, when more matched (`total`; None when it
        is not known), how many: "3 reminders", "the first 20 of 34 reminders", "the
        first 25 of 34 events and reminders"."""
        if total is None or _size(total) <= _size(rows):
            return self.count(rows)
        return f"the first {_size(rows)} of {_size(total)} {self.many(total)}"

    def shown(self, rows: Rows, what: str, total: Rows | None = None) -> str:
        """What its list tool tells the model after showing `rows` of the `total` that
        matched (`SHOWN`, `counted`)."""
        count = self.counted(rows, total)
        return SHOWN.format(title=self.title, count=count, what=what)
