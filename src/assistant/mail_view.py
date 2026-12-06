"""The mail view of one chat: the list of emails on the screen, held by code.

Each chat has at most one: the rows in order (each with its real Gmail thread id, which
never leaves the backend), the tab or the search the list shows, what is open and its
text as the model reads it, which row a waiting question is about (`asking`), and a
version number that changes with every new list. It is kept in the chat's record as a
``mail_view`` note; the latest one is the view, or says that Mail was closed (`closed`,
read back by `kept`): the chat then has no view until a new list is shown. The page
draws it (`View.page`, without the ids and the model's text); the model points into it
by row number.

While a mail tool runs, the turn loop puts the chat's view in `current` (a `Screen`),
so the tool can read it, show a new one or close it. What the model reads of the view
(the rows and the open email's text in place of the result that made the list, a click
as one line in front of the user's next message) is the request builder's
(`context.builder`).

Imports nothing of the package, so the mail tools, the turn loop, the request builder
and the web calls can all use it.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace

NOTE = "mail_view"  # the note that holds the view

# The tabs along the top of the list, in order: each one's id, its label, and the
# `find_emails` arguments that make its list.
TABS = {
    "all": ("All", {}),
    "unread": ("Unread", {"which": "unread"}),
    "starred": ("Starred", {"which": "starred"}),
}


def emails(count: int) -> str:
    return "1 email" if count == 1 else f"{count} emails"


@dataclass(frozen=True)
class Row:
    """One email of the list: its number, its conversation's id (backend only), and
    how it is shown: `when` for the person, `said` (the date) for the model."""

    n: int
    thread_id: str
    sender: str
    subject: str
    when: str
    said: str
    unread: bool
    starred: bool

    def line(self) -> str:
        """The row as the model reads it: `1. Mark Davies | Re: Hike | today 09:27 |
        unread`."""
        parts = [f"{self.n}. {self.sender}", self.subject]
        if self.said:
            parts.append(self.said)
        if self.unread:
            parts.append("unread")
        if self.starred:
            parts.append("starred")
        return " | ".join(parts)

    def page(self) -> dict:
        return {
            "n": self.n,
            "sender": self.sender,
            "subject": self.subject,
            "when": self.when,
            "unread": self.unread,
            "starred": self.starred,
        }


@dataclass(frozen=True)
class View:
    """The chat's mail view. `request_id` is the `find_emails` request that made the
    list: the model's, or the one recorded for a list the user asked for on the screen
    (None only while no request is recorded for it); `tab` is the id of the tab
    (`TABS`) the list is, or None; `search` is the user's own search words, or None;
    `fence` is the opening and closing text of the untrusted-data fence around the
    rows, for the model to read them where no result of `find_emails` holds them.
    `open` is None or ``{"n", "subject", "messages": [{"who", "when", "text"}]}``;
    `open_text` is that email's text as the model reads it (what `read_email` gives),
    and `open_fence` its fence. Each fence is made once, when the view is kept, so
    the request built from it comes out the same each time. `asking` is the row a
    waiting question is about, or None."""

    version: int
    title: str
    what: str  # the search in plain words, for the model: "from Amazon"
    as_of: str
    rows: tuple[Row, ...]
    request_id: str | None = None
    tab: str | None = None
    search: str | None = None
    fence: list[str] | None = None
    open: dict | None = None
    open_text: str | None = None
    open_fence: list[str] | None = None
    asking: int | None = None

    def row(self, n: int) -> Row | None:
        return next((row for row in self.rows if row.n == n), None)

    def numbered(self, thread_id: str) -> int | None:
        """The number of the row showing the conversation `thread_id`, or None."""
        return next((row.n for row in self.rows if row.thread_id == thread_id), None)

    def page(self) -> dict:
        """The view as the page receives it: no ids, no fences, not the model's
        text."""
        return {
            "app": "mail",
            "version": self.version,
            "title": self.title,
            "as_of": self.as_of,
            "filter": {"tab": self.tab, "search": self.search},
            "tabs": [{"id": tab, "label": label} for tab, (label, _) in TABS.items()],
            "rows": [row.page() for row in self.rows],
            "open": self.open,
            "asking": self.asking,
        }

    def data(self) -> dict:
        """The view as its note keeps it."""
        return {
            "version": self.version,
            "title": self.title,
            "what": self.what,
            "as_of": self.as_of,
            "rows": [vars(row) for row in self.rows],
            "request_id": self.request_id,
            "tab": self.tab,
            "search": self.search,
            "fence": self.fence,
            "open": self.open,
            "open_text": self.open_text,
            "open_fence": self.open_fence,
            "asking": self.asking,
        }

    @classmethod
    def of(cls, data: dict) -> "View":
        """The view a note kept (`data`)."""
        return cls(
            version=data["version"],
            title=data["title"],
            what=data["what"],
            as_of=data["as_of"],
            rows=tuple(Row(**row) for row in data["rows"]),
            request_id=data.get("request_id"),
            tab=data.get("tab"),
            search=data.get("search"),
            fence=data.get("fence"),
            open=data.get("open"),
            open_text=data.get("open_text"),
            open_fence=data.get("open_fence"),
            asking=data.get("asking"),
        )


def closed(version: int) -> dict:
    """The data of the ``mail_view`` note that closes Mail: no view, and the version of
    the one closed, so that the next list's version is never one the page has seen."""
    return {"closed": True, "version": version}


def kept(data: dict) -> View | None:
    """The view a ``mail_view`` note keeps (`data`); None for one that closed Mail."""
    return None if data.get("closed") else View.of(data)


def on_screen(view: View | None) -> str:
    """What is on the screen, for a refusal: "The list on the screen has 5 emails." """
    if view is None:
        return "There is no list of emails on the screen."
    return f"The list on the screen has {emails(len(view.rows))}."


class Screen:
    """The chat's view while a mail tool runs: what the tool reads (`view`), and what
    it shows (`show`) or closes (`close`). `request_id` is the request being run (None
    for a click). `version` is the version of the chat's latest view, shown or closed
    (0 before the first): a new list takes the next one."""

    def __init__(
        self, view: View | None, request_id: str | None = None, version: int = 0
    ) -> None:
        self.view = view
        self.request_id = request_id
        self.version = view.version if view is not None else version
        self.changed = False

    def show(self, view: View) -> None:
        self.view = view
        self.version = view.version
        self.changed = True

    def close(self) -> None:
        """Close Mail: the chat has no view from now on (`closed`)."""
        self.view = None
        self.changed = True

    def ask(self, n: int | None) -> None:
        """Mark the row a question is about (None: no question waits)."""
        if self.view is not None and self.view.asking != n:
            self.show(replace(self.view, asking=n))


current: ContextVar[Screen | None] = ContextVar("mail_screen", default=None)


@contextmanager
def held(screen: Screen) -> Iterator[Screen]:
    """`screen` is the chat's view for the tool calls inside the block."""
    token = current.set(screen)
    try:
        yield screen
    finally:
        current.reset(token)
