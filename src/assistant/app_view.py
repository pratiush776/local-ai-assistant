"""The app open on the screen of one chat, held by code: the framework every app (Mail,
Reminders, Calendar, Clock) is built on.

Each chat has at most one view, of one app: the rows of its list in order (each with
the real id of what it shows, which never leaves the backend), the tab or the search
the list shows, what is open and its text as the model reads it, which row a waiting
question is about (`asking`), and a version number that changes with every new list
and keeps counting across apps and closes. It is kept in the chat's record as an
``app_view`` note; the latest one is the view, or says that its app was closed
(`closed`): the chat then has no view until a new list is shown. A list one app shows
replaces the view of another. The page draws the view (`View.page`, without the ids
and the model's text); the model points into it by row number.

What an app supplies is its `App` (its words, its tabs, its tools, whether its rows are
text written by others, what the user's click on a row does) and, in its own module
(`assistant.mail_view`, `assistant.reminders_view`, `assistant.calendar_view`,
`assistant.clock_view`), its `Row` and its `View`;
`assistant.apps` names every app. While a tool runs, the turn loop puts the chat's view
in `current` (a `Screen`), so the tool can read it, show a new one or close it (the
`screen` tool's body is `move`). A number the model gives names a row of the view its
reply was written from (`Screen.seen`, kept in a `SEEN` note when the reply comes in),
whatever the view became since: while the reply's other requests ran, or while one of
them waited for the user. A list cut at its app's most rows says how many matched
(`View.total`, `App.counted`).

A list grows at its end while it is the same list (`App.more`, the user's "more"):
its rows keep their numbers, the next batch is numbered on from the last, and a list
holds `CEILING` rows at most (`View.more`: there is more to load). The page reports
which rows are on the person's screen (the window: `WINDOW` notes, kept apart from the
view and laid over it when it is read, `windowed`); the model is shown those rows
(`View.visible`). An app whose list is slow to fetch (Mail's) fetches ahead what the
person's next action would ask for, into a cache of its own, and lists a list shown
from that cache again (`App.ahead`). What the model reads of the view (the rows in
place of the result that made the list, a click as one line in front of the user's
next message, an older list retired) is the request builder's (`context.builder`),
which is handed the apps (`assistant.apps` fills its `APPS`).

Imports nothing of the package but `tools.tool` and the request builder (which imports
nothing), so every app, the tools, the turn loop and the web calls can all use it.
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, fields, replace
from typing import Any, ClassVar

from assistant.context import builder
from assistant.tools.tool import Failure, ToolResult

NOTE = builder.APP_VIEW  # the note that holds the view
# The note that keeps, for the requests of one model reply, the view that reply was
# written from (its rows: the items their numbers name), without its open item's text;
# none is kept for a reply written while the chat had no view.
SEEN = "app_view_seen"
# The note that keeps the rows of a list on the person's screen as the page last
# reported them (``{"listed", "first", "last"}``: the list's `View.listed`, its first
# and last visible row). It is small and apart from the view, so a report never
# rewrites the view a turn may be changing at the same moment (`windowed`).
WINDOW = "app_window"

CEILING = 200  # rows a list holds at most, however far the person scrolls
# The window before the page has reported one (a list just made): rows 1 to this, a
# guess of what fits on a screen.
WINDOW_GUESS = 8
WINDOW_MOST = 20  # rows a window holds at most (a very tall screen), from its first

# What a list tool tells the model when it showed a list: how many rows, never the rows.
SHOWN = (
    "{title} is now open on the screen, showing {count} ({what}). The user can see "
    "them. Say one short line."
)
# The line above the list with details the model reads when the person asked something
# about the list shown (the result's ``details``; `context.builder.LIST_QUESTION`). Not
# sampled.
DETAILS_HEAD = "{title} is now open on the screen, showing {count} ({what}):"
# What `screen` tells the model, and the turn's answer code writes after it (the
# result's ``answer``), by action.
MOVED = {
    "back": ("The list is showing again.", "Back to the list."),
    "close": ("{title} is closed.", "Closed {title}."),
}
NOTHING_OPEN = "No {noun} is open. The list is already showing."
NOTHING_ON_SCREEN = "Nothing is open on the screen."
# The refusal of a request whose number named an item that is gone by its turn. Not
# sampled.
GONE = '"{name}" is no longer on the list.'
ITEM_CHARS = 80  # an item's text or subject, at most, in a line code writes about it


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
    """What one app supplies to the framework. Its words: `title` ("Mail"), `noun`
    and `nouns` ("email", "emails"). Its list: `list_tool` makes it, `tabs` are the
    tabs along its top in order (id: label; the first is where it opens), and
    `tab_arguments` gives the list tool's arguments that make a tab's list (None: the
    list of an app with no tabs).
    `rows_head` (with ``{count}``) and `rows_tail` are the lines around its rows for
    the model, and `empty` (with ``{what}``) what the model reads for an empty list on
    the screen (None: the list tool's own result says it). While the list holds more
    rows than are on the person's screen, the model reads only those (`View.visible`),
    under `window_head` (with ``{loaded}``, ``{first}``, ``{last}``) and with
    `window_tail` (with ``{loaded}``) after `rows_tail`. `more` adds its next batch to
    the list held (`current`) and says whether it did; None: its list never grows.
    `ahead`: its list tool fetches ahead into a cache of its own (`Screen.ahead`) and
    lists the list held again from its source (`Screen.again`): an app whose list is
    slow to fetch (Mail's comes over the network). `outside_text`: its rows, and what it
    opens, are text written by others: fenced,
    and read by every turn of the chat. `always_shows`: every result of its list tool
    is a list on the screen, an empty one too; else only a result that made a view is
    one.

    The user's clicks on a row are `row_actions`; `act` does one on the view held
    (`current`, its row's number given) and gives the screen event's data, or None when
    it could not be done; `event_line` writes the model's line for such an event (None
    for an event it does not know). `search_arguments` gives the list tool's arguments
    for the user's search words (None: no search), and `searched` names what is
    searched in the model's line about it. An app that opens a row has `open_tool`,
    and the lines around the open item's text (`open_head`, with ``{n}``, and
    `open_tail`) and after its result in full (`opened`)."""

    name: str  # its id, as the page receives it
    title: str
    noun: str
    nouns: str
    list_tool: str
    tabs: dict[str, str]
    tab_arguments: Callable[[str | None], dict]
    rows_head: str
    rows_tail: str
    window_head: str
    window_tail: str
    outside_text: bool
    always_shows: bool
    row_actions: tuple[str, ...]
    act: Callable[[str, int], dict | None]
    event_line: Callable[[dict], str | None]
    more: Callable[[], bool] | None = None
    ahead: bool = False
    empty: str | None = None
    search_arguments: Callable[[str], dict] | None = None
    searched: str = ""
    open_tool: str | None = None
    open_head: str = ""
    open_tail: str = ""
    opened: str = ""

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

    def on_screen(self, view: "View | None") -> str:
        """What is on the screen, for a refusal of one of its numbers: "The list on
        the screen has 5 emails." The view of another app holds none of its rows."""
        if view is None or view.app is not self:
            return f"There is no list of {self.nouns} on the screen."
        return f"The list on the screen has {self.count(len(view.rows))}."


@dataclass(frozen=True)
class View:
    """The chat's view, of the app its class names (`app`, with its `row_type`; each
    app's module has its own). `what` is the list in plain words for the model ("from
    Amazon"); `total` is how many items matched, more than the rows when the list was
    cut at its app's most rows (None when it is not known: Mail's search gives only an
    estimate); `request_id` is the list tool's request that made the list: the
    model's, or the one recorded for a list the user asked for on the screen (None
    only while no request is recorded for it); `tab` is the id of the tab the list is,
    or None; `search` is the user's own search words, or None; `fence` is the opening
    and closing text of the untrusted-data fence around the rows of an app whose rows
    are outside text, for the model to read them where no result holds them. `open` is
    None or the open item as the page shows it (``{"n", ...}``); `open_text` is its
    text as the model reads it, and `open_fence` its fence. Each fence is made once,
    when the view is kept, so the request built from it comes out the same each time.
    `asking` is the row a waiting question is about, or None. `more`: the list can
    load more rows (`App.more`). `listed` is the version of the view that first showed
    this list (its own, for a new list): a list grown, listed again after a change, or
    with an item opened is the same list. `window` is the rows on the person's screen
    as the page reported them (``{"first", "last"}``), laid over the view when it is
    read (`windowed`) and never kept in its note; None before any report."""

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

    def __post_init__(self) -> None:
        if self.listed is None:  # a new list
            object.__setattr__(self, "listed", self.version)

    def row(self, n: int) -> Any | None:
        return next((row for row in self.rows if row.n == n), None)

    def visible(self) -> tuple[int, int] | None:
        """The numbers of the first and last rows on the person's screen: the window
        the page reported, its first kept, cut to the rows the list holds and to
        `WINDOW_MOST` rows; before any report, rows 1 to `WINDOW_GUESS`. None for an
        empty list."""
        held = len(self.rows)
        if not held:
            return None
        if self.window is None:
            return 1, min(held, WINDOW_GUESS)
        first = min(self.window["first"], held)
        last = min(self.window["last"], held, first + WINDOW_MOST - 1)
        return first, max(first, last)

    def in_window(self) -> tuple[Any, ...]:
        """The rows on the person's screen (`visible`): what the model is shown."""
        window = self.visible()
        if window is None:
            return ()
        first, last = window
        return tuple(row for row in self.rows if first <= row.n <= last)

    def page(self) -> dict:
        """The view as the page receives it: no ids, no fences, not the model's
        text; `total` only when it is known; `window` the rows on the screen
        (`visible`), None for an empty list."""
        page = {
            "app": self.app.name,
            "version": self.version,
            "title": self.title,
            "as_of": self.as_of,
            "filter": {"tab": self.tab, "search": self.search},
            "tabs": [
                {"id": tab, "label": label} for tab, label in self.app.tabs.items()
            ],
            "rows": [row.page() for row in self.rows],
        }
        if self.total is not None:
            page["total"] = self.total
        window = self.visible()
        return {
            **page,
            "more": self.more,
            "window": None
            if window is None
            else {"first": window[0], "last": window[1]},
            "open": self.open,
            "asking": self.asking,
        }

    def data(self) -> dict:
        """The view as its note keeps it, its app named; the window is kept apart
        (`WINDOW`)."""
        kept = {
            field.name: getattr(self, field.name)
            for field in fields(self)
            if field.name != "window"
        }
        kept["rows"] = [vars(row) for row in self.rows]
        return {"app": self.app.name, **kept}

    @classmethod
    def of(cls, data: dict) -> "View":
        """The view a note kept (`data`)."""
        given = {
            field.name: data.get(field.name, field.default) for field in fields(cls)
        }
        given["rows"] = tuple(cls.row_type(**row) for row in data["rows"])
        return cls(**given)


def has_more(loaded: int, total: int) -> bool:
    """Whether a list of `total` items that holds `loaded` rows can load more: fewer
    than all, and fewer than `CEILING`."""
    return loaded < min(total, CEILING)


def windowed(view: View | None, window: dict | None) -> View | None:
    """`view` with the rows on the person's screen as the page last reported them
    (`window`: the latest `WINDOW` note's data), when that report is about its list
    (`View.listed`); else as it is."""
    if view is None or window is None or window.get("listed") != view.listed:
        return view
    return replace(view, window={"first": window["first"], "last": window["last"]})


def reported(view: View, first: int, last: int) -> dict | None:
    """The data of the `WINDOW` note for the page's report that rows `first` to
    `last` of `view` are on the person's screen, cut to `WINDOW_MOST` rows from
    `first`. None when they are not rows of the list, or `first` comes after
    `last`."""
    if not 1 <= first <= last <= len(view.rows):
        return None
    last = min(last, first + WINDOW_MOST - 1)
    return {"listed": view.listed, "first": first, "last": last}


def closed(version: int, app: App) -> dict:
    """The data of the ``app_view`` note that closes `app`: no view, and the version of
    the one closed, so that the next list's version is never one the page has seen."""
    return {"closed": True, "version": version, "app": app.name}


class Screen:
    """The chat's view while a tool runs: what the tool reads (`view`), and what it
    shows (`show`) or closes (`close`). `request_id` is the request being run (None for
    a click). `seen` is the view whose rows the request's numbers name: the view its
    reply was written from, as the turn loop keeps it (`SEEN`), or None when the chat
    had none (a click's numbers name the rows of the view held: `seen`). `version` is
    the version of the chat's latest view, shown or closed (0 before the first): a new
    list takes the next one. `app` is the app of the view held, kept once it is closed.
    `lists` are the tools of the turn's requests that make a list (`apps.LISTS`), this
    request's included (none for a click). `growing`: the user asked for more of the
    list held (`App.more`), so its list tool adds the next batch to it in place of
    making a new list. `ahead`: code fetches ahead (`App.ahead`) what the person's
    next action would ask for (the next batch of the list held, or, with no view held,
    the app's first list) into the app's cache, and shows nothing. `again`: the list
    held is listed again from its source, and shown as a new list only when its rows
    are not the ones held (`App.ahead`). `refreshed`: the list held was listed again
    after a change (`refresh`)."""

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
        """Show `view`, the list held as it is after a change to its items. The turn
        loop records it as a new list at the newest point of the conversation, so the
        model reads the rows as they are now after the change, not where the list was
        first made."""
        self.show(view)
        self.refreshed = True

    def close(self) -> None:
        """Close the app: the chat has no view from now on (`closed`)."""
        self.view = None
        self.changed = True

    def ask(self, n: int | None) -> None:
        """Mark the row a question is about (None: no question waits)."""
        if self.view is not None and self.view.asking != n:
            self.show(replace(self.view, asking=n))


current: ContextVar[Screen | None] = ContextVar("app_screen", default=None)


@contextmanager
def held(screen: Screen) -> Iterator[Screen]:
    """`screen` is the chat's view for the tool calls inside the block."""
    token = current.set(screen)
    try:
        yield screen
    finally:
        current.reset(token)


def shown(app: App) -> View | None:
    """The view held while a tool runs (`current`) when it is `app`'s, else None."""
    screen = current.get()
    view = screen.view if screen is not None else None
    return view if view is not None and view.app is app else None


def seen(app: App) -> View | None:
    """The view whose rows the numbers of what runs name, when it is `app`'s, else
    None: for a request, the view its reply was written from (`Screen.seen`), however
    the view held changed since; for a click, the view held."""
    screen = current.get()
    if screen is None:
        return None
    view = screen.view if screen.request_id is None else screen.seen
    return view if view is not None and view.app is app else None


def move(action: Any = None) -> ToolResult:
    """`screen`: go back from the open item to its list, as the user's back does, or
    close the app, on the chat's view (`current`), whichever app it is. Nothing is
    fetched and nothing changes but what is shown. Done, the result carries the turn's
    one-line answer (``data["answer"]``, `MOVED`, naming the app) for the engine."""
    chosen = action.strip().lower() if isinstance(action, str) else None
    if chosen not in MOVED:
        raise Failure(f"action is one of {', '.join(MOVED)}.")
    screen = current.get()
    view = screen.view if screen is not None else None
    if screen is None or view is None:
        return ToolResult(NOTHING_ON_SCREEN, failed=True)
    if chosen == "back":
        if view.open is None:
            return ToolResult(NOTHING_OPEN.format(noun=view.app.noun), failed=True)
        screen.show(replace(view, open=None, open_text=None, open_fence=None))
    else:
        screen.close()
    said, answer = MOVED[chosen]
    title = view.app.title
    return ToolResult(
        said.format(title=title), data={"answer": answer.format(title=title)}
    )
