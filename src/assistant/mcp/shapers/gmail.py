"""Gmail's tools for the model, made here in the door from Google's own results:
`find_emails` (a search, newest first, shown to the user as a list), `read_email` (one
email of the list the user was looking at opened, and its text for the model) and
`mark_emails` (read or unread, starred or not, archived or back in the inbox, or one of
the user's labels added or removed, on whole conversations).

Mail is read from the copy of the mailbox kept on this Mac (`assistant.mail_copy`)
where it has the answer: a tab's list (the newest, the unread, the starred emails) and
a conversation's text. Any other search goes to Gmail, and what it finds is added to
the copy. Every call to Gmail goes through the copy's door (`mail_copy.Door`, made
here), which keeps Google's pace.

The model points at an email by its number on the list its reply was written from
(`agent.snapshot.number`), never by an id. `find_emails` tells the model only how many
emails it showed; its result carries the list it showed (``data["shown"]``: refs and
positions, which the turn engine keeps and shows) and the turn's one-line answer
(``data["answer"]``). `read_email`'s result carries the email it opened, beside the
list it was opened from (``data["shown"]``). A conversation reaches the model as plain
lines, never Google's JSON, cleaned of what the model can not use (long link addresses, image markers, quoted
earlier messages, invisible characters), the whole within `RESULT_CHARS`. Google's
search words are written here from the arguments, so the model never writes them.
Mail's list and open email as the page shows them are written here too (`item`,
`opened`).

`mark_emails` takes the numbers of rows of that list, or finds the emails itself from a
description (sender, words, unread or not), as `find_emails` does. It asks the user
first for every action (the yes changes the emails the question named: its card's
`refs`). Its result names each email it changed, and carries the emails changed
(``data["changed"]``) and the line the turn records, which names each email by its
number on the list, never by its subject (``data["answer"]``); the copy follows the
change at once. The only Gmail labels it ever sends are its own (`UNREAD`, `STARRED`,
`INBOX`) and the user's own labels, found by name; and it sends no change the kept
sign-in does not permit.
"""

import hashlib
import json
import logging
import re
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, Any
from urllib.parse import urlparse

from assistant import app_view, clock, mail_copy, mail_view
from assistant.agent import security
from assistant.knowledge import rag
from assistant.knowledge.evidence import Evidence
from assistant.mcp import keychain
from assistant.mcp.keychain import KeychainProblem
from assistant.tools import tool
from assistant.tools.tool import Card, Failure, Row, Tool, ToolResult
from assistant.tools.when import clock_time

if TYPE_CHECKING:
    from assistant.mcp.hub import Hub
    from assistant.mcp.settings import Server

log = logging.getLogger(__name__)

NAMES = ("find_emails", "read_email", "mark_emails")  # the tools made
# the entries called, never on the menu: the tools' calls, and the send the person
# makes by hand from the app through the same door (`mail_view.SEND_CALL`), which no
# tool here makes
CALLS = (
    "search_threads",
    "get_thread",
    "list_labels",
    "label_thread",
    "unlabel_thread",
    "create_label",
    mail_view.SEND_CALL,
)

# One result as a whole, in characters: it fits the share of the model's context a
# tool result is given (`Settings.result_cap`, 1,500 tokens, in `context/builder.py`).
RESULT_CHARS = 5000
COUNT_MOST = 10  # emails `mark_emails` changes by a description, at most
ADVERTS_MOST = 50  # adverts counted at most; a full page is said as "50 or more"
LINK_MOST = 80  # a longer link address is shown as its host
OLDER_MESSAGE_CHARS = 300  # what an older message keeps when a conversation is too long
IDS_ONLY = "THREAD_VIEW_IDS_ONLY"  # each conversation's id alone
UNTIL_ALLOWED = "DATA_PROTECTION_POLICY"  # held back until the user allows it
LEFT_OUT = (
    "[Part of this email is not shown. Open it again by its number with words to look "
    "for in it.]"
)
# The turn's answer when a list was shown (the result's ``answer``): code writes this
# one line and ends the turn, since the model has no rows to go on in that turn, unless
# the model's next reply asks for a tool (the rest of the request) or says more in words
# (`engine._shown_after_step`).
LISTED_LATEST = "Here are your {count} latest emails."
LISTED_LATEST_ONE = "Here is your latest email."
LISTED = "{count} {what} are on the screen."
LISTED_ONE = "1 email {what} is on the screen."
# After the listing of the newest or the unread emails: what it does not show, so that
# "no newsletters" is never read from it.
NO_PROMOTIONS = " Not in this list: what is under Promotions, adverts and newsletters."
UNDER_PROMOTIONS = "under Promotions"
# The owner, and the start of a conversation of only the owner's messages, on Mail's
# row (`_people`), as Gmail's list writes them: "Mark Davies, me"; "To: Sarah Baker".
ME = "me"
SENT_TO = "To: "

FIND_DESCRIPTION = (
    "Find or list the user's emails, newest first: the newest ones, the unread ones, "
    "emails from a person or a company, emails about a topic, emails with one of the "
    "user's labels or starred, or what someone wrote to the user (\"what did Mark say "
    'about..."). Codes, receipts, bookings and confirmations arrive by email: look for '
    "them here. With nothing filled in it gives the newest emails, read and unread. "
    "Fill in only what the user asked for. It shows the emails to the user on the "
    "screen as a numbered list, and gives you each email's number, sender, subject and "
    "date. Without words or a sender, adverts are left out unless include_promotions "
    "is true."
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
            "enum": ["all", "unread", "read", "starred", "promotions"],
            "description": "all = read and unread together (the default); unread = "
            "only the unread ones; read = only the ones already read; starred = only "
            "the starred ones; promotions = only adverts and newsletters.",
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
            "enum": ["all", "unread", "read", "starred", "promotions"],
            "description": "all (the default), unread, read or starred emails only, or "
            "promotions: adverts and newsletters.",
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

NUMBERS_MOST = 10
# How long the emails a request's check found are kept for its card (the yes changes
# the card's own emails, `_asked`).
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
# The scopes Google accepts for sending a message (its tool page for `send_message`,
# and Gmail's scope list): the person's send by hand (`mail_view._send`) is refused
# before the call without one, as a change is.
SEND_SCOPES = frozenset(
    {
        "https://mail.google.com/",
        f"{_AUTH}gmail.modify",
        f"{_AUTH}gmail.compose",
        f"{_AUTH}gmail.send",
    }
)
# The scopes Google accepts for reading a conversation's messages.
READ_SCOPES = frozenset(
    {
        "https://mail.google.com/",
        f"{_AUTH}gmail.modify",
        f"{_AUTH}gmail.readonly",
    }
)
# What a sign-in lets Splash do in Gmail, in the person's words: what it can not do
# without it ("can't send email yet"), what the button asks for ("Allow sending"), and
# the scopes that permit it (any one is enough). Settings says which of these the kept
# sign-in lacks of what this copy's connections settings ask for (`lacking`).
ABILITIES = (
    ("send email", "sending", SEND_SCOPES),
    ("change labels", "changing labels", CHANGE_SCOPES | CREATE_SCOPES),
    ("read mail", "reading mail", READ_SCOPES),
)
# A scope asked for that none of `ABILITIES` names.
MORE = ("use everything it's set up for", "more access")


def lacking(asked: Sequence[str], granted: frozenset[str]) -> list[tuple[str, str]]:
    """What the sign-in that grants `granted` can not do, of what the scopes `asked`
    for would permit, as `ABILITIES`' words (in their order), `MORE` last for a scope
    asked for that none of them names and that is not granted."""
    wanted = set(asked)
    found = [
        (cannot, allow)
        for cannot, allow, scopes in ABILITIES
        if wanted & scopes and not granted & scopes
    ]
    named = frozenset().union(*(scopes for _, _, scopes in ABILITIES))
    if wanted - granted - named:
        found.append(MORE)
    return found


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
    # How the line the turn records after the user's yes says it (`_answer`);
    # `{label}`: the label's name.
    answer: str
    fits: str  # Google's search words for the emails it changes; `{label}`: its word


ACTIONS = {
    "read": _Action("remove", "UNREAD", "Marked read", "Marked as read", "is:unread"),
    "unread": _Action("add", "UNREAD", "Marked unread", "Marked as unread", "is:read"),
    "star": _Action("add", "STARRED", "Starred", "Starred", "-is:starred"),
    "unstar": _Action("remove", "STARRED", "Unstarred", "Unstarred", "is:starred"),
    "archive": _Action("remove", "INBOX", "Archived", "Archived", "in:inbox"),
    "inbox": _Action(
        "add",
        "INBOX",
        "Moved back to the inbox",
        "Moved back to the inbox",
        "-in:inbox",
    ),
    "label": _Action("add", None, "Labelled", "Labelled {label}", "-label:{label}"),
    "unlabel": _Action(
        "remove",
        None,
        "Removed the label",
        "Removed the label {label}",
        "label:{label}",
    ),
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
    `CALLS`, through one door (`mail_copy.Door`), which the copy of the mailbox reads
    by too (`mail_copy.door`)."""
    entries = {entry.name: entry for entry in server.definition.entries}
    door = mail_copy.Door(
        mailbox=_mailbox(server),
        server=server.name,
        lists={
            tab: _Ask.of(**arguments).query()
            for tab, (_, arguments) in mail_view.TABS.items()
        },
        fetch=lambda name, arguments: hub.fetch(server.name, entries[name], arguments),
        sign_in=lambda: _sign_in(server),
        granted=lambda: hub.granted(server.name),
        confirms=lambda name: hub.confirms(server.name, entries[name]),
        stopped_confirming=lambda name: hub.stopped_confirming(
            server.name, entries[name]
        ),
    )
    gmail = _Gmail(door)
    marks = _Marks(door, hub)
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


def _mailbox(server: "Server") -> str:
    """The mailbox `server` reaches, as the copy names it: the same for every door to
    it (its name and its address, or the command that serves it), unreadable."""
    where = server.url or " ".join((server.command or "", *server.args))
    return hashlib.sha256(f"{server.name}\n{where}".encode()).hexdigest()[:16]


def _sign_in(server: "Server") -> str | None:
    """The mark of the sign-in the mailbox is read under now (`mail_copy.Door`): ""
    for a server that needs no sign-in; for one that does, a digest of the kept
    client and its refresh token (the access token when it has none), which a new
    sign-in, of this account or another, changes; None when none is kept. Which
    account it is is not known without a call to Google, so a new sign-in is taken
    for another account. A Keychain that can not be read counts as none (logged)."""
    if not server.sign_in_scopes:
        return ""
    try:
        kept = keychain.read(server.name)
    except KeychainProblem as problem:
        log.warning("the sign-in of %s could not be read: %s", server.name, problem)
        return None
    if kept is None or kept.tokens is None:
        return None
    secret = kept.tokens.refresh_token or kept.tokens.access_token
    said = f"{kept.client.client_id}\n{secret}".encode()
    return hashlib.sha256(said).hexdigest()[:16]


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
    """What `find_emails` was asked, its arguments made plain; for `mark_emails`'
    description, also how many of the matches (`count`, newest first)."""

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
    adverts: bool = False  # only what Gmail files under Promotions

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
        days = _whole(newer_than_days, "days")
        which = (_text(which) or "all").lower()
        if which not in ("all", "unread", "read", "starred", "promotions"):
            raise Failure("Only unread, starred or promotions can be asked for.")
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
            count=1 if number is None else min(max(number, 1), COUNT_MOST),
            promotions=_yes(include_promotions, "include_promotions"),
            label=named,
            starred=starred,
            adverts=which == "promotions",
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
        """The newest emails and the unread ones leave adverts out. What is looked for
        by its words or its sender is looked for everywhere, as Gmail's search does: a
        newsletter is filed among the adverts."""
        return not (self.promotions or self.adverts or self.filed or self.filtered)

    @property
    def plain(self) -> bool:
        """Nothing at all was filled in that narrows the newest emails."""
        return not (
            self.filtered
            or self.filed
            or self.adverts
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
        if self.adverts:
            return f"{self.filters()} category:promotions"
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
        if self.adverts:
            parts.append(UNDER_PROMOTIONS)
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
        if self.adverts:
            parts.append(UNDER_PROMOTIONS)
        if self.days is not None:
            parts.append(
                "from today" if self.days == 1 else f"from the last {self.days} days"
            )
        return " ".join(parts)

    def listed_as(self) -> str:
        """The list's label (`app_view.What.label`), as Mail's tabs are named: "newest
        emails", "emails from Northwind Books", "unread emails from Amazon from the
        last 7 days"."""
        if self.plain:
            return mail_view.LABELS["all"]
        kinds = (("unread", self.unread), ("read", self.read))
        before = [word for word, on in (*kinds, ("starred", self.starred)) if on]
        after = []
        if self.label is not None:
            after.append(f'labelled "{self.label}"')
        if self.sender is not None:
            after.append(f"from {self.sender}")
        if self.words is not None:
            after.append(f'with "{self.words}"')
        if self.attachment:
            after.append("with an attachment")
        if self.adverts:
            after.append(UNDER_PROMOTIONS)
        if self.days is not None:
            after.append(
                "from today" if self.days == 1 else f"from the last {self.days} days"
            )
        return " ".join([*before, "emails", *after])


# ---------- the tools ----------


@dataclass(frozen=True)
class _Gmail:
    door: mail_copy.Door

    def find(self, **arguments: Any) -> ToolResult:
        """Show the first `mail_view.BATCH` emails of what was asked as a list: a tab's
        list from the copy when it holds that list (`_tab`), else Gmail's search, its
        emails added to the copy. The model is told only how many emails were shown,
        that Promotions are not among them, and what Google held back. Its result
        carries the list shown
        (``data["shown"]``); with nothing held back, also the turn's one-line answer
        (``data["answer"]``, `_listed`). A search that found nothing
        shows its list empty: the model is told what was asked, and the adverts left
        out."""
        ask = _Ask.of(**arguments)
        tab = _tab(self.door, ask)
        found: list[dict] = []
        held: list[str] = []
        kept = 0
        if tab is not None:
            found, kept = mail_copy.listed(self.door, tab, None, mail_view.BATCH)
        if not kept:
            page = mail_copy.search(self.door, ask.query(), mail_view.BATCH, None)
            if isinstance(page, ToolResult):
                return page
            found = mail_copy.threads(page)
            held = _withheld(page, self.door.server)
        shown = {
            "app": mail_view.APP.name,
            "what": app_view.What(
                tab,
                None,
                mail_view.LABELS[tab] if tab is not None else ask.listed_as(),
            ),
            "rows": [
                (app_view.Ref(mail_view.KIND, str(t["id"])), n)
                for n, t in enumerate(found, start=1)
            ],
            "open": None,
        }
        if found:
            said = mail_view.APP.shown(len(found), ask.what())
            if ask.hides_adverts:
                said += NO_PROMOTIONS
            if held:
                return ToolResult("\n".join([said, *held]), data={"shown": shown})
            answer = _listed(ask, len(found))
            return ToolResult(said, data={"answer": answer, "shown": shown})
        if held:  # all of it held back: not "no emails", which would contradict it
            return ToolResult("\n".join(held), data={"shown": shown})
        missing = self._missing(ask.label) if ask.label is not None else None
        if missing is not None:
            return ToolResult(missing, data={"shown": shown})
        adverts = self._adverts(ask) if ask.hides_adverts else None
        return ToolResult(_nothing(ask, adverts), data={"shown": shown})

    def read(self, number: Any = None, find: Any = None) -> ToolResult:
        """Open the email numbered `number` on the list its reply was written from
        (`_numbered`) and give its text (focused on `find` when it is too long): the
        copy's, or Gmail's, then kept (`mail_copy.fetched`), after the number the chat
        gives it as a source (`tool.number`; none outside a turn). Its result carries
        the email opened beside the list it was opened from (``data["shown"]``,
        `_opened_from`) and the source the answer can cite. An email no longer in Gmail
        is named by its number."""
        n = _whole(number, "number")
        if n is None:
            raise Failure("Say which email: its number in the list on the screen.")
        ref = _numbered(n)
        content = mail_copy.fetched(self.door, ref.id)
        if isinstance(content, ToolResult):
            if mail_copy.NOT_FOUND in content:
                return ToolResult(
                    f"Email {n} is no longer in Gmail: it could not be opened.",
                    failed=True,
                )
            return content
        text = _conversation_text(content, RESULT_CHARS, _text(find), self.door.server)
        data: dict = {"shown": _opened_from(ref)}
        evidence = _evidence(ref, content, text)
        if evidence:
            data["evidence"] = evidence
            cited = tool.number(evidence[0].id)
            if cited is not None:
                text = f"[S{cited}] {text}"
        return ToolResult(text, data=data)

    def _adverts(self, ask: _Ask) -> int | None:
        """How many adverts match what was asked (`ADVERTS_MOST` at most), or None when
        they could not be counted."""
        counted = self.door.call(
            "search_threads",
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
        listed = self.door.call("list_labels", {})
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


def _numbered(n: int) -> app_view.Ref:
    """The email the number `n` names on the list the reply of the request being run
    was written from (`agent.snapshot.number`): a `Failure` the model reads when it
    names none."""
    from assistant.agent import snapshot  # it reads the apps: not at import

    return snapshot.number(n, mail_view.KIND)


def _asked() -> tuple[app_view.Ref, ...] | None:
    """The emails the question asked about the request being run named, which a yes
    to it changes (`agent.snapshot.asked`); None before any question."""
    from assistant.agent import snapshot  # it reads the apps: not at import

    return snapshot.asked()


def _opened_from(ref: app_view.Ref) -> dict:
    """What `read_email` showed (``data["shown"]``): the email `ref` open, beside the
    list of emails it was opened from: the one on the screen its reply was written from
    (`agent.snapshot.seen`), else the one in view that holds it
    (`agent.snapshot.numbered_list`)."""
    from assistant.agent import snapshot  # it reads the apps: not at import

    behind = snapshot.seen()
    if behind is None or behind.app != mail_view.APP.name:
        behind = snapshot.numbered_list(mail_view.KIND)
        if behind is None or ref not in [row for row, _ in behind.rows]:
            return {"app": mail_view.APP.name, "what": None, "rows": [], "open": ref}
    return {
        "app": mail_view.APP.name,
        "what": behind.what,
        "rows": list(behind.rows),
        "open": ref,
    }


def search_words(words: str) -> str:
    """Google's search words for the person's own words, as `find_emails` writes them
    for its `words` (adverts left out)."""
    return _Ask.of(words=words).query()


def _tab(door: mail_copy.Door, ask: _Ask) -> str | None:
    """The tab (a list the copy keeps, `mail_copy.LISTS`) whose list is what `ask`
    asks for, how many aside, or None: "unread from Amazon" is no tab."""
    return next(
        (tab for tab, query in door.lists.items() if query == ask.query()), None
    )


def _newest(conversation: dict) -> dict:
    """A conversation's newest message, as a search or an opening gives it."""
    messages = [m for m in conversation.get("messages") or [] if isinstance(m, dict)]
    return messages[-1] if messages else {}


def item(summary: dict) -> app_view.Item:
    """A conversation as Mail's list shows it, from its summary (as a search gives it:
    its newest message and how many it has; as the copy gives it, also the earlier
    ones when it holds its text, and the synced lists that hold it, `mail_copy.listed`):
    its ref, the row the page draws (``sender``, the people of the messages it holds,
    `_people`; ``subject`` and ``when`` of its newest message; ``count``, its messages;
    ``unread`` and ``starred`` when any message it holds is, or the copy's Unread or
    Starred list holds it), and its row as the model reads it, without a number, from
    its newest message alone ("Mark Davies | Re: Hike | today 09:27 | unread")."""
    messages = [m for m in summary.get("messages") or [] if isinstance(m, dict)]
    newest = _newest(summary)
    labels = [m.get("labelIds") or [] for m in messages]
    lists = summary.get("lists") or []
    count = summary.get("messageCount")
    fields = {
        "sender": _people(messages),
        "subject": _subject(newest),
        "when": _page_when(newest),
        "count": count if isinstance(count, int) else len(messages),
        "unread": "unread" in lists or any("UNREAD" in one for one in labels),
        "starred": "starred" in lists or any("STARRED" in one for one in labels),
    }
    parts = [_sender(newest), fields["subject"]]
    said = _when(newest)
    if said:
        parts.append(said)
    newest_labels = newest.get("labelIds") or []
    if "UNREAD" in newest_labels:
        parts.append("unread")
    if "STARRED" in newest_labels:
        parts.append("starred")
    ref = app_view.Ref(mail_view.KIND, str(summary.get("id", "")))
    return app_view.Item(ref, fields, " | ".join(parts))


def opened(conversation: dict, server: str) -> dict:
    """A conversation as the open email shows it (``{"ref", "subject", "messages":
    [{"who", "when", "text", "unread"}]}``: newest first, each message's sender, date,
    cleaned text, for the page to show as plain text, and whether it is unread), and
    its text as the model reads it (``"text"``, as `read_email` gives it: oldest first,
    others' words line-quoted; `server` names the server in what Google held
    back)."""
    raw = [m for m in conversation.get("messages") or [] if isinstance(m, dict)]
    several = len(raw) > 1
    return {
        "ref": app_view.Ref(mail_view.KIND, str(conversation.get("id", ""))).page(),
        "subject": _subject(raw[0]) if raw else "(no subject)",
        "messages": [
            {
                "who": _sender(message),
                "when": _page_when(message, at=True),
                "text": clean(
                    str(message.get("plaintextBody") or ""), in_conversation=several
                ),
                "unread": "UNREAD" in (message.get("labelIds") or []),
            }
            for message in reversed(raw)
        ],
        "text": _conversation_text(conversation, RESULT_CHARS, None, server),
    }


def _listed(ask: _Ask, count: int) -> str:
    """The one line that answers a turn which showed `count` emails (`LISTED_*`)."""
    if ask.plain:
        if count == 1:
            return LISTED_LATEST_ONE
        return LISTED_LATEST.format(count=count)
    if count == 1:
        return LISTED_ONE.format(what=ask.what())
    return LISTED.format(count=mail_view.APP.count(count), what=ask.what())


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
        return "Unread is no label: ask for only the unread emails."
    if plain == "inbox":
        return "The inbox is no label: it is what is looked through without one."
    return (
        f"\"{name}\" is one of Gmail's own labels. label is one of the user's own "
        'labels, or "starred".'
    )


@dataclass(frozen=True)
class _Email:
    """One email a request changes: its conversation's id, sender and subject, and its
    number on the list the reply was written from (None: found by a description)."""

    id: str
    sender: str
    subject: str
    n: int | None

    @classmethod
    def of(cls, thread_id: str, content: dict, n: int | None) -> "_Email":
        """From a conversation as a search or an opening gives it: its newest
        message."""
        newest = _newest(content)
        return cls(thread_id, _sender(newest), _subject(newest), n)

    def named(self) -> str:
        """The email as a result names it: its sender and subject, and its number when
        it has one."""
        said = f"{self.sender}: {self.subject}"
        return f"{said} (email {self.n})" if self.n is not None else said


@dataclass(frozen=True)
class _Found:
    """The emails a request changes, and whether it asked for more than these, the
    newest of them."""

    emails: tuple[_Email, ...]
    more: bool = False


@dataclass(frozen=True)
class _Mark:
    """What `mark_emails` was asked, its arguments made plain: the emails by the ids
    the numbers name on the list its reply was written from (`_numbered`), with those
    numbers (`numbers`, one per id), or by a description (`about`: searched as
    `find_emails` searches, adverts included, `about.count` of the matches, newest
    first, `query`)."""

    action: str
    label: str | None  # the label's name, for label and unlabel
    ids: tuple[str, ...]
    about: _Ask | None
    numbers: tuple[int, ...] = ()  # one per id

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
                f"At most {NUMBERS_MOST} emails can be changed at a time; these are "
                f"{len(picked)}. Nothing was changed."
            )
        if picked:  # the numbers win: the description is not read
            ids = []
            for n in picked:
                try:
                    ids.append(_numbered(n).id)
                except Failure as exc:
                    raise Failure(f"{exc} Nothing was changed.") from None
            return cls(chosen, name, tuple(ids), None, picked)
        described = (sender, words, which, newer_than_days)
        if all(_text(value) is None for value in described):
            raise Failure(
                "Say which emails to change: their numbers in the list on the screen, "
                "who sent them, words they contain, or only the unread or starred "
                "ones. Nothing was changed."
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
    def several(self) -> bool:
        """It asks for every email described, as many as one card shows."""
        return self.about is not None and self.about.count > 1

    def query(self) -> str:
        """The search for the emails described. Of several, only those the action
        changes: one that is read already is not marked read, and the same request
        asked again finds the next ones."""
        assert self.about is not None
        asked = self.about.query()
        fits = ACTIONS[self.action].fits.format(label=_label_word(self.label or ""))
        return f"{asked} {fits}" if self.several and fits not in asked else asked

    @property
    def key(self) -> str:
        """The same for every request about the same emails, in any wording."""
        about = None if self.about is None else [self.query(), self.about.count]
        return json.dumps([self.action, self.label, self.ids, about])


def _kept_for(mark: _Mark) -> str:
    """What the emails a request's check found are kept under: the request being run
    (`agent.snapshot.running`) and what it asks, so a later request, however alike,
    looks again."""
    from assistant.agent import snapshot  # it reads the apps: not at import

    return json.dumps([snapshot.running(), mark.key])


def _not_the_users(action: str, name: str) -> str:
    """The refusal of one of Gmail's own labels, with the action to use instead."""
    said = f"\"{name}\" is one of Gmail's own labels, not one of the user's."
    instead = INSTEAD.get((action, _plain(name)))
    if instead is not None:
        return f'{said} Use the action "{instead}" instead.'
    return f'{said} The action "{action}" does not work on it. Nothing was changed.'


class _Kept:
    """Values kept by key, each for `seconds`: the emails a request's check found
    (so its card names those without looking again). A failed look-up is not kept."""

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
    door: mail_copy.Door
    hub: "Hub"
    asked: _Kept = field(default_factory=lambda: _Kept(lambda: ASKED_SECONDS))

    def check(self, **arguments: Any) -> None:
        """Raise `Failure` when the request can not be carried out: its arguments,
        the permission of the kept sign-in, the label it names, and, before its
        question, the emails it is about (found once, and kept for the card). After
        the question (`_asked`) they are its emails: nothing is looked for again.
        Sends nothing."""
        mark = _Mark.of(**arguments)
        self._permitted(CHANGE_SCOPES)
        if mark.label is not None:
            labels = self._labels(mark)
            if _named(labels, mark.label) is None:
                if mark.action == "unlabel":
                    raise Failure(_no_label(labels, mark.label))
                self._permitted(CREATE_SCOPES)
        key = _kept_for(mark)
        if _asked() is None and self.asked.get(key) is None:
            self.asked.keep(key, self._found(mark))

    def card(self, arguments: dict) -> Card:
        """The question before any change: two rows per email, `Email` (its number on
        the list, when it has one, and its subject) and `From`; its `refs` are the
        emails the yes changes."""
        mark = _Mark.of(**arguments)
        found = self.asked.get(_kept_for(mark))
        if found is None:
            found = self._found(mark)
            self.asked.keep(_kept_for(mark), found)
        rows: list[Row] = []
        for email in found.emails:
            shown = email.subject if email.n is None else f"{email.n} · {email.subject}"
            rows += [Row("Email", shown), Row("From", email.sender)]
        refs = tuple(app_view.Ref(mail_view.KIND, email.id) for email in found.emails)
        one = len(found.emails) == 1
        emails = "this email" if one else f"{len(found.emails)} emails"
        more = f"More match: these are the newest {len(found.emails)}."
        notes = [more] if found.more else []
        if mark.action in PLAIN_CARDS:
            title, action, done, not_done = PLAIN_CARDS[mark.action]
            return Card(
                kind="email",
                title=title.format(emails=emails),
                action=action,
                rows=tuple(rows),
                note=_note(notes),
                done=done,
                not_done=not_done,
                failed="Couldn't change it" if one else "Couldn't change them",
                refs=refs,
            )
        if mark.action == "archive":
            notes.append(
                'It leaves the inbox and stays in All Mail. "Move it back to the '
                'inbox" undoes it.'
                if one
                else 'They leave the inbox and stay in All Mail. "Move them back '
                'to the inbox" undoes it.'
            )
            return Card(
                kind="email",
                title=f"Archive {emails}?",
                action="Archive",
                rows=tuple(rows),
                note=_note(notes),
                done="Archived",
                not_done="Not archived",
                failed="Couldn't archive",
                refs=refs,
            )
        named = str(mark.label)  # label and unlabel always name one
        label = _named(self._labels(mark), named)
        name = named if label is None else str(label.get("name") or named)
        if mark.action == "label":
            if label is None:
                notes.append(f'"{name}" is a new label.')
            return Card(
                kind="email",
                title=f'Label {emails} "{name}"?',
                action="Label",
                rows=tuple(rows),
                note=_note(notes),
                done="Labelled",
                not_done="Not labelled",
                failed="Couldn't label",
                refs=refs,
            )
        return Card(
            kind="email",
            title=f'Remove the label "{name}" from {emails}?',
            action="Remove label",
            rows=tuple(rows),
            note=_note(notes),
            done="Label removed",
            not_done="Label kept",
            failed="Couldn't remove the label",
            refs=refs,
        )

    def run(self, **arguments: Any) -> ToolResult:
        """One change per conversation, in order. The result names each email
        changed and each not changed. After the user's yes it changes exactly the
        emails the question named (`_asked`: its card's refs), each found by its id,
        never by its description again; one Gmail no longer has is said so. Run with
        no question asked, it changes the emails the request names now."""
        mark = _Mark.of(**arguments)
        refs = _asked()
        found = self.asked.get(_kept_for(mark))  # gone after a restart
        if refs is None:
            return self._change(mark, found or self._found(mark))
        if not refs:
            return ToolResult(
                "The question named no emails. Nothing was changed; ask the user "
                "again.",
                failed=True,
            )
        numbered = dict(zip(mark.ids, mark.numbers, strict=True))
        emails: list[_Email] = []
        gone: list[str] = []
        for ref in refs:
            email = self._asked_email(ref.id, numbered.get(ref.id))
            if email is None:
                n = numbered.get(ref.id)
                said = (
                    f"email {n}"
                    if n is not None
                    else "an email the user was asked about"
                )
                gone.append(f"Not changed: {said} (it is no longer in Gmail).")
            else:
                emails.append(email)
        if not emails:
            return ToolResult("\n".join(gone), failed=True)
        more = found is not None and found.more
        result = self._change(mark, _Found(tuple(emails), more))
        if not gone:
            return result
        text = "\n".join([str(result), *gone])
        data = {k: v for k, v in (result.data or {}).items() if k != "answer"}
        return ToolResult(text, data or None, failed=True)

    def _change(self, mark: _Mark, found: _Found) -> ToolResult:
        """Make the change on each of `found`, and in the copy of the mailbox at once
        (`mail_copy.changed`). The result carries the emails changed
        (``data["changed"]``) and, when every one was, the line the turn records
        (``data["answer"]``, `_answer`)."""
        what = ACTIONS[mark.action]
        done, made, name = what.done, None, None
        label_id = what.label
        if mark.label is not None:
            labels = self._labels(mark)
            label = _named(labels, mark.label)
            if label is None and mark.action == "unlabel":
                return ToolResult(_no_label(labels, mark.label), failed=True)
            if label is None:
                made = self.door.call("create_label", {"displayName": mark.label})
                if isinstance(made, ToolResult):
                    said = (
                        f'The label "{mark.label}" could not be made: {made} Nothing '
                        "was changed."
                    )
                    return ToolResult(said, failed=True)
                label = made
            label_id = str(label.get("labelId") or "")
            name = str(label.get("name") or mark.label)
            if not label_id:
                said = f'Gmail gave no id for the label "{name}". Nothing was changed.'
                return ToolResult(said, failed=True)
            done = f'{done} "{name}"' + (" (a new label)" if made is not None else "")
        entry = "label_thread" if what.call == "add" else "unlabel_thread"
        lines: list[str] = []
        changed: list[_Email] = []
        for email in found.emails:
            answer = self.door.call(
                entry, {"threadId": email.id, "labelIds": [label_id]}
            )
            if not isinstance(answer, ToolResult):
                changed.append(email)
            elif mail_copy.NOT_FOUND in answer:
                lines.append(
                    f"Not changed: {email.named()} (it is no longer in Gmail)."
                )
            elif LABEL_NOT_FOUND in answer:
                lines.append(
                    f"Not changed: {email.named()} (the label is not in Gmail any "
                    "more)."
                )
            else:  # the hub's sentence, which says whether it may have run
                lines.append(f"{email.named()}: {answer}")
        on, off = (str(label_id), "") if what.call == "add" else ("", str(label_id))
        mail_copy.changed(self.door, [e.id for e in changed], on=on, off=off)
        head: list[str] = []
        if changed:
            many = mail_view.APP.count(len(changed))
            head = [f"{done}: {many}:", *(f"- {e.named()}" for e in changed)]
            if found.more:
                head.append(
                    "More emails match. The same request changes the next ones."
                )
        elif made is not None:
            head = [f'The new label "{mark.label}" was made.']
        # failed: an email that was not changed, or none at all
        failed = bool(lines) or not changed
        data: dict = {}
        if changed:
            data["changed"] = [app_view.Ref(mail_view.KIND, e.id) for e in changed]
        if not failed:
            said = _answer(what.answer.format(label=name), changed)
            data["answer"] = f"{said} More are left." if found.more else said
        return ToolResult("\n".join(head + lines), data or None, failed=failed)

    def _found(self, mark: _Mark) -> _Found:
        """The emails `mark` is about. By their ids: each from the copy, else opened
        (`_email`). By description: searched, newest first, the emails found added
        to the copy; `Failure` when none match."""
        if mark.about is None:
            emails = [
                self._email(i, n) for i, n in zip(mark.ids, mark.numbers, strict=True)
            ]
            return _Found(tuple(emails))
        about = mark.about
        listed = mail_copy.search(self.door, mark.query(), about.count, None)
        if isinstance(listed, ToolResult):
            raise Failure(str(listed))
        threads = mail_copy.threads(listed)
        if not threads:
            asked = about.said() or "the newest emails in the inbox"
            left = " that this would change" if mark.several else ""
            raise Failure(f"No emails matched ({asked}){left}. Nothing was changed.")
        emails = tuple(_Email.of(str(t["id"]), t, None) for t in threads)
        more = mark.several and mail_copy.token(listed) is not None
        return _Found(emails, more)

    def _permitted(self, scopes: frozenset[str]) -> None:
        """Raise `Failure` when the kept sign-in grants none of `scopes`: a change
        sent without the permission makes Google ask for a stronger sign-in, which
        the app can not give, and the connection find and read use would drop."""
        try:
            granted = self.hub.granted(self.door.server)
        except KeychainProblem as exc:
            raise Failure(
                f"The {self.door.server} sign-in could not be read ({exc}). Nothing "
                "was changed."
            ) from None
        if granted is not None and not granted & scopes:
            raise Failure(
                "Changing emails needs a wider Gmail sign-in. Tell the user to sign "
                "in under Connections in Settings. Nothing was changed."
            )

    def _email(self, thread_id: str, n: int) -> _Email:
        """The email number `n`, conversation `thread_id` (`_asked_email`); `Failure`
        when Gmail no longer has it, named by its number."""
        email = self._asked_email(thread_id, n)
        if email is None:
            raise Failure(f"Email {n} is no longer in Gmail. Nothing was changed.")
        return email

    def _asked_email(self, thread_id: str, n: int | None) -> _Email | None:
        """The email of the conversation `thread_id` (number `n` on the list, or
        None): its sender and subject from the copy, else from Gmail
        (`mail_copy.fetched`, then kept); None when Gmail no longer has it. `Failure`
        when it can not be opened, or when Google holds its messages back (it could
        not be named)."""
        found: dict | ToolResult | None = mail_copy.summaries(
            self.door, [thread_id]
        ).get(thread_id)
        if found is None:
            found = mail_copy.fetched(self.door, thread_id)
        if isinstance(found, ToolResult):
            if mail_copy.NOT_FOUND in found:
                return None
            raise Failure(str(found))
        if not found.get("messages"):
            raise Failure(
                "Google holds one of these emails back until the user allows this "
                "assistant to read it, so it can not be named. Tell the user to run "
                f'"connections allow {self.door.server}" in the terminal. Nothing was '
                "changed."
            )
        return _Email.of(thread_id, found, n)

    def _labels(self, mark: _Mark) -> list[dict]:
        """The mailbox's labels. Raises `Failure` when they can not be listed, or when
        the label `mark` names is one of Gmail's own (a label not of type USER)."""
        listed = self.door.call("list_labels", {})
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


def _note(said: list[str]) -> str | None:
    """A card's note of these sentences, or none."""
    return " ".join(said) or None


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
    return f" {many} not shown."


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
    return mail_copy.display_name(message, str(message.get("sender") or ""))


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


def _people(messages: list[dict]) -> str:
    """Who a conversation's row names, as Gmail's list does, from `messages` (oldest
    first): the other people who wrote them, in the order they first wrote, each by
    name else address (`_sender`), then `ME` when the owner (`security.OWNER`) wrote
    any; when the owner wrote them all, the people they were sent to (to and cc, the
    owner left out) after `SENT_TO`, or `ME` when they name none."""
    if not messages:
        return _sender({})
    owner = security.OWNER.lower()
    others: dict[str, str] = {}
    mine = False
    for message in messages:
        address = str(message.get("sender") or "").lower()
        if address == owner:
            mine = True
        elif address not in others:
            others[address] = _sender(message)
    if others:
        return ", ".join([*others.values(), *([ME] if mine else [])])
    sent_to: dict[str, str] = {}
    for message in messages:
        for kind in ("toRecipients", "ccRecipients"):
            for recipient in map(str, message.get(kind) or []):
                if recipient.lower() not in (owner, *sent_to):
                    named = mail_copy.display_name(message, recipient) or recipient
                    sent_to[recipient.lower()] = named
    return SENT_TO + ", ".join(sent_to.values()) if sent_to else ME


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
    """The line the turn records once the user said yes to a change (`said`: the
    action's words, `_Action.answer`): each email by its number on the list, never by
    its subject (someone else's words, and this line is Splash's own); how many emails
    when one of them has no number (it was found by a description)."""
    numbers = [email.n for email in changed]
    if any(n is None for n in numbers):
        return f"{said}: {mail_view.APP.count(len(changed))}."
    if len(numbers) == 1:
        return f"{said}: email {numbers[0]}."
    listed = ", ".join(str(n) for n in numbers[:-1])
    return f"{said}: emails {listed} and {numbers[-1]}."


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
    return app_view.one_line(f"Attachments: {', '.join(named)}")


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
    head = app_view.one_line(" | ".join(parts))
    return _Message(head, body, _attachments(message))


def _written(title: str, messages: list[_Message], bodies: list[str]) -> str:
    blocks = [title]
    for message, body in zip(messages, bodies, strict=True):
        lines = [message.head]
        if body:
            lines.append(app_view.quoted(body))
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


def _evidence(ref: app_view.Ref, content: dict, text: str) -> list[Evidence]:
    """The opened conversation `ref` as a source the answer can cite: by its
    conversation id (never its address in Gmail, which names the owner), with the text
    the model read, its subject, and the sender and day of its newest message written
    by someone other than the owner (`security.OWNER`), else of its newest."""
    raw = [m for m in content.get("messages") or [] if isinstance(m, dict)]
    if not raw or not ref.id:
        return []
    owner = security.OWNER.lower()
    others = [m for m in raw if str(m.get("sender") or "").lower() != owner]
    newest = (others or raw)[-1]
    instant = _instant(newest)
    return [
        Evidence(
            id=f"mail:{ref.id}",
            text=text,
            score=1.0,
            source="mail",
            date=instant.isoformat() if instant is not None else None,
            title=_subject(raw[0]),
            sender=_sender_name(newest),
            address=str(newest.get("sender") or "") or None,
        )
    ]
