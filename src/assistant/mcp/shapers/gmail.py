"""Gmail's tools for the model, made here in the door from Google's own results:
`find_emails` (a search, newest first, shown to the user as the chat's mail view),
`read_email` (one email of that list opened on the screen, and its text for the model)
and `mark_emails` (read or unread, starred or not, archived or back in the inbox, or one
of the user's labels added or removed, on whole conversations). With them, `screen`
does on the chat's view, whichever app it is, what the user's own clicks do (back to
the list, close the app: `app_view.move`), calling Google for nothing.

The list is held by code (`assistant.mail_view`): each row keeps its conversation's id,
and the model points at a row by its number, never by an id. `find_emails` tells the
model only how many emails are on the screen; the request builder shows it the rows
from the next turn on, and, while an email is open, that email's text, which the view
keeps as `read_email` gave it. The list's tab (`mail_view.TABS`) is read from what was
searched. A list holds the first `mail_view.BATCH` emails the search finds (however
many the model's `count` asks for) and as many more each time the user asks for more
(`_Gmail._grow`), from Google's page token kept in the view.

Google answers a search in about 750 ms, so its pages are kept in this process's
memory (`PAGES`) and fetched ahead (`_Gmail._ahead`): the newest emails, the list Mail
opens on, and the next page of a list shown. The person's own clicks (opening Mail,
its All tab, more) are shown from a kept page however old it is, and a first page kept
longer than `FRESH_SECONDS` is listed again behind it (`app_view.Screen.again`); the
model's searches use a kept page only when it is younger than that. A change to the
emails empties the kept pages. A conversation reaches
the model as plain lines, never Google's JSON, cleaned of what the model can not use
(long link addresses, image markers, quoted earlier messages, invisible characters),
the whole within `RESULT_CHARS`. Google's search words are written here from the
arguments, so the model never writes them.

`mark_emails` takes the numbers of rows on the screen, or finds the emails itself from a
description (sender, words, unread or not), as `find_emails` does. It asks the user
first for every action (the yes changes the emails the question named, and the rows on
the screen follow). Its result names each email it changed; while the list is on the
screen it also carries the line code ends the turn with (`_answer`). The only Gmail
labels it ever sends are its own (`UNREAD`, `STARRED`, `INBOX`) and the user's own
labels, found by name; and it sends no change the kept sign-in does not permit.
"""

import html
import json
import logging
import re
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, Any
from urllib.parse import urlparse

from assistant import app_view, clock, mail_view
from assistant.knowledge import rag
from assistant.knowledge.evidence import Evidence
from assistant.mcp.keychain import KeychainProblem
from assistant.tools.tool import Card, Failure, Row, Tool, ToolResult
from assistant.tools.when import clock_time

if TYPE_CHECKING:
    from assistant.mcp.hub import Hub
    from assistant.mcp.settings import Entry, Server

log = logging.getLogger(__name__)

NAMES = ("find_emails", "read_email", "screen", "mark_emails")  # the tools made
# the entries called, never on the menu
CALLS = (
    "search_threads",
    "get_thread",
    "list_labels",
    "label_thread",
    "unlabel_thread",
    "create_label",
)

# One result as a whole, in characters: it fits the share of the model's context a
# tool result is given (`Settings.result_cap`, 1,500 tokens, in `context/builder.py`).
RESULT_CHARS = 5000
COUNT_DEFAULT = 5
COUNT_MOST = 10
PAGES_MOST = 6  # pages of Mail searches kept in memory at most (`PAGES`)
# A kept page younger than this is as good as asking Google again: the model's
# searches use it, and a list the person was shown from an older one is listed again.
FRESH_SECONDS = 60.0
ADVERTS_MOST = 50  # adverts counted at most; a full page is said as "50 or more"
LINK_MOST = 80  # a longer link address is shown as its host
OLDER_MESSAGE_CHARS = 300  # what an older message keeps when a conversation is too long
SUMMARY = "THREAD_VIEW_SUMMARY"  # each conversation with its newest message
IDS_ONLY = "THREAD_VIEW_IDS_ONLY"  # each conversation's id alone
PLAIN_TEXT = "PLAIN_TEXT"
NOT_FOUND = "Requested entity was not found."  # Google's answer for an unknown id
UNTIL_ALLOWED = "DATA_PROTECTION_POLICY"  # held back until the user allows it
LEFT_OUT = (
    "[Part of this email is not shown. Call read_email with its number and "
    '"find": what you are looking for.]'
)
# The turn's answer when a list was shown (the result's ``answer``): code writes this
# one line and ends the turn, since the model has no rows to go on in that turn.
LISTED_LATEST = "Here are your {count} latest emails."
LISTED_LATEST_ONE = "Here is your latest email."
LISTED = "{count} {what} are on the screen."
LISTED_ONE = "1 email {what} is on the screen."

FIND_DESCRIPTION = (
    "Find or list the user's emails, newest first: the newest ones, the unread ones, "
    "emails from a person or a company, emails about a topic, emails with one of the "
    "user's labels or starred, or what someone wrote to the user (\"what did Mark say "
    'about..."). Codes, receipts, bookings and confirmations arrive by email: look for '
    "them here. With nothing filled in it gives the newest emails, read and unread. "
    "Fill in only what the user asked for. It shows the emails to the user on the "
    "screen as a numbered list, and gives you each email's number, sender, subject and "
    "date. Adverts are left out unless include_promotions is true."
)
FIND_PARAMETERS = {
    "type": "object",
    "properties": {
        "words": {
            "type": "string",
            "description": "One or two distinctive words the email must contain (a "
            "topic, a product, a word in the text). Leave out when the user named no "
            "topic.",
        },
        "sender": {
            "type": "string",
            "description": 'Who sent it: a person\'s name, a company ("my bank" = '
            "bank) or an email address.",
        },
        "newer_than_days": {
            "type": "integer",
            "description": "Only emails from the last N days. Fill it in whenever the "
            "user gives a time: this week = 7, the last 3 days = 3, this month = 30.",
        },
        "which": {
            "type": "string",
            "enum": ["all", "unread", "read", "starred"],
            "description": "all = read and unread together (the default); unread = "
            "only the unread ones; read = only the ones already read; starred = only "
            "the starred ones.",
        },
        "has_attachment": {
            "type": "boolean",
            "description": "true for emails with an attachment only.",
        },
        "label": {
            "type": "string",
            "description": 'One of the user\'s own labels (such as "Taxes"), or '
            '"starred": only the emails that have it, from all mail, not only the '
            "inbox.",
        },
        "count": {
            "type": "integer",
            "description": "How many emails to return (default 5, most 10).",
        },
        "include_promotions": {
            "type": "boolean",
            "description": "true to include adverts and promotions.",
        },
    },
}
READ_DESCRIPTION = (
    "Open one email on the screen and read its full text. Give the email's number "
    "from the list on the screen."
)
READ_PARAMETERS = {
    "type": "object",
    "properties": {
        "number": {
            "type": "integer",
            "description": "The email's number in the list on the screen: the number "
            "at the start of its line.",
        },
        "find": {
            "type": "string",
            "description": "What the user wants from it (a code, a date, a link): used "
            "to pick the right part of a long email.",
        },
    },
    "required": ["number"],
}
SCREEN_DESCRIPTION = (
    "Move around the app that is open on the screen, when the user asks: back = leave "
    "the open item and go back to its list; close = close the app. It only changes "
    "what is shown. To show emails use find_emails; to open one use read_email."
)
SCREEN_PARAMETERS = {
    "type": "object",
    "properties": {
        "action": {
            "type": "string",
            "enum": ["back", "close"],
            "description": "back = from the open item to the list; close = close the "
            "app.",
        },
    },
    "required": ["action"],
}
MARK_DESCRIPTION = (
    "Change emails in Gmail: mark them read or unread, star or unstar them, archive "
    "them (out of the inbox, kept in All Mail), move them back to the inbox, or add or "
    "remove one of the user's labels. Say which emails: for emails in the list on the "
    "screen, give their numbers; otherwise describe them the way the user did (who "
    "sent them, words they contain, unread or not) and it finds them itself, newest "
    "first. Acts on the whole conversation and says which emails it changed."
)
MARK_PARAMETERS = {
    "type": "object",
    "properties": {
        "sender": {
            "type": "string",
            "description": "Who sent the emails: a person's name, a company or an "
            "address.",
        },
        "words": {
            "type": "string",
            "description": "One or two distinctive words the emails contain (a topic, "
            "a product, a word of the subject).",
        },
        "which": {
            "type": "string",
            "enum": ["all", "unread", "read", "starred"],
            "description": "all (the default), unread, read or starred emails only.",
        },
        "newer_than_days": {
            "type": "integer",
            "description": "Only emails from the last N days.",
        },
        "count": {
            "type": "integer",
            "description": "How many of the matching emails, newest first: 1 for "
            '"the email" (the default), 2 for "the two", 10 for "all of them".',
        },
        "numbers": {
            "type": "array",
            "items": {"type": "integer"},
            "description": "The numbers of emails in the list on the screen (the "
            "number at the start of each line).",
        },
        "action": {
            "type": "string",
            "enum": [
                "read",
                "unread",
                "star",
                "unstar",
                "archive",
                "inbox",
                "label",
                "unlabel",
            ],
            "description": "What to do: read, unread, star, unstar, archive, inbox "
            "(back to the inbox), label (add the label) or unlabel (remove it).",
        },
        "label": {
            "type": "string",
            "description": "The name of the user's label, for label and unlabel.",
        },
    },
    "required": ["action"],
}

# ---------- marking: the constants ----------

MINIMAL = "MINIMAL"  # a conversation's sender, subject and labels, without the text
NUMBERS_MOST = 10
OPENED_SECONDS = 120.0  # how long an email opened for a question is kept
# How long the emails a question was asked about are kept for the yes (a description
# is found again then, and must find the same emails).
ASKED_SECONDS = 3600.0
LABEL_NOT_FOUND = "labelId not found"  # Google's answer for an unknown label id
USER = "USER"  # the `labelType` of a label the user made
_AUTH = "https://www.googleapis.com/auth/"
# The scopes Google accepts for a change to a conversation's labels, and for making a
# label (its tool pages, read 2026-12-04).
CHANGE_SCOPES = frozenset(
    {
        "https://mail.google.com/",
        f"{_AUTH}gmail.modify",
        f"{_AUTH}gmail.messages",
        f"{_AUTH}gmail.messages.modify",
    }
)
CREATE_SCOPES = frozenset(
    {
        "https://mail.google.com/",
        f"{_AUTH}gmail.modify",
        f"{_AUTH}gmail.labels",
        f"{_AUTH}gmail.labels.create",
    }
)
# Gmail's own label names, written without case, spaces or underscores, and with any
# `category` start: never a label of the user's. A request with one of these is
# refused, so "label it Trash" can not become a delete.
RESERVED = frozenset(
    {
        "inbox",
        "spam",
        "trash",
        "sent",
        "draft",
        "drafts",
        "starred",
        "unread",
        "important",
        "chat",
        "chats",
        "allmail",
        "scheduled",
        "snoozed",
        "primary",
        "social",
        "promotions",
        "updates",
        "forums",
    }
)
# The action to use in place of adding (or removing) one of Gmail's own labels.
INSTEAD = {
    ("label", "inbox"): "inbox",
    ("unlabel", "inbox"): "archive",
    ("label", "starred"): "star",
    ("unlabel", "starred"): "unstar",
    ("label", "unread"): "unread",
    ("unlabel", "unread"): "read",
}


@dataclass(frozen=True)
class _Action:
    """One action of `mark_emails`. Every one asks the user first."""

    call: str  # "add" (label_thread) or "remove" (unlabel_thread)
    label: str | None  # the Gmail label it sends; None: the user's label named
    done: str  # how the result says it, before the emails
    # How the fact line code writes for the model after the user's yes says it, while
    # the list is on the screen (`_answer`); `{label}`: the label's name.
    answer: str


ACTIONS = {
    "read": _Action("remove", "UNREAD", "Marked read", "Marked as read"),
    "unread": _Action("add", "UNREAD", "Marked unread", "Marked as unread"),
    "star": _Action("add", "STARRED", "Starred", "Starred"),
    "unstar": _Action("remove", "STARRED", "Unstarred", "Unstarred"),
    "archive": _Action("remove", "INBOX", "Archived", "Archived"),
    "inbox": _Action(
        "add", "INBOX", "Moved back to the inbox", "Moved back to the inbox"
    ),
    "label": _Action("add", None, "Labelled", "Labelled {label}"),
    "unlabel": _Action(
        "remove", None, "Removed the label", "Removed the label {label}"
    ),
}
# How a yes changes a row on the screen: (its field, its value after).
ROW_CHANGES = {
    "read": ("unread", False),
    "unread": ("unread", True),
    "star": ("starred", True),
    "unstar": ("starred", False),
}
# The question for each action whose card is plain: its title (`{emails}`: "this email"
# or "2 emails"), its button, and what the card says after the yes, the no, a failure.
PLAIN_CARDS = {
    "read": ("Mark {emails} read?", "Mark read", "Marked read", "Left unread"),
    "unread": ("Mark {emails} unread?", "Mark unread", "Marked unread", "Left read"),
    "star": ("Star {emails}?", "Star", "Starred", "Not starred"),
    "unstar": ("Remove the star from {emails}?", "Unstar", "Unstarred", "Star kept"),
    "inbox": (
        "Move {emails} back to the inbox?",
        "Move to inbox",
        "Moved to the inbox",
        "Not moved",
    ),
}


def tools(server: "Server", hub: "Hub") -> tuple[Tool, ...]:
    """`find_emails`, `read_email` and `mark_emails` over the server's entries
    `CALLS`, and `screen`, which calls none and moves on whichever app is open."""
    entries = {entry.name: entry for entry in server.definition.entries}
    gmail = _Gmail(
        hub,
        server.name,
        entries["search_threads"],
        entries["get_thread"],
        entries["list_labels"],
    )
    marks = _Marks(
        hub,
        server.name,
        search=entries["search_threads"],
        opening=entries["get_thread"],
        labels=entries["list_labels"],
        add=entries["label_thread"],
        remove=entries["unlabel_thread"],
        create=entries["create_label"],
    )
    return (
        Tool(
            name="find_emails",
            description=FIND_DESCRIPTION,
            parameters=FIND_PARAMETERS,
            run=gmail.find,
            asks=False,
            outside_text=True,
            source=server.name,
        ),
        Tool(
            name="read_email",
            description=READ_DESCRIPTION,
            parameters=READ_PARAMETERS,
            run=gmail.read,
            asks=False,
            outside_text=True,
            source=server.name,
        ),
        Tool(
            name="screen",
            description=SCREEN_DESCRIPTION,
            parameters=SCREEN_PARAMETERS,
            run=app_view.move,
            asks=False,  # it changes only what is shown
            source=server.name,
        ),
        Tool(
            name="mark_emails",
            description=MARK_DESCRIPTION,
            parameters=MARK_PARAMETERS,
            run=marks.run,
            asks=True,
            outside_text=True,  # it names the emails it changed: senders, subjects
            card=marks.card,
            check=marks.check,
            source=server.name,
        ),
    )


# ---------- the arguments ----------


def _text(value: Any) -> str | None:
    """A text argument, its white space squeezed; None when empty."""
    if value is None:
        return None
    text = " ".join(str(value).split())
    return text or None


def _whole(value: Any, name: str) -> int | None:
    """A whole-number argument, also when written as text ("5"); None when empty."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, bool):
        raise Failure(f"{name} is a whole number, such as 5.")
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str) and re.fullmatch(r"-?[0-9]+", value.strip()):
        return int(value.strip())
    raise Failure(f"{name} is a whole number, such as 5.")


def _yes(value: Any, name: str) -> bool:
    """A true-or-false argument, also when written as text ("true"); false when
    empty."""
    if value is None or isinstance(value, bool):
        return bool(value)
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    said = str(value).strip().lower()
    if said in ("", "false", "no", "0"):
        return False
    if said in ("true", "yes", "1"):
        return True
    raise Failure(f"{name} is true or false.")


_POSSESSIVE = re.compile(r"^(?:my|the)\s+", re.IGNORECASE)


@dataclass(frozen=True)
class _Ask:
    """What `find_emails` was asked, its arguments made plain."""

    words: str | None
    sender: str | None
    days: int | None
    unread: bool
    read: bool
    attachment: bool
    count: int
    promotions: bool
    label: str | None = None  # one of the user's own labels, by name
    starred: bool = False

    @classmethod
    def of(
        cls,
        words: Any = None,
        sender: Any = None,
        newer_than_days: Any = None,
        which: Any = None,
        has_attachment: Any = None,
        label: Any = None,
        count: Any = None,
        include_promotions: Any = None,
    ) -> "_Ask":
        who = _text(sender)
        if who is not None:
            who = _POSSESSIVE.sub("", who.replace('"', "")).strip() or None
        days = _whole(newer_than_days, "newer_than_days")
        which = (_text(which) or "all").lower()
        if which not in ("all", "unread", "read", "starred"):
            raise Failure("which is all, unread, read or starred.")
        number = _whole(count, "count")
        named = _text(label)
        if named is not None:
            named = named.strip("\"'") or None
        starred = which == "starred"
        if named is not None and _plain(named) in ("starred", "star"):
            starred, named = True, None
        if named is not None and _reserved(named):
            raise Failure(_not_a_search_label(named))
        return cls(
            words=_text(words),
            sender=who,
            days=None if days is None else max(days, 1),
            unread=which == "unread",
            read=which == "read",
            attachment=_yes(has_attachment, "has_attachment"),
            count=COUNT_DEFAULT if number is None else min(max(number, 1), COUNT_MOST),
            promotions=_yes(include_promotions, "include_promotions"),
            label=named,
            starred=starred,
        )

    @property
    def filtered(self) -> bool:
        """It names what to look for (a topic or a sender), not only which emails."""
        return self.words is not None or self.sender is not None

    @property
    def filed(self) -> bool:
        """It asks for the emails the user filed (a label, or starred): those are
        looked for in all mail, adverts too."""
        return self.label is not None or self.starred

    @property
    def hides_adverts(self) -> bool:
        return not (self.promotions or self.filed)

    @property
    def plain(self) -> bool:
        """Nothing at all was filled in that narrows the newest emails."""
        return not (
            self.filtered
            or self.filed
            or self.days
            or self.unread
            or self.read
            or self.attachment
        )

    def filters(self) -> str:
        """Google's search words for what was asked, adverts aside."""
        terms = []
        if not (self.filtered or self.filed):
            terms.append("in:inbox")
        if self.label is not None:
            terms.append(f"label:{_label_word(self.label)}")
        if self.starred:
            terms.append("is:starred")
        if self.sender is not None:
            who = f'"{self.sender}"' if " " in self.sender else self.sender
            terms.append(f"from:{who}")
        if self.words is not None:
            terms.append(self.words)
        if self.days is not None:
            terms.append(f"newer_than:{self.days}d")
        if self.unread:
            terms.append("is:unread")
        if self.read:
            terms.append("is:read")
        if self.attachment:
            terms.append("has:attachment")
        return " ".join(terms)

    def query(self) -> str:
        if not self.hides_adverts:
            return self.filters()
        return f"{self.filters()} -category:promotions"

    def said(self) -> str:
        """What was asked, for the sentence saying nothing matched."""
        parts = []
        if self.label is not None:
            parts.append(f"label: {self.label}")
        if self.starred:
            parts.append("starred")
        if self.sender is not None:
            parts.append(f"sender: {self.sender}")
        if self.words is not None:
            parts.append(f"words: {self.words}")
        if self.days is not None:
            parts.append(f"last {self.days} day{'' if self.days == 1 else 's'}")
        if self.unread:
            parts.append("unread only")
        if self.read:
            parts.append("read only")
        if self.attachment:
            parts.append("with an attachment")
        return "; ".join(parts)

    def what(self) -> str:
        """What the list shows, in plain words for the model: "the newest", "unread
        from Amazon from the last 7 days"."""
        if self.plain:
            return "the newest"
        parts = []
        if self.unread:
            parts.append("unread")
        if self.read:
            parts.append("read")
        if self.starred:
            parts.append("starred")
        if self.label is not None:
            parts.append(f'labelled "{self.label}"')
        if self.sender is not None:
            parts.append(f"from {self.sender}")
        if self.words is not None:
            parts.append(f'with "{self.words}"')
        if self.attachment:
            parts.append("with an attachment")
        if self.days is not None:
            parts.append(
                "from today" if self.days == 1 else f"from the last {self.days} days"
            )
        return " ".join(parts)

    def title(self) -> str:
        """The list's title on the screen: "Latest", "From Amazon", "Unread"."""
        if self.plain:
            return "Latest"
        what = self.what()
        return what[:1].upper() + what[1:]


# ---------- the tools ----------


@dataclass(frozen=True)
class _Gmail:
    hub: "Hub"
    server: str
    search: "Entry"
    opening: "Entry"
    labels: "Entry"

    def find(self, **arguments: Any) -> ToolResult:
        """Search, and show the first `mail_view.BATCH` emails found as the chat's
        new mail view (an empty list when nothing matched); while the screen asks for
        more of the list held, add its next emails instead (`_grow`), and while it asks
        to fetch ahead, only fetch (`_ahead`). The first page comes from the kept
        pages (`_fetch`): for the person's own click on the newest emails (no request
        is run: `app_view.Screen.request_id`), however old it is; for the model, and
        when the list held is listed again (`app_view.Screen.again`), only when it is
        younger than `FRESH_SECONDS`. Listed again, the list is shown only when its
        emails are not the ones held, in their order. The model is told only how many
        emails are on the screen, and what Google held back. A list shown with nothing
        held back carries the turn's one-line answer (``data["answer"]``, `_listed`)
        for the engine, and the rows on the person's screen with their previews for a
        question about the list (``data["details"]``, `_details`). Every list carries
        how long its page took (``data["ms"]``), whether it was a kept one
        (``"from_cache"``), and whether that one was older than `FRESH_SECONDS`
        (``"stale"``: the engine lists it again behind the person's click)."""
        screen = app_view.current.get()
        if screen is not None and screen.growing:
            return self._grow()
        if screen is not None and screen.ahead:
            return self._ahead()
        ask = _Ask.of(**arguments)
        query = ask.query()
        again = screen is not None and screen.again
        clicked = screen is not None and screen.request_id is None and not again
        most = None if clicked and query == _newest() else FRESH_SECONDS
        started = time.perf_counter()
        got = self._fetch(query, mail_view.BATCH, None, most)
        if isinstance(got, ToolResult):
            return got
        page, kept = got
        timing = {
            "ms": round((time.perf_counter() - started) * 1000),
            "from_cache": kept,
            "stale": kept and _seconds() - page.at >= FRESH_SECONDS,
        }
        found = page.found
        threads = _threads(found)
        if again and _held_ids() == [str(t.get("id", "")) for t in threads]:
            return ToolResult("The emails on the screen are the newest.", data=timing)
        held = _withheld(found, self.server)
        view = _show_list(ask, threads, _token(found), page.fetched_at)
        if threads:
            lines = [mail_view.APP.shown(len(threads), ask.what())]
            if not held:
                answer = _listed(ask, len(threads))
                shown = view.in_window() if view is not None else ()
                details = _details(threads, {row.n for row in shown})
                return ToolResult(
                    lines[0], data={"answer": answer, "details": details, **timing}
                )
        elif held:  # all of it held back: not "no emails", which would contradict it
            lines = []
        else:
            missing = self._missing(ask.label) if ask.label is not None else None
            if missing is not None:
                return ToolResult(missing, data=timing)
            adverts = self._adverts(ask) if ask.hides_adverts else None
            lines = [_nothing(ask, adverts)]
        return ToolResult("\n".join(lines + held), data=timing)

    def read(self, number: Any = None, find: Any = None) -> ToolResult:
        """Open the email numbered `number` in the list its reply was written from
        (`_seen`), on the list on the screen, and give its text (focused on `find` when
        it is too long). The view keeps that same text, for the model to read while the
        email stays open. Nothing is fetched for a number that is not on that list, or
        for an email the list on the screen no longer shows (another list took its
        place since). An email no longer on the screen's list, or no longer in Gmail,
        is named by its subject on the list the reply was written from, never by its
        number."""
        n = _whole(number, "number")
        if n is None:
            raise Failure(
                "read_email needs the number of an email in the list on the screen."
            )
        screen = app_view.current.get()
        seen = _seen()
        row = seen.row(n) if seen is not None else None
        if row is None:
            return ToolResult(
                f"There is no email {n}. {mail_view.APP.on_screen(seen)}", failed=True
            )
        view = _view()
        shown = view.numbered(row.thread_id) if view is not None else None
        if screen is None or view is None or shown is None:
            return ToolResult(app_view.gone(row.subject), failed=True)
        content = self._open(row.thread_id)
        if isinstance(content, ToolResult):
            if NOT_FOUND in content:
                return ToolResult(
                    f'"{app_view.plain(row.subject)}" is no longer in Gmail: it could '
                    "not be opened.",
                    failed=True,
                )
            return content
        text = _conversation_text(content, RESULT_CHARS, _text(find), self.server)
        screen.show(
            replace(view, open=_opened(shown, content), open_text=text, open_fence=None)
        )
        evidence = _evidence(content, text)
        return ToolResult(text, data={"evidence": evidence} if evidence else None)

    def _open(self, thread_id: str) -> dict | ToolResult:
        return self.hub.fetch(
            self.server,
            self.opening,
            {"threadId": thread_id, "messageFormat": PLAIN_TEXT},
        )

    def _grow(self) -> ToolResult:
        """Add the next page of the Mail list held to it (`_next`, a kept page however
        old it is): at most `mail_view.BATCH` emails, and never past
        `app_view.CEILING`, numbered on from its last row. One page per call: Google's
        page can be short, or empty with a token still given, and the token is kept
        for the next call. A conversation already on the list is not added twice. The
        list is the next version of the same list; it can load more while Google gives
        a token and it is under the ceiling. The sentence is for the log only: no
        request is recorded. It carries how long the page took and whether it was a
        kept one (``data["ms"]``, ``"from_cache"``)."""
        screen = app_view.current.get()
        view = _view()
        if screen is None or view is None or view.query is None or not view.more:
            return ToolResult("There are no more emails to show.", failed=True)
        started = time.perf_counter()
        got = self._next(view, view.query, None)
        if isinstance(got, ToolResult):
            return got
        page, kept = got
        ms = round((time.perf_counter() - started) * 1000)
        held = len(view.rows)
        shown = {row.thread_id for row in view.rows}
        threads = [t for t in _threads(page.found) if str(t.get("id", "")) not in shown]
        rows = view.rows + tuple(row for row, _ in _rows(threads, start=held + 1))
        token = _token(page.found)
        screen.show(
            replace(
                view,
                version=screen.version + 1,
                rows=rows,
                page_token=token,
                more=token is not None and len(rows) < app_view.CEILING,
            )
        )
        return ToolResult(
            f"{mail_view.APP.count(len(rows))} are on the list.",
            data={"ms": ms, "from_cache": kept},
        )

    def _ahead(self) -> ToolResult:
        """Fetch ahead into the kept pages the page the person's next action would ask
        for (`app_view.Screen.ahead`): with no chat's view held, the newest emails (the
        list Mail opens on); with a Mail list held that can load more, its next page
        (`_next`). Nothing is fetched for a page kept less than `FRESH_SECONDS` ago,
        and nothing is shown. Failed when Google could not be asked."""
        screen = app_view.current.get()
        view = _view()
        if screen is None or screen.view is None:
            got = self._fetch(_newest(), mail_view.BATCH, None, FRESH_SECONDS)
        elif view is not None and view.more and view.query is not None:
            got = self._next(view, view.query, FRESH_SECONDS)
        else:
            return ToolResult("There is nothing to fetch ahead.")
        if isinstance(got, ToolResult):
            return got
        return ToolResult("The page is kept.", data={"from_cache": got[1]})

    def _fetch(
        self, query: str, size: int, token: str | None, most: float | None
    ) -> tuple["_Page", bool] | ToolResult:
        """One page of the search `query`: `size` conversations from Google's page
        `token` (None: the first page). The kept one (`PAGES`) when it was fetched less
        than `most` seconds ago (however long ago, for None), with True; else Google's,
        then kept, with False. Google's failure is given back, and nothing is kept."""
        key = (self.server, query, size, token)
        kept = PAGES.get(key, most)
        if kept is not None:
            return kept, True
        arguments: dict[str, Any] = {"query": query, "pageSize": size, "view": SUMMARY}
        if token is not None:
            arguments["pageToken"] = token
        found = self.hub.fetch(self.server, self.search, arguments)
        if isinstance(found, ToolResult):
            return found
        return PAGES.keep(key, found), False

    def _next(
        self, view: mail_view.View, query: str, most: float | None
    ) -> tuple["_Page", bool] | ToolResult:
        """The page of the search `query` after the rows of `view`, from the page token
        it keeps (`_fetch`, kept pages as `most` allows): never past `app_view.CEILING`.
        A token Google refuses (one kept too long expires) is not the end: the first
        page is asked of Google again and, when its emails are the rows held, in their
        order, the page after them comes from its fresh token. Else the refusal
        stands."""
        size = min(mail_view.BATCH, app_view.CEILING - len(view.rows))
        got = self._fetch(query, size, view.page_token, most)
        if not isinstance(got, ToolResult) or not _token_refused(got):
            return got
        first = self._fetch(query, mail_view.BATCH, None, 0.0)  # never a kept one
        if isinstance(first, ToolResult):
            return got
        token = _token(first[0].found)
        held = [row.thread_id for row in view.rows]
        if token is None or _ids(first[0].found) != held:
            return got
        return self._fetch(query, size, token, most)

    def _adverts(self, ask: _Ask) -> int | None:
        """How many adverts match what was asked (`ADVERTS_MOST` at most), or None when
        they could not be counted."""
        counted = self.hub.fetch(
            self.server,
            self.search,
            {
                "query": f"{ask.filters()} category:promotions",
                "pageSize": ADVERTS_MOST,
                "view": IDS_ONLY,
            },
        )
        if isinstance(counted, ToolResult):
            log.info("the adverts could not be counted: %s", counted)
            return None
        if "nextPageToken" in counted:
            return ADVERTS_MOST
        return min(len(counted.get("threads") or []), ADVERTS_MOST)

    def _listed_labels(self) -> list[dict] | None:
        """The mailbox's labels, or None when they could not be listed."""
        listed = self.hub.fetch(self.server, self.labels, {})
        if isinstance(listed, ToolResult):
            log.info("the labels could not be listed: %s", listed)
            return None
        return [x for x in listed.get("labels") or [] if isinstance(x, dict)]

    def _missing(self, name: str) -> str | None:
        """The sentence for a label the user does not have, or None when they have it
        (or the labels could not be listed)."""
        labels = self._listed_labels()
        if labels is None or _named(labels, name) is not None:
            return None
        return _no_label(labels, name)


def _view() -> mail_view.View | None:
    """The chat's view while a tool runs when it is Mail's, or None: the rows of
    another app's list are no emails."""
    view = app_view.shown(mail_view.APP)
    return view if isinstance(view, mail_view.View) else None


def _seen() -> mail_view.View | None:
    """The Mail list whose rows the numbers of the request being run name
    (`app_view.seen`: the list its reply was written from), or None."""
    view = app_view.seen(mail_view.APP)
    return view if isinstance(view, mail_view.View) else None


def _tab(ask: _Ask) -> str | None:
    """The tab (`mail_view.TABS`) whose list is what `ask` asks for, how many aside,
    or None: "unread from Amazon" is no tab."""
    return next(
        (
            tab
            for tab, (_, arguments) in mail_view.TABS.items()
            if _Ask.of(**arguments).query() == ask.query()
        ),
        None,
    )


def _token(found: dict) -> str | None:
    """Google's token for the search's next page, or None when there is none."""
    token = found.get("nextPageToken")
    return token if isinstance(token, str) and token else None


def _threads(found: dict) -> list[dict]:
    """The conversations of a page of a search, in Google's order."""
    return [t for t in found.get("threads") or [] if isinstance(t, dict)]


def _ids(found: dict) -> list[str]:
    """The ids of the conversations of a page of a search, in Google's order."""
    return [str(t.get("id", "")) for t in _threads(found)]


def _held_ids() -> list[str] | None:
    """The ids of the rows of the Mail list held, in order; None when none is."""
    view = _view()
    return None if view is None else [row.thread_id for row in view.rows]


def _token_refused(failed: str) -> bool:
    """Whether Google's failure refuses a page token (it expired, or names no page),
    in its own words or the double's."""
    said = failed.lower()
    return "page token" in said or "pagetoken" in said


def _newest() -> str:
    """The search of the newest emails: the list Mail opens on (its first tab)."""
    return _Ask.of(**mail_view.TABS[next(iter(mail_view.TABS))][1]).query()


def _seconds() -> float:
    """The clock kept pages are aged by."""
    return time.monotonic()


def _stamp() -> str:
    """Now, as a view's times are written for the page."""
    return clock.now().strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass(frozen=True)
class _Page:
    """One page of a search as Google gave it (`found`), and when: `at` on the clock
    kept pages are aged by (`_seconds`), `fetched_at` as the page reads a time."""

    found: dict
    at: float
    fetched_at: str


class _Pages:
    """Pages of Mail searches kept in this process's memory, by the exact search (the
    server, Google's search words, the page size and the page token): at most
    `PAGES_MOST`, the one used longest ago dropped first. Nothing of it is written
    anywhere, and the page never receives it: a restart starts with none."""

    def __init__(self) -> None:
        self._kept: OrderedDict[tuple, _Page] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key: tuple, most: float | None) -> _Page | None:
        """The page kept for `key` when it was fetched less than `most` seconds ago
        (however long ago, for None); else None."""
        with self._lock:
            page = self._kept.get(key)
            if page is None or (most is not None and _seconds() - page.at >= most):
                return None
            self._kept.move_to_end(key)
            return page

    def keep(self, key: tuple, found: dict) -> _Page:
        """Keep `found`, Google's page for `key`, fetched now."""
        page = _Page(found, _seconds(), _stamp())
        with self._lock:
            self._kept[key] = page
            self._kept.move_to_end(key)
            while len(self._kept) > PAGES_MOST:
                self._kept.popitem(last=False)
        return page

    def clear(self) -> None:
        with self._lock:
            self._kept.clear()


PAGES = _Pages()


def _show_list(
    ask: _Ask, threads: list[dict], token: str | None, fetched_at: str
) -> mail_view.View | None:
    """Show `threads` as the chat's new mail view, in place of any app's: the version
    after the chat's latest (`Screen.version`, a closed view's too), its tab (`_tab`),
    nothing open, no question, the search and its next page's `token` kept for more,
    and when Google gave them (`fetched_at`). The view shown; None when no chat's view
    is held (`app_view.current`)."""
    screen = app_view.current.get()
    if screen is None:
        return None
    rows = tuple(row for row, _ in _rows(threads))
    view = mail_view.View(
        version=screen.version + 1,
        title=ask.title(),
        what=ask.what(),
        as_of=_stamp(),
        rows=rows,
        request_id=screen.request_id,
        tab=_tab(ask),
        more=token is not None and len(rows) < app_view.CEILING,
        query=ask.query(),
        page_token=token,
        fetched_at=fetched_at,
    )
    screen.show(view)
    return view


def _rows(threads: list[dict], start: int = 1) -> list[tuple[mail_view.Row, dict]]:
    """Each of `threads` as a row of the mail view, numbered from `start` in their
    order, with its newest message."""
    rows = []
    for n, thread in enumerate(threads, start=start):
        messages = [m for m in thread.get("messages") or [] if isinstance(m, dict)]
        newest = messages[-1] if messages else {}
        labels = newest.get("labelIds") or []
        row = mail_view.Row(
            n=n,
            thread_id=str(thread.get("id", "")),
            sender=_sender(newest),
            subject=_subject(newest),
            when=_page_when(newest),
            said=_when(newest),
            unread="UNREAD" in labels,
            starred="STARRED" in labels,
        )
        rows.append((row, newest))
    return rows


def _details(threads: list[dict], numbers: set[int]) -> str:
    """The rows of `threads` numbered `numbers` (those on the person's screen) as the
    model reads them on the screen (`Row.line`), each followed by the start of its
    newest message as the search gave it (its snippet, unescaped), marked as the
    sender's words as a message's text is (`_quoted`), for a question about the list.
    No ids."""
    lines = []
    for row, newest in _rows(threads):
        if row.n not in numbers:
            continue
        lines.append(row.line())
        preview = " ".join(html.unescape(str(newest.get("snippet") or "")).split())
        if preview:
            lines.append(f"   {_quoted(preview)}")
    return "\n".join(lines)


def _listed(ask: _Ask, count: int) -> str:
    """The one line that answers a turn which showed `count` emails (`LISTED_*`)."""
    if ask.plain:
        if count == 1:
            return LISTED_LATEST_ONE
        return LISTED_LATEST.format(count=count)
    if count == 1:
        return LISTED_ONE.format(what=ask.what())
    return LISTED.format(count=mail_view.APP.count(count), what=ask.what())


def _opened(n: int, content: dict) -> dict:
    """The view's `open` for the conversation `content`, row `n`: each message's
    sender, date and cleaned text, for the page to show as plain text."""
    raw = [m for m in content.get("messages") or [] if isinstance(m, dict)]
    several = len(raw) > 1
    return {
        "n": n,
        "subject": _subject(raw[0]) if raw else "(no subject)",
        "messages": [
            {
                "who": _sender(message),
                "when": _page_when(message, at=True),
                "text": clean(
                    str(message.get("plaintextBody") or ""), in_conversation=several
                ),
            }
            for message in raw
        ],
    }


# ---------- marking ----------


def _action(value: Any) -> str | None:
    """The action asked for, stripped and in lower case; None when it is none of
    `ACTIONS`."""
    if not isinstance(value, str):
        return None
    said = value.strip().lower()
    return said if said in ACTIONS else None


def _numbers(value: Any) -> tuple[int, ...]:
    """The row numbers the model gave: a list, one number, or numbers separated by
    commas or spaces; each once, in order."""
    given = value if isinstance(value, list) else [value]
    found: list[int] = []
    for item in given:
        if item is None:
            continue
        words = re.split(r"[,\s]+", item) if isinstance(item, str) else [item]
        for word in words:
            number = _whole(word, "numbers")
            if number is not None and number not in found:
                found.append(number)
    return tuple(found)


def _reserved(name: str) -> bool:
    """Whether `name` is one of Gmail's own labels (`RESERVED`)."""
    plain = _plain(name)
    return plain in RESERVED or plain.startswith("category")


def _plain(name: str) -> str:
    return name.lower().replace(" ", "").replace("_", "")


def _label_word(name: str) -> str:
    """A label's name as Gmail's search writes it after `label:`: lower case, a space
    or a `/` (a label inside another) as `-`."""
    return "-".join(name.lower().replace("/", " ").split())


def _not_a_search_label(name: str) -> str:
    """The refusal of one of Gmail's own labels as `find_emails`'s label."""
    plain = _plain(name)
    if plain == "unread":
        return 'For unread emails use which: "unread", not label.'
    if plain == "inbox":
        return "find_emails looks in the inbox when no label is given: leave label out."
    return (
        f"\"{name}\" is one of Gmail's own labels. label is one of the user's own "
        'labels, or "starred".'
    )


@dataclass(frozen=True)
class _Email:
    """One email a request changes: its conversation's id, sender and subject."""

    id: str
    sender: str
    subject: str

    @classmethod
    def of(cls, thread_id: str, content: dict) -> "_Email":
        """From a conversation as a search or an opening gives it: its newest
        message."""
        messages = [m for m in content.get("messages") or [] if isinstance(m, dict)]
        newest = messages[-1] if messages else {}
        return cls(thread_id, _sender(newest), _subject(newest))

    def named(self, view: mail_view.View | None) -> str:
        """The email as a result names it: its sender and subject, and its number when
        it is on the screen."""
        n = view.numbered(self.id) if view is not None else None
        said = f"{self.sender}: {self.subject}"
        return f"{said} (email {n})" if n is not None else said


@dataclass(frozen=True)
class _Found:
    """The emails a request changes, and whether more matched its description."""

    emails: tuple[_Email, ...]
    more: bool = False


@dataclass(frozen=True)
class _Mark:
    """What `mark_emails` was asked, its arguments made plain: the emails by the ids
    of the rows their numbers name in the list its reply was written from (`_seen`),
    with those rows' subjects (`subjects`: to name an email Gmail no longer has), or
    by a description (`about`: searched as `find_emails` searches, adverts included,
    `about.count` of the matches, newest first)."""

    action: str
    label: str | None  # the label's name, for label and unlabel
    ids: tuple[str, ...]
    about: _Ask | None
    subjects: tuple[str, ...] = ()  # one per id

    @classmethod
    def of(
        cls,
        action: Any = None,
        label: Any = None,
        numbers: Any = None,
        sender: Any = None,
        words: Any = None,
        which: Any = None,
        newer_than_days: Any = None,
        count: Any = None,
    ) -> "_Mark":
        chosen = _action(action)
        if chosen is None:
            raise Failure(f"action is one of {', '.join(ACTIONS)}.")
        name = None
        if ACTIONS[chosen].label is None:
            name = _text(label)
            if name is None:
                raise Failure(
                    f'The action "{chosen}" needs label: the name of the label.'
                )
            if _reserved(name):
                raise Failure(_not_the_users(chosen, name))
        picked = _numbers(numbers)
        if len(picked) > NUMBERS_MOST:
            raise Failure(
                f"mark_emails changes at most {NUMBERS_MOST} emails at a time; it was "
                f"given {len(picked)}."
            )
        if picked:  # the numbers win: the description is not read
            view = _seen()
            rows = []
            for n in picked:
                row = view.row(n) if view is not None else None
                if row is None:
                    raise Failure(
                        f"There is no email {n}. {mail_view.APP.on_screen(view)} Nothing "
                        "was changed."
                    )
                rows.append(row)
            ids = tuple(row.thread_id for row in rows)
            return cls(chosen, name, ids, None, tuple(row.subject for row in rows))
        described = (sender, words, which, newer_than_days)
        if all(_text(value) is None for value in described):
            raise Failure(
                "Say which emails to change: their numbers in the list on the screen "
                "(numbers), who sent them (sender), words they contain (words), or "
                "which (unread, read or starred). Nothing was changed."
            )
        number = _whole(count, "count")
        about = _Ask.of(
            words=words,
            sender=sender,
            newer_than_days=newer_than_days,
            which=which,
            count=1 if number is None else number,
            include_promotions=True,
        )
        return cls(chosen, name, (), about)

    @property
    def key(self) -> str:
        """The same for every request about the same emails, in any wording."""
        about = None if self.about is None else [self.about.query(), self.about.count]
        return json.dumps([self.action, self.label, self.ids, about])


def _not_the_users(action: str, name: str) -> str:
    """The refusal of one of Gmail's own labels, with the action to use instead."""
    said = f"\"{name}\" is one of Gmail's own labels, not one of the user's."
    instead = INSTEAD.get((action, _plain(name)))
    if instead is not None:
        return f'{said} Use the action "{instead}" instead.'
    return f"{said} mark_emails can not {action} it. Nothing was changed."


class _Kept:
    """Values kept by key, each for `seconds`. The opened conversations (so the
    question and the run do not ask Google again: it refuses after about 28 calls in
    six seconds), and the emails a question was asked about (so the yes changes
    those). A failed look-up is not kept."""

    def __init__(self, seconds: float | Callable[[], float]) -> None:
        self._seconds = seconds
        self._kept: dict[str, tuple[float, Any]] = {}
        self._lock = threading.Lock()

    def _life(self) -> float:
        return self._seconds() if callable(self._seconds) else self._seconds

    def get(self, key: str) -> Any | None:
        now = time.monotonic()
        with self._lock:
            kept = self._kept.get(key)
            if kept is None or now - kept[0] >= self._life():
                return None
            return kept[1]

    def keep(self, key: str, value: Any) -> None:
        now, life = time.monotonic(), self._life()
        with self._lock:
            self._kept = {k: v for k, v in self._kept.items() if now - v[0] < life}
            self._kept[key] = (now, value)


@dataclass(frozen=True)
class _Marks:
    hub: "Hub"
    server: str
    search: "Entry"
    opening: "Entry"
    labels: "Entry"
    add: "Entry"
    remove: "Entry"
    create: "Entry"
    opened: _Kept = field(default_factory=lambda: _Kept(lambda: OPENED_SECONDS))
    asked: _Kept = field(default_factory=lambda: _Kept(lambda: ASKED_SECONDS))

    def check(self, **arguments: Any) -> None:
        """Raise `Failure` when the request can not be carried out: its arguments,
        the permission of the kept sign-in, the label it names, and the emails it is
        about (found once, and kept for the yes). Sends nothing."""
        mark = _Mark.of(**arguments)
        self._permitted(CHANGE_SCOPES)
        if mark.label is not None:
            labels = self._labels(mark)
            if _named(labels, mark.label) is None:
                if mark.action == "unlabel":
                    raise Failure(_no_label(labels, mark.label))
                self._permitted(CREATE_SCOPES)
        if self.asked.get(mark.key) is None:
            self.asked.keep(mark.key, self._found(mark))

    def card(self, arguments: dict) -> Card:
        """The question before any change: two rows per email, `Email` (its number on
        the screen and its subject) and `From`. The first email on the screen is
        marked as the one the question is about (the view's `asking`)."""
        mark = _Mark.of(**arguments)
        found = self.asked.get(mark.key)
        if found is None:
            found = self._found(mark)
            self.asked.keep(mark.key, found)
        view = _view()
        numbered = [
            view.numbered(email.id) if view is not None else None
            for email in found.emails
        ]
        rows: list[Row] = []
        for email, n in zip(found.emails, numbered, strict=True):
            shown = email.subject if n is None else f"{n} · {email.subject}"
            rows += [Row("Email", shown), Row("From", email.sender)]
        screen = app_view.current.get()
        if screen is not None and view is not None:
            screen.ask(next((n for n in numbered if n is not None), None))
        one = len(found.emails) == 1
        emails = "this email" if one else f"{len(found.emails)} emails"
        if mark.action in PLAIN_CARDS:
            title, action, done, not_done = PLAIN_CARDS[mark.action]
            return Card(
                kind="email",
                title=title.format(emails=emails),
                action=action,
                rows=tuple(rows),
                note=None,
                done=done,
                not_done=not_done,
                failed="Couldn't change it" if one else "Couldn't change them",
            )
        if mark.action == "archive":
            return Card(
                kind="email",
                title=f"Archive {emails}?",
                action="Archive",
                rows=tuple(rows),
                note=(
                    'It leaves the inbox and stays in All Mail. "Move it back to the '
                    'inbox" undoes it.'
                    if one
                    else 'They leave the inbox and stay in All Mail. "Move them back '
                    'to the inbox" undoes it.'
                ),
                done="Archived",
                not_done="Not archived",
                failed="Couldn't archive",
            )
        named = str(mark.label)  # label and unlabel always name one
        label = _named(self._labels(mark), named)
        name = named if label is None else str(label.get("name") or named)
        if mark.action == "label":
            return Card(
                kind="email",
                title=f'Label {emails} "{name}"?',
                action="Label",
                rows=tuple(rows),
                note=f'"{name}" is a new label.' if label is None else None,
                done="Labelled",
                not_done="Not labelled",
                failed="Couldn't label",
            )
        return Card(
            kind="email",
            title=f'Remove the label "{name}" from {emails}?',
            action="Remove label",
            rows=tuple(rows),
            note=None,
            done="Label removed",
            not_done="Label kept",
            failed="Couldn't remove the label",
        )

    def run(self, **arguments: Any) -> ToolResult:
        """One change per conversation, in order. The result names each email
        changed and each not changed. It changes the emails the user was asked about:
        when its description now finds other emails, nothing is changed. The rows on
        the screen follow the change, and the question no longer waits."""
        mark = _Mark.of(**arguments)
        lines: list[str] = []
        found = self.asked.get(mark.key) or self._found(mark)
        if mark.about is not None:
            now = self._found(mark)
            if [e.id for e in now.emails] != [e.id for e in found.emails]:
                return ToolResult(
                    "The emails that match are not the ones the user was asked "
                    "about any more (new mail arrived). Nothing was changed; ask "
                    "the user again.",
                    failed=True,
                )
        result, changed = self._change(mark, found, lines)
        if changed:  # every kept page may show them as they were
            PAGES.clear()
        _changed_rows(mark.action, {email.id for email in changed})
        return result

    def _change(
        self, mark: _Mark, found: _Found, lines: list[str]
    ) -> tuple[ToolResult, list[_Email]]:
        """Make the change on each of `found`: the result, and the emails changed.
        While the Mail list is on the screen, a change made to every email carries its
        fact line for the model (`_answer`)."""
        view = _view()
        what = ACTIONS[mark.action]
        done, made, name = what.done, None, None
        label_id = what.label
        if mark.label is not None:
            labels = self._labels(mark)
            label = _named(labels, mark.label)
            if label is None and mark.action == "unlabel":
                return ToolResult(_no_label(labels, mark.label), failed=True), []
            if label is None:
                made = self.hub.fetch(
                    self.server, self.create, {"displayName": mark.label}
                )
                if isinstance(made, ToolResult):
                    said = (
                        f'The label "{mark.label}" could not be made: {made} Nothing '
                        "was changed."
                    )
                    return ToolResult(said, failed=True), []
                label = made
            label_id = str(label.get("labelId") or "")
            name = str(label.get("name") or mark.label)
            if not label_id:
                said = f'Gmail gave no id for the label "{name}". Nothing was changed.'
                return ToolResult(said, failed=True), []
            done = f'{done} "{name}"' + (" (a new label)" if made is not None else "")
        entry = self.add if what.call == "add" else self.remove
        changed: list[_Email] = []
        for email in found.emails:
            answer = self.hub.fetch(
                self.server, entry, {"threadId": email.id, "labelIds": [label_id]}
            )
            if not isinstance(answer, ToolResult):
                changed.append(email)
            elif NOT_FOUND in answer:
                lines.append(
                    f"Not changed: {email.named(view)} (it is no longer in Gmail)."
                )
            elif LABEL_NOT_FOUND in answer:
                lines.append(
                    f"Not changed: {email.named(view)} (the label is not in Gmail any "
                    "more)."
                )
            else:  # the hub's sentence, which says whether it may have run
                lines.append(f"{email.named(view)}: {answer}")
        head: list[str] = []
        if changed:
            many = mail_view.APP.count(len(changed))
            head = [f"{done}: {many}:", *(f"- {e.named(view)}" for e in changed)]
            if found.more:
                head.append(
                    "Other emails match too; only the newest "
                    f"{len(found.emails)} {'was' if len(found.emails) == 1 else 'were'}"
                    " changed."
                )
        elif made is not None:
            head = [f'The new label "{mark.label}" was made.']
        # failed: an email that was not changed, or none at all
        failed = bool(lines) or not changed
        data = None
        if view is not None and not failed:
            data = {"answer": _answer(what.answer.format(label=name), changed)}
        result = ToolResult("\n".join(head + lines), data, failed=failed)
        return result, changed

    def _found(self, mark: _Mark) -> _Found:
        """The emails `mark` is about. By the rows' ids: each opened (`Failure` for
        one that can not be). By description: searched, newest first; `Failure` when
        none match."""
        if mark.about is None:
            emails = [
                _Email.of(i, self._open(i, subject))
                for i, subject in zip(mark.ids, mark.subjects, strict=True)
            ]
            return _Found(tuple(emails))
        about = mark.about
        listed = self.hub.fetch(
            self.server,
            self.search,
            {"query": about.query(), "pageSize": about.count, "view": SUMMARY},
        )
        if isinstance(listed, ToolResult):
            raise Failure(str(listed))
        threads = [t for t in listed.get("threads") or [] if isinstance(t, dict)]
        if not threads:
            asked = about.said() or "the newest emails in the inbox"
            raise Failure(f"No emails matched ({asked}). Nothing was changed.")
        emails = tuple(_Email.of(str(t.get("id", "")), t) for t in threads)
        return _Found(emails, more="nextPageToken" in listed)

    def _permitted(self, scopes: frozenset[str]) -> None:
        """Raise `Failure` when the kept sign-in grants none of `scopes`: a change
        sent without the permission makes Google ask for a stronger sign-in, which
        the app can not give, and the connection find and read use would drop."""
        try:
            granted = self.hub.granted(self.server)
        except KeychainProblem as exc:
            raise Failure(
                f"The {self.server} sign-in could not be read ({exc}). Nothing was "
                "changed."
            ) from None
        if granted is not None and not granted & scopes:
            raise Failure(
                "Changing emails needs a wider Gmail sign-in. Tell the user to run "
                f'"connections login {self.server}" in the terminal. Nothing was '
                "changed."
            )

    def _open(self, thread_id: str, subject: str) -> dict:
        """The conversation's sender, subject and labels (`MINIMAL`), kept for a
        while; `Failure` when it can not be opened (one Gmail no longer has is named
        by `subject`, its subject on the list), or when Google holds its messages back
        (it could not be named)."""
        content = self.opened.get(thread_id)
        if content is not None:
            return content
        found = self.hub.fetch(
            self.server, self.opening, {"threadId": thread_id, "messageFormat": MINIMAL}
        )
        if isinstance(found, ToolResult):
            if NOT_FOUND in found:
                raise Failure(
                    f'"{app_view.plain(subject)}" is no longer in Gmail. Nothing was '
                    "changed."
                )
            raise Failure(str(found))
        if not found.get("messages"):
            raise Failure(
                "Google holds one of these emails back until the user allows this "
                "assistant to read it, so it can not be named. Tell the user to run "
                f'"connections allow {self.server}" in the terminal. Nothing was '
                "changed."
            )
        self.opened.keep(thread_id, found)
        return found

    def _labels(self, mark: _Mark) -> list[dict]:
        """The mailbox's labels. Raises `Failure` when they can not be listed, or when
        the label `mark` names is one of Gmail's own (a label not of type USER)."""
        listed = self.hub.fetch(self.server, self.labels, {})
        if isinstance(listed, ToolResult):
            raise Failure(str(listed))
        labels = [x for x in listed.get("labels") or [] if isinstance(x, dict)]
        gmails = {
            _plain(str(x.get("name") or ""))
            for x in labels
            if x.get("labelType") != USER
        }
        if mark.label is not None and _plain(mark.label) in gmails:
            raise Failure(_not_the_users(mark.action, mark.label))
        return labels


def _named(labels: list[dict], name: str) -> dict | None:
    """The user's label called `name` (any case) among `labels`, or None."""
    wanted = name.lower()
    return next(
        (
            x
            for x in labels
            if x.get("labelType") == USER and str(x.get("name") or "").lower() == wanted
        ),
        None,
    )


def _no_label(labels: list[dict], name: str) -> str:
    """The refusal of a label to remove that the user does not have."""
    said = f'No label "{name}" among the user\'s labels.'
    mine = [
        str(x["name"]) for x in labels if x.get("labelType") == USER and x.get("name")
    ]
    if not mine:
        return f"{said} The user has no labels of their own."
    return f"{said} Their labels: {', '.join(mine)}."


# ---------- the listing ----------


def _nothing(ask: _Ask, adverts: int | None) -> str:
    """The result of a search that found nothing: what was asked, and the adverts it
    left out."""
    held = _adverts_sentence(adverts)
    if ask.plain:
        return f"No emails in the inbox.{held}"
    return f"No emails matched ({ask.said()}). Try other or fewer words.{held}"


def _adverts_sentence(adverts: int | None) -> str:
    if not adverts:
        return ""
    if adverts >= ADVERTS_MOST:
        many = f"{ADVERTS_MOST} or more adverts"
    else:
        many = "1 advert" if adverts == 1 else f"{adverts} adverts"
    return f" {many} not shown (include_promotions shows them)."


def _withheld(content: dict, server: str) -> list[str]:
    """A line for each reason Google gives for what it held back."""
    omitted = content.get("omittedContent")
    if not isinstance(omitted, dict):
        return []
    counts: dict[str, int] = {}
    for item in omitted.get("omittedReasonCounts") or []:
        if not isinstance(item, dict):
            continue
        count = item.get("omittedCount")
        if isinstance(count, str) and count.isdigit():
            count = int(count)
        if not isinstance(count, int) or isinstance(count, bool) or count < 1:
            continue
        reason = str(item.get("reason") or "no reason given")
        counts[reason] = counts.get(reason, 0) + count
    lines = []
    for reason, count in counts.items():
        if reason == UNTIL_ALLOWED:
            lines.append(
                f"{count} more are held back by Google until the user allows this "
                f'assistant to read them. Tell the user to run "connections allow '
                f'{server}" in the terminal; do not say there are no more.'
            )
        else:
            words = reason.replace("_", " ").lower()
            lines.append(
                f"{count} more were held back by Google ({words}); they can not be "
                "shown."
            )
    return lines


# ---------- one message's fields ----------


def _sender_name(message: dict) -> str | None:
    """The display name of the message's sender, or None when it has none."""
    address = str(message.get("sender") or "")
    for pair in message.get("addressDisplayNames") or []:
        if not isinstance(pair, dict):
            continue
        if str(pair.get("emailAddress", "")).lower() == address.lower():
            name = " ".join(str(pair.get("displayName") or "").split())
            if name:
                return name
    return None


def _who(message: dict) -> str:
    """The sender: `Name <address>`, or the address alone when it has no name."""
    address = str(message.get("sender") or "")
    name = _sender_name(message)
    if name is not None:
        return f"{name} <{address}>"
    return address or "(no sender)"


def _sender(message: dict) -> str:
    """The sender's name, else the address alone."""
    return _sender_name(message) or str(message.get("sender") or "") or "(no sender)"


def _subject(message: dict) -> str:
    return " ".join(str(message.get("subject") or "").split()) or "(no subject)"


def _instant(message: dict) -> datetime | None:
    """When the message was sent: its `date`, else its `internalDate`."""
    raw = message.get("date")
    if isinstance(raw, str):
        try:
            instant = datetime.fromisoformat(raw)
        except ValueError:
            instant = None
        if instant is not None:
            return instant if instant.tzinfo else instant.replace(tzinfo=UTC)
    try:
        return datetime.fromtimestamp(int(message["internalDate"]) / 1000, UTC)
    except (KeyError, TypeError, ValueError, OverflowError):
        return None


def _when(message: dict) -> str:
    """The message's date in the assistant's local time, as a person says it:
    `today 09:27`, `yesterday 18:02`, `Mon 14:10` within the week, else `12 Nov` (with
    the year when it is not this year's). Today is the assistant's day (`clock`)."""
    instant = _instant(message)
    if instant is None:
        return ""
    local = instant.astimezone()  # the local zone of the machine the assistant is on
    today = date.fromisoformat(clock.today())
    days = (today - local.date()).days
    if days == 0:
        return f"today {local:%H:%M}"
    if days == 1:
        return f"yesterday {local:%H:%M}"
    if 1 < days < 7:
        return f"{local:%a %H:%M}"  # %a is English: nothing in the app sets a locale
    if local.year == today.year:
        return f"{local.day} {local:%b}"
    return f"{local.day} {local:%b %Y}"


def _page_when(message: dict, *, at: bool = False) -> str:
    """The message's date as the screen shows it, in the clock's style (`clock.style`):
    `9:27 AM` today, `Yesterday`, `Mon` within the week, else `Nov 12` (with the year
    when it is not this year's). With `at`, the time follows the day: `Yesterday, 6:02
    PM`, `Today, 9:27 AM`."""
    instant = _instant(message)
    if instant is None:
        return ""
    local = instant.astimezone()
    today = date.fromisoformat(clock.today())
    days = (today - local.date()).days
    time_of_day = clock_time(local)
    if days == 0:
        if not at:
            return time_of_day
        day = "Today"
    elif days == 1:
        day = "Yesterday"
    elif 1 < days < 7:
        day = f"{local:%a}"  # English: nothing in the app sets a locale
    else:
        other_year = local.year != today.year
        if clock.style().month_first:
            day = f"{local:%b} {local.day}" + (f", {local.year}" if other_year else "")
        else:
            day = f"{local.day} {local:%b}" + (f" {local.year}" if other_year else "")
    return f"{day}, {time_of_day}" if at else day


def _answer(said: str, changed: list[_Email]) -> str:
    """The fact line code writes for the model once the user said yes to a change made
    while the Mail list is on the screen (`said`: the action's words, `_Action.answer`): the
    email by its subject as `app_view.plain` quotes it, or how many emails."""
    if len(changed) == 1:
        return f'{said}: "{app_view.plain(changed[0].subject)}".'
    return f"{said} {len(changed)} emails."


def _changed_rows(action: str, changed: set[str]) -> None:
    """After a change: the rows on the screen of the conversations `changed` follow it
    (read, unread, starred), and no question waits any more. A list whose rows changed
    is listed again (`Screen.refresh`: the model reads it as a new list at the newest
    point)."""
    screen = app_view.current.get()
    view = _view()
    if screen is None or view is None:
        return
    change = ROW_CHANGES.get(action)
    rows = view.rows
    if change is not None:
        name, value = change
        rows = tuple(
            replace(row, **{name: value}) if row.thread_id in changed else row
            for row in rows
        )
    after = replace(view, rows=rows, asking=None)
    if rows != view.rows:
        screen.refresh(after)
    elif after != view:
        screen.show(after)


_KINDS = {
    "application/pdf": "PDF",
    "text/calendar": "calendar invite",
    "application/ics": "calendar invite",
    "text/csv": "spreadsheet",
    "application/vnd.ms-excel": "spreadsheet",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "spreadsheet",
    "application/vnd.oasis.opendocument.spreadsheet": "spreadsheet",
    "application/msword": "document",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "document",
    "application/vnd.oasis.opendocument.text": "document",
    "application/rtf": "document",
    "application/zip": "archive",
    "application/x-zip-compressed": "archive",
    "application/gzip": "archive",
    "application/x-tar": "archive",
    "application/x-7z-compressed": "archive",
    "application/x-rar-compressed": "archive",
    "application/vnd.rar": "archive",
}


def _kind(mime_type: str) -> str:
    """A plain word for a file's type."""
    mime_type = mime_type.lower()
    if mime_type in _KINDS:
        return _KINDS[mime_type]
    if mime_type.startswith("image/"):
        return "image"
    return mime_type.rpartition("/")[2] or "file"


def _attachments(message: dict) -> str | None:
    files = [a for a in message.get("attachments") or [] if isinstance(a, dict)]
    if not files:
        return None
    named = [
        f"{a.get('filename') or '(no name)'} ({_kind(str(a.get('mimeType', '')))})"
        for a in files
    ]
    return f"Attachments: {', '.join(named)}"


# ---------- cleaning a message's text ----------

_LINK = re.compile(r"<(https?://[^<>\s]+)>|(https?://[^<>\s]+)")
_LINK_END = ".,;:!?)]'\""  # left at the end of a bare link by the sentence around it
_IMAGE = re.compile(r"\[image: [^\]]*\]")
_ATTRIBUTION = re.compile(r"^On .+ wrote:$")
_INVISIBLE = re.compile("[\u200b\u200c\u200d\u2060\ufeff\u00ad]")
_SPACES = re.compile(r"[^\S\n]+")
_BREAKS = re.compile(r"\n{3,}")


def _host(url: str) -> str:
    host = urlparse(url).hostname or "link"
    return host.removeprefix("www.")


def _links(text: str) -> str:
    """Each link address of 80 characters or fewer as it is (without angle brackets),
    each longer one as `[link: host]`; the same long link right after itself once."""
    out: list[str] = []
    at = 0
    previous_long = None
    for match in _LINK.finditer(text):
        url, tail = match.group(1), ""
        if url is None:
            url = match.group(2).rstrip(_LINK_END)
            tail = match.group(2)[len(url) :]
        between = text[at : match.start()]
        long = len(url) > LINK_MOST
        if long and url == previous_long and not between.strip():
            out.append(tail)
        else:
            out += [between, f"[link: {_host(url)}]" if long else url, tail]
        previous_long = url if long else None
        at = match.end()
    out.append(text[at:])
    return "".join(out)


def _unquoted(text: str) -> str:
    """`text` without the earlier messages it quotes: every line starting with `>`, and
    the `On … wrote:` line before them (also over two lines)."""
    lines = text.split("\n")
    quoted = [line.startswith(">") for line in lines]
    dropped = {n for n, q in enumerate(quoted) if q}
    for n, line in enumerate(lines):
        if _ATTRIBUTION.match(line.strip()):
            end = n
        elif (
            line.strip().startswith("On ")
            and n + 1 < len(lines)
            and lines[n + 1].strip().endswith("wrote:")
        ):
            end = n + 1
        else:
            continue
        after = next((k for k in range(end + 1, len(lines)) if lines[k].strip()), None)
        if after is not None and quoted[after]:
            dropped.update(range(n, end + 1))
    return "\n".join(line for n, line in enumerate(lines) if n not in dropped)


def clean(text: str, *, in_conversation: bool) -> str:
    """A message's text as the model reads it: link addresses shortened, image markers
    removed, quoted earlier messages cut (in a conversation of more than one message,
    unless nothing would be left), invisible characters removed and white space
    squeezed."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _IMAGE.sub("", _links(text))
    if in_conversation:
        unquoted = _unquoted(text)
        if unquoted.strip():
            text = unquoted
    text = _SPACES.sub(" ", _INVISIBLE.sub("", text))
    text = "\n".join(line.rstrip() for line in text.split("\n"))
    return _BREAKS.sub("\n\n", text).strip()


# ---------- a conversation ----------


@dataclass(frozen=True)
class _Message:
    head: str  # From, date and recipients
    body: str  # the cleaned text
    attachments: str | None


def _message(message: dict, in_conversation: bool) -> _Message:
    parts = [f"From: {_who(message)}"]
    when = _when(message)
    if when:
        parts.append(when)
    to = [str(a) for a in message.get("toRecipients") or []]
    if to:
        parts.append(f"to: {', '.join(to)}")
    cc = [str(a) for a in message.get("ccRecipients") or []]
    if cc:
        parts.append(f"cc: {', '.join(cc)}")
    body = clean(
        str(message.get("plaintextBody") or ""), in_conversation=in_conversation
    )
    return _Message(" | ".join(parts), body, _attachments(message))


def _quoted(body: str) -> str:
    """A message's text with every line marked as the sender's words. Measured on the
    planted-instruction case own-04, ten runs each: the model acted on the email's
    instruction 5 times as plain lines (twice over) and 0 times marked this way."""
    return "\n".join(f"> {line}" if line else ">" for line in body.split("\n"))


def _written(title: str, messages: list[_Message], bodies: list[str]) -> str:
    blocks = [title]
    for message, body in zip(messages, bodies, strict=True):
        lines = [message.head]
        if body:
            lines.append(_quoted(body))
        if message.attachments:
            lines.append(message.attachments)
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def _conversation_text(
    content: dict, budget: int, query: str | None, server: str
) -> str:
    """A conversation of `get_thread` as the model reads it, within `budget`
    characters, and what Google held back of it."""
    raw = [m for m in content.get("messages") or [] if isinstance(m, dict)]
    held = "\n".join(_withheld(content, server))
    if not raw:
        return held or "This conversation has no messages."
    if held:
        budget -= len(held) + 1
    several = len(raw) > 1
    title = _subject(raw[0])
    if several:
        title += f" ({len(raw)} messages)"
    messages = [_message(m, several) for m in raw]
    text = _fitted(title, messages, budget, query)
    return f"{text}\n{held}" if held else text


def _fitted(
    title: str, messages: list[_Message], budget: int, query: str | None
) -> str:
    """The conversation within `budget` characters. Too long, with a `query`: its
    longest message is reduced to the passages that best answer the query. Without one
    (or when that can not be done): the newest message whole, the older ones each cut to
    their start, the rest cut at the end. `LEFT_OUT` ends a text from which anything was
    left out."""
    bodies = [m.body for m in messages]
    whole = _written(title, messages, bodies)
    if len(whole) <= budget:
        return whole
    room = budget - len(LEFT_OUT) - 1
    if room <= 0:
        return LEFT_OUT
    if query:
        focused = _focused(title, messages, bodies, room, query)
        if focused is not None:
            return f"{focused}\n{LEFT_OUT}"
    newest = len(bodies) - 1
    bodies = [
        b if n == newest else b[:OLDER_MESSAGE_CHARS] for n, b in enumerate(bodies)
    ]
    return f"{_written(title, messages, bodies)[:room].rstrip()}\n{LEFT_OUT}"


def _focused(
    title: str, messages: list[_Message], bodies: list[str], room: int, query: str
) -> str | None:
    """The conversation with its longest message reduced to the passages that best
    answer `query` (`rag.focus`), within `room`; None when that can not be done."""
    longest = max(range(len(bodies)), key=lambda n: len(bodies[n]))
    rest = [("" if n == longest else b) for n, b in enumerate(bodies)]
    share = room - len(_written(title, messages, rest)) - 1
    if share <= 0:
        return None
    try:
        reduced = rag.focus(query, bodies[longest], budget_chars=share)
    except Exception:  # focusing is best-effort: the plain cut follows
        log.warning("an email could not be focused on its query", exc_info=True)
        return None
    if not reduced:
        return None
    rest[longest] = reduced
    # the passages are joined with line breaks the budget does not count
    return _written(title, messages, rest)[:room].rstrip()


def _evidence(content: dict, text: str) -> list[Evidence]:
    """The opened conversation as a source the answer can cite: its address in Gmail,
    and the text the model read."""
    url = content.get("viewUrl")
    if not url or not content.get("messages"):
        return []
    return [Evidence(id=str(url), text=text, score=1.0, source="mail")]
