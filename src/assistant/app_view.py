"""What every app (Mail, Reminders, Calendar, Clock), the conversation and the web
calls share about the items an app shows. The page owns the screen; these name what is
on it.

An item is named by its store's own stable id (`Ref`, its `kind` one of `KINDS`; the
text of a kind in `OUTSIDE_KINDS` is someone else's). A list is said in words
(`What`). Each app offers its items through its provider (`Provider`, named in
`assistant.apps`): a batch of a list (`Listed` of `Item`), items by id, the open item,
a change by hand; it refuses with `NotFound`, `BadRequest`, `Unreachable` or
`NotConnected`. Each app's words for the model are its `App`.

Imports nothing of the package (but `tools.tool`, for the shims at the end), so the app
modules, the conversation (`agent.snapshot`) and the web calls can all use it.
"""

from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from typing import Any, ClassVar, Protocol

from assistant.tools.tool import Failure, ToolResult

KINDS = frozenset({"mail", "reminder", "event"})
OUTSIDE_KINDS = frozenset({"mail"})  # their text is someone else's

# What a list tool tells the model when it showed a list: how many rows, never the rows.
SHOWN = (
    "{title} is now open on the screen, showing {count} ({what}). The user can see "
    "them. Say one short line."
)
# The line above the list with details the model reads when the person asked something
# about the list shown (the result's ``details``; `context.builder.LIST_QUESTION`). Not
# sampled.
DETAILS_HEAD = "{title} is now open on the screen, showing {count} ({what}):"
# The refusal of a request whose number named an item that is gone by its turn. Not
# sampled.
GONE = '"{name}" is no longer on the list.'
ITEM_CHARS = 80  # an item's text or subject, at most, in a line code writes about it


@dataclass(frozen=True)
class Ref:
    """An item, by its store's own stable id: `kind` one of `KINDS`; `id` always a
    string (a reminder's integer id 42 is "42")."""

    kind: str
    id: str

    def page(self) -> dict:
        return {"kind": self.kind, "id": self.id}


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
    number ("Call the bank | Friday, December 4 at 5:00 PM | overdue")."""

    ref: Ref
    fields: dict
    line: str


@dataclass(frozen=True)
class Listed:
    """One batch of a list: its items in order, the cursor of the next batch (None at
    the list's end), and the list's label."""

    items: tuple[Item, ...]
    next: str | None
    what: str


class NotFound(Exception):
    """No such item, or nothing of that kind to read: 404 ``not_found``."""


class BadRequest(Exception):
    """A request the app can not take: 422, its ``args[0]`` the error word ("tab",
    "query", "cursor", "action")."""


class Unreachable(Exception):
    """The app's source could not be reached (Gmail): 502 ``unreachable``."""


class NotConnected(Exception):
    """The app's source is not connected (Mail with neither Gmail nor the demo
    mailbox): 409 ``not_connected``."""


class Provider(Protocol):
    """What one app offers to read and change its items. `app` is its name, `kind`
    the kind of its items, `tabs` its tabs in order (id: label; the first is where it
    opens), `search` whether it takes the person's search words, `actions` the changes
    by hand it takes, `opens` whether it has an open item."""

    app: str
    kind: str
    tabs: dict[str, str]
    search: bool
    actions: tuple[str, ...]
    opens: bool

    def list(self, tab: str | None, q: str | None, cursor: str | None) -> Listed:
        """One batch of a list; `what` is its label."""
        ...

    def get(self, ids: Sequence[str]) -> dict[str, Item]:
        """The items still there, by id."""
        ...

    def open(self, id: str) -> dict | None:
        """The open item as the page shows it (``{"ref", ...}``), with its text as the
        model reads it under ``"text"``; None for an app with none."""
        ...

    def act(self, id: str, action: str) -> Sequence[Ref]:
        """Do a change by hand; the refs it changed."""
        ...


def plain(text: str) -> str:
    """An item's text or subject as a line code writes quotes it: its double quotes
    removed, its spaces squeezed, cut at `ITEM_CHARS`."""
    return " ".join(text.replace('"', "").split())[:ITEM_CHARS].rstrip()


def gone(name: str) -> str:
    """The refusal of a request whose number named the item called `name` (its text,
    title or subject), which is gone by the request's turn (`GONE`)."""
    return GONE.format(name=plain(name))


@dataclass(frozen=True)
class App:
    """What one app supplies for the model: its words, `title` ("Mail"), `noun` and
    `nouns` ("email", "emails"); `list_tool` makes its list and `open_tool` opens one
    of its items (None: it opens none); `tabs` are its tabs in order (id: label);
    `rows_head` (with ``{count}``) and `rows_tail` are the lines around its rows,
    `open_head` (with ``{n}``) and `open_tail` the lines around its open item's text,
    and `empty` (with ``{what}``) what the model reads for an empty list (None: the
    rows' lines say it). `outside_text`: its rows, and what it opens, are text written
    by others."""

    name: str  # its id, as the page receives it
    title: str
    noun: str
    nouns: str
    list_tool: str
    tabs: dict[str, str]
    tab_arguments: Callable[[str | None], dict]  # shim: removed at the join
    rows_head: str
    rows_tail: str
    window_head: str  # shim: removed at the join
    window_tail: str  # shim: removed at the join
    outside_text: bool
    always_shows: bool  # shim: removed at the join
    row_actions: tuple[str, ...]  # shim: removed at the join
    act: Callable[[str, int], dict | None]  # shim: removed at the join
    event_line: Callable[[dict], str | None]  # shim: removed at the join
    more: Callable[[], bool] | None = None  # shim: removed at the join
    ahead: bool = False  # shim: removed at the join
    empty: str | None = None
    search_arguments: Callable[[str], dict] | None = None  # shim: removed at the join
    searched: str = ""  # shim: removed at the join
    open_tool: str | None = None
    open_head: str = ""
    open_tail: str = ""
    opened: str = ""  # shim: removed at the join

    def count(self, n: int) -> str:
        """`n` rows in words: "1 email", "3 emails"."""
        return f"1 {self.noun}" if n == 1 else f"{n} {self.nouns}"

    def counted(self, shown: int, total: int | None) -> str:
        """The `shown` rows of a list in words, and, when more matched (`total`; None
        when it is not known), how many: "3 reminders", "the first 20 of 34
        reminders"."""
        if total is None or total <= shown:
            return self.count(shown)
        return f"the first {shown} of {self.count(total)}"

    def shown(self, n: int, what: str, total: int | None = None) -> str:
        """What its list tool tells the model after showing `n` rows of the `total`
        that matched (`SHOWN`, `counted`)."""
        return SHOWN.format(title=self.title, count=self.counted(n, total), what=what)

    def on_screen(self, view: "View | None") -> str:  # shim: removed at the join
        """What is on the screen, for a refusal of one of its numbers."""
        if view is None or view.app is not self:
            return f"There is no list of {self.nouns} on the screen."
        return f"The list on the screen has {self.count(len(view.rows))}."


# ---------- shims: removed at the join ----------
#
# The app modules (`mail_view`, `reminders_view`, `calendar_view`, `clock_view`, the
# Gmail shaper, `tools.reminders`, `tools.calendar`) still name a view held while a
# tool runs. The turn engine holds none, so those tools take their paths for a surface
# without a chat; Mail's fetch ahead (`mail_view.fetch_ahead`) holds one of its own.

CEILING = 200  # shim: removed at the join
NOTHING_ON_SCREEN = "Nothing is open on the screen."  # shim: removed at the join


def has_more(loaded: int, total: int) -> bool:  # shim: removed at the join
    return loaded < min(total, CEILING)


@dataclass(frozen=True)
class View:  # shim: removed at the join
    """A list an app module makes while a view is held (`current`)."""

    version: int
    title: str
    what: str
    as_of: str
    rows: tuple[Any, ...]
    total: int | None = None
    request_id: str | None = None
    tab: str | None = None
    search: str | None = None
    fence: list[str] | None = None
    open: dict | None = None
    open_text: str | None = None
    open_fence: list[str] | None = None
    asking: int | None = None
    more: bool = False
    listed: int | None = None
    window: dict | None = None

    app: ClassVar[App]
    row_type: ClassVar[type]

    def row(self, n: int) -> Any | None:
        return next((row for row in self.rows if row.n == n), None)

    def in_window(self) -> tuple[Any, ...]:
        return self.rows


class Screen:  # shim: removed at the join
    """A view held while a tool runs (`held`), as the app modules read it."""

    def __init__(
        self,
        view: View | None,
        request_id: str | None = None,
        version: int = 0,
        lists: frozenset[str] = frozenset(),
        *,
        seen: View | None = None,
        growing: bool = False,
        ahead: bool = False,
        again: bool = False,
    ) -> None:
        self.view = view
        self.seen = seen
        self.request_id = request_id
        self.version = view.version if view is not None else version
        self.app = view.app if view is not None else None
        self.lists = lists
        self.growing = growing
        self.ahead = ahead
        self.again = again
        self.changed = False
        self.refreshed = False

    def show(self, view: View) -> None:
        self.view = view
        self.version = view.version
        self.app = view.app
        self.changed = True

    def refresh(self, view: View) -> None:
        self.show(view)
        self.refreshed = True

    def close(self) -> None:
        self.view = None
        self.changed = True

    def ask(self, n: int | None) -> None:
        if self.view is not None and self.view.asking != n:
            self.show(replace(self.view, asking=n))


current: ContextVar[Screen | None] = ContextVar("app_screen", default=None)  # shim


@contextmanager
def held(screen: Screen) -> Iterator[Screen]:  # shim: removed at the join
    token = current.set(screen)
    try:
        yield screen
    finally:
        current.reset(token)


def shown(app: App) -> View | None:  # shim: removed at the join
    screen = current.get()
    view = screen.view if screen is not None else None
    return view if view is not None and view.app is app else None


def seen(app: App) -> View | None:  # shim: removed at the join
    screen = current.get()
    if screen is None:
        return None
    view = screen.view if screen.request_id is None else screen.seen
    return view if view is not None and view.app is app else None


def move(action: Any = None) -> ToolResult:  # shim: removed at the join
    """The `screen` tool's body while the Gmail shaper still offers it: the page owns
    the screen, so there is nothing to go back from or close."""
    if not isinstance(action, str) or action.strip().lower() not in ("back", "close"):
        raise Failure("action is one of back, close.")
    return ToolResult(NOTHING_ON_SCREEN, failed=True)
