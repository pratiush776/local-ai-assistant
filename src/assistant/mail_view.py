"""Mail as an app on the chat's screen (`assistant.app_view`): the list of emails, held
by code.

Its view's rows are emails, each with its real Gmail thread id (which never leaves the
backend); one email can be open, with its text as the model reads it (what `read_email`
gives). Its tabs show the newest, the unread and the starred emails; the user can also
search it. Its rows and the open email are text written by others: fenced for the
model, and read by every turn of the chat. The user's click on a row opens that email,
through `read_email` (`APP.act`). Its tools are Gmail's (`mcp.shapers.gmail`).
"""

import logging
from dataclasses import dataclass

from assistant import app_view
from assistant.context import builder

log = logging.getLogger(__name__)

LIST_TOOL = "find_emails"
OPEN_TOOL = "read_email"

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
    outside_text=True,
    always_shows=True,  # an empty list is shown too
    row_actions=("open",),
    act=_act,
    event_line=_event_line,
    search_arguments=lambda words: {"words": words},
    searched="mail",
    open_tool=OPEN_TOOL,
    open_head=OPEN_EMAIL_HEAD,
    open_tail=OPEN_EMAIL_TAIL,
    opened=OPENED_EMAIL,
)


class View(app_view.View):
    """The chat's view while it is Mail's. `open` is None or ``{"n", "subject",
    "messages": [{"who", "when", "text"}]}``; `open_text` is that email's text as
    `read_email` gave it."""

    app = APP
    row_type = Row

    def numbered(self, thread_id: str) -> int | None:
        """The number of the row showing the conversation `thread_id`, or None."""
        return next((row.n for row in self.rows if row.thread_id == thread_id), None)


# The framework's, under the names the Mail tests (tests/test_mail_view.py) read.
Screen = app_view.Screen
held = app_view.held
