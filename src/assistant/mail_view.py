"""Mail as an app on the chat's screen (`assistant.app_view`): the list of emails, held
by code.

Its view's rows are emails, each with its real Gmail thread id (which never leaves the
backend); one email can be open, with its text as the model reads it (what `read_email`
gives). Its tabs show the newest, the unread and the starred emails; the user can also
search it. Its rows and the open email are text written by others: fenced for the
model, and read by every turn of the chat. The user's click on a row opens that email,
through `read_email` (`APP.act`). A list shows `BATCH` emails, and `BATCH` more each
time the user asks for more (`APP.more`, through `find_emails`, which goes on from
Gmail's own page token, kept in the view). Gmail answers in about 750 ms, so its
pages are fetched ahead and kept in memory (`APP.ahead`, `fetch_ahead`): the newest
emails, and the next page of a list shown. Its tools are Gmail's
(`mcp.shapers.gmail`, which keeps the pages).
"""

import logging
from dataclasses import dataclass

from assistant import app_view
from assistant.context import builder
from assistant.tools.tool import ToolResult

log = logging.getLogger(__name__)

LIST_TOOL = "find_emails"
OPEN_TOOL = "read_email"
BATCH = 25  # emails a list shows first, and adds each time the user asks for more

# The tabs along the top of the list, in order: each one's id, its label, and the
# `find_emails` arguments that make its list.
TABS = {
    "all": ("All", {}),
    "unread": ("Unread", {"which": "unread"}),
    "starred": ("Starred", {"which": "starred"}),
}

# The view as the model reads it: the lines around the rows, the lines around the open
# email's text, and the sentence after `read_email`'s result. Sampled wording, kept in
# the request builder where it has always been (`context.builder`).
ROWS_HEAD = builder.ROWS_HEAD
ROWS_TAIL = builder.ROWS_TAIL
OPEN_EMAIL_HEAD = builder.OPEN_EMAIL_HEAD
OPEN_EMAIL_TAIL = builder.OPEN_EMAIL_TAIL
OPENED_EMAIL = builder.OPENED_EMAIL
# The lines around the rows on the person's screen when the list holds more
# (`app_view.App.window_head`, `window_tail`). Provisional: to be sampled.
WINDOW_HEAD = (
    "Mail is open on the screen. The user is looking at a list of {loaded} emails. "
    "Rows {first} to {last} are on their screen now:"
)
WINDOW_TAIL = (
    "The other rows are a scroll away: the user may name any of the {loaded} by its "
    "number."
)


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


def _act(action: str, n: int) -> dict | None:
    """The user's click on row `n` of the list held (`app_view.current`): "open"
    opens that email through the same door as `read_email`. The screen event's data,
    or None when it could not be opened (the tool's sentence is logged)."""
    from assistant.tools import registry  # the menu holds every tool: not at import

    opened = registry.run(OPEN_TOOL, {"number": n})
    if opened.failed:
        log.warning("email %s of a mail view could not be opened: %s", n, opened)
        return None
    return {"event": "opened", "n": n}


def _more() -> bool:
    """The next emails of the list held added to it (`app_view.App.more`), through
    the same door as the search that made it: `find_emails`, run while the screen asks
    for more (`app_view.Screen.growing`). Whether they were (the tool's sentence is
    logged when not)."""
    from assistant.tools import registry  # the menu holds every tool: not at import

    found = registry.run(LIST_TOOL, {})
    if found.failed:
        log.warning("more emails of a mail view could not be listed: %s", found)
    return not found.failed


def fetch_ahead() -> ToolResult:
    """The newest emails (the list Mail opens on) fetched ahead into the kept pages,
    with no chat's view held (`app_view.Screen.ahead`), through the same door as the
    list itself: `find_emails`. Its result: failed when Gmail could not be asked."""
    from assistant.tools import registry  # the menu holds every tool: not at import

    with app_view.held(app_view.Screen(None, ahead=True)):
        return registry.run(LIST_TOOL, {})


def _event_line(event: dict) -> str | None:
    if event.get("event") == "opened":
        return f"[On the screen: the user opened email {event['n']}.]"
    return None


APP = app_view.App(
    name="mail",
    title="Mail",
    noun="email",
    nouns="emails",
    list_tool=LIST_TOOL,
    tabs={tab: label for tab, (label, _) in TABS.items()},
    tab_arguments=lambda tab: TABS[tab][1],
    rows_head=ROWS_HEAD,
    rows_tail=ROWS_TAIL,
    window_head=WINDOW_HEAD,
    window_tail=WINDOW_TAIL,
    outside_text=True,
    always_shows=True,  # an empty list is shown too
    row_actions=("open",),
    act=_act,
    event_line=_event_line,
    more=_more,
    ahead=True,
    search_arguments=lambda words: {"words": words},
    searched="mail",
    open_tool=OPEN_TOOL,
    open_head=OPEN_EMAIL_HEAD,
    open_tail=OPEN_EMAIL_TAIL,
    opened=OPENED_EMAIL,
)


@dataclass(frozen=True)
class View(app_view.View):
    """The chat's view while it is Mail's. `open` is None or ``{"n", "subject",
    "messages": [{"who", "when", "text"}]}``; `open_text` is that email's text as
    `read_email` gave it. `query` is Gmail's search words that made the list, and
    `page_token` Gmail's token for its next page (None: there is none); both stay in
    the backend. `fetched_at` is when Gmail gave the list's first page: earlier than
    `as_of` for a list shown from the kept pages, which the page receives too."""

    query: str | None = None
    page_token: str | None = None
    fetched_at: str | None = None

    app = APP
    row_type = Row

    def page(self) -> dict:
        return {**super().page(), "fetched_at": self.fetched_at}

    def numbered(self, thread_id: str) -> int | None:
        """The number of the row showing the conversation `thread_id`, or None."""
        return next((row.n for row in self.rows if row.thread_id == thread_id), None)


# The framework's, under the names the Mail tests (tests/test_mail_view.py) read.
Screen = app_view.Screen
held = app_view.held
