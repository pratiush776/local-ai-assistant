"""Gmail's tools for the model, made here in the door from Google's own results:
`find_emails` (a search, newest first, with the full text of the best match),
`read_email` (one conversation in full) and `mark_emails` (read or unread, starred or
not, archived or back in the inbox, or one of the user's labels added or removed, on
whole conversations).

The model reads plain lines, never Google's JSON: each email's thread id, sender, subject,
local date and preview, and a conversation's messages cleaned of what the model can not
use (long link addresses, image markers, quoted earlier messages, invisible characters),
the whole within `RESULT_CHARS`. Google's search words are written here from the
arguments, so the model never writes them.

`mark_emails` finds the emails itself from a description (sender, words, unread or
not), as `find_emails` does, so the model never copies an id it may get wrong; ids are
taken too. It asks the user first to archive and to add or remove a label (the yes
changes the emails the question named), and runs at once otherwise (`Tool.free`). Its
result names each email it changed. The only Gmail labels it ever sends are its own
(`UNREAD`, `STARRED`, `INBOX`) and the user's own labels, found by name; and it sends no
change the kept sign-in does not permit.
"""

import html
import json
import logging
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, Any
from urllib.parse import urlparse

from assistant import clock
from assistant.knowledge import rag
from assistant.knowledge.evidence import Evidence
from assistant.mcp.keychain import KeychainProblem
from assistant.tools.tool import Card, Failure, Row, Tool, ToolResult

if TYPE_CHECKING:
    from assistant.mcp.hub import Hub
    from assistant.mcp.settings import Entry, Server

log = logging.getLogger(__name__)

NAMES = ("find_emails", "read_email", "mark_emails")  # the tools made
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
ADVERTS_MOST = 50  # adverts counted at most; a full page is said as "50 or more"
LINK_MOST = 80  # a longer link address is shown as its host
OLDER_MESSAGE_CHARS = 300  # what an older message keeps when a conversation is too long
SUMMARY = "THREAD_VIEW_SUMMARY"  # each conversation with its newest message
IDS_ONLY = "THREAD_VIEW_IDS_ONLY"  # each conversation's id alone
PLAIN_TEXT = "PLAIN_TEXT"
NOT_FOUND = "Requested entity was not found."  # Google's answer for an unknown id
UNTIL_ALLOWED = "DATA_PROTECTION_POLICY"  # held back until the user allows it
LEFT_OUT = (
    "[Part of this email is not shown. Call read_email with the id and "
    '"find": what you are looking for.]'
)

FIND_DESCRIPTION = (
    "Find or list the user's emails, newest first: the newest ones, the unread ones, "
    "emails from a person or a company, emails about a topic, emails with one of the "
    "user's labels or starred, or what someone wrote to the user (\"what did Mark say "
    'about..."). Codes, receipts, bookings and confirmations arrive by email: look for '
    "them here. With nothing filled in it gives the newest emails, read and unread. "
    "Fill in only what the user asked for. Returns each email's id, sender, subject, "
    "date, labels and a preview, plus the full text of the best match. Adverts are left "
    "out unless include_promotions is true."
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
    "Open one email conversation and read its full text. Give the id from a "
    "find_emails result."
)
READ_PARAMETERS = {
    "type": "object",
    "properties": {
        "id": {
            "type": "string",
            "description": "The email's id, copied exactly from a find_emails result.",
        },
        "find": {
            "type": "string",
            "description": "What the user wants from it (a code, a date, a link): used "
            "to pick the right part of a long email.",
        },
    },
    "required": ["id"],
}
MARK_DESCRIPTION = (
    "Change emails in Gmail: mark them read or unread, star or unstar them, archive "
    "them (out of the inbox, kept in All Mail), move them back to the inbox, or add or "
    "remove one of the user's labels. Say which emails the way the user did: who sent "
    'them, words they contain ("the invoice" = words: invoice), unread or not; it '
    "finds them itself, newest first. Acts on the whole conversation and says which "
    "emails it changed."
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
        "ids": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Instead of describing them: the emails' ids from a "
            "find_emails result of this turn.",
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
IDS_MOST = 10
OPENED_SECONDS = 120.0  # how long an email opened for a question is kept
# How long the emails a question was asked about are kept for the yes (a description
# is found again then, and must find the same emails).
ASKED_SECONDS = 3600.0
LABEL_NOT_FOUND = "labelId not found"  # Google's answer for an unknown label id
USER = "USER"  # the `labelType` of a label the user made
# Gmail's own label ids besides the CATEGORY_ ones (the mailbox's label list,
# 2026-12-04): any other id on a message is one of the user's labels.
GMAIL_LABEL_IDS = frozenset(
    {
        "CHAT",
        "DRAFT",
        "IMPORTANT",
        "INBOX",
        "SENT",
        "SPAM",
        "STARRED",
        "TRASH",
        "UNREAD",
    }
)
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
    call: str  # "add" (label_thread) or "remove" (unlabel_thread)
    label: str | None  # the Gmail label it sends; None: the user's label named
    asks: bool  # the user is asked first
    done: str  # how the result says it, before the emails


ACTIONS = {
    "read": _Action("remove", "UNREAD", False, "Marked read"),
    "unread": _Action("add", "UNREAD", False, "Marked unread"),
    "star": _Action("add", "STARRED", False, "Starred"),
    "unstar": _Action("remove", "STARRED", False, "Unstarred"),
    "archive": _Action("remove", "INBOX", True, "Archived"),
    "inbox": _Action("add", "INBOX", False, "Moved back to the inbox"),
    "label": _Action("add", None, True, "Labelled"),
    "unlabel": _Action("remove", None, True, "Removed the label"),
}


def tools(server: "Server", hub: "Hub") -> tuple[Tool, ...]:
    """`find_emails`, `read_email` and `mark_emails` over the server's entries
    `CALLS`."""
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
            name="mark_emails",
            description=MARK_DESCRIPTION,
            parameters=MARK_PARAMETERS,
            run=marks.run,
            asks=True,
            free=_free,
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


# ---------- the tools ----------


@dataclass(frozen=True)
class _Gmail:
    hub: "Hub"
    server: str
    search: "Entry"
    opening: "Entry"
    labels: "Entry"

    def find(self, **arguments: Any) -> ToolResult:
        ask = _Ask.of(**arguments)
        found = self.hub.fetch(
            self.server,
            self.search,
            {"query": ask.query(), "pageSize": ask.count, "view": SUMMARY},
        )
        if isinstance(found, ToolResult):
            return found
        threads = [t for t in found.get("threads") or [] if isinstance(t, dict)]
        held = _withheld(found, self.server)
        if not threads and not held and ask.label is not None:
            missing = self._missing(ask.label)
            if missing is not None:
                return ToolResult(missing)
        adverts = self._adverts(ask) if ask.hides_adverts else None
        names = self._names(threads)
        if threads or not held:
            more = "nextPageToken" in found
            lines = _listing(ask, threads, more, adverts, names)
        else:  # all of it held back: not "no emails", which would contradict it
            lines = [_adverts_sentence(adverts).strip()] if adverts else []
        listed = "\n".join(lines + held)
        if not ask.filtered or not threads:
            return ToolResult(listed)
        opened = threads[:2] if len(threads) == 2 else threads[:1]
        titles = [f"Full text of email {n}:" for n in range(1, len(opened) + 1)]
        room = RESULT_CHARS - len(listed) - sum(len(t) + 3 for t in titles)
        share = max(room // len(opened), 0)
        parts, evidence = [listed], []
        for title, thread in zip(titles, opened, strict=True):
            content = self._open(str(thread.get("id", "")))
            if isinstance(content, ToolResult):
                reason = " ".join(str(content).split())
                number = title.removeprefix("Full text of ").removesuffix(":")
                parts.append(f"\nThe text of {number} could not be opened: {reason}")
                continue
            text = _conversation_text(content, share, ask.words, self.server)
            parts.append(f"\n{title}\n{text}")
            evidence += _evidence(content, text, thread)
        result = "\n".join(parts)
        return ToolResult(result, data={"evidence": evidence} if evidence else None)

    def read(self, id: Any, find: Any = None) -> ToolResult:
        thread_id = _thread_id(id)
        content = self._open(thread_id)
        if isinstance(content, ToolResult):
            if NOT_FOUND in content:
                return ToolResult(
                    f"No email has the id {thread_id}. Copy the id exactly from a "
                    "find_emails result.",
                    failed=True,
                )
            return content
        text = _conversation_text(content, RESULT_CHARS, _text(find), self.server)
        evidence = _evidence(content, text, {})
        return ToolResult(text, data={"evidence": evidence} if evidence else None)

    def _open(self, thread_id: str) -> dict | ToolResult:
        return self.hub.fetch(
            self.server,
            self.opening,
            {"threadId": thread_id, "messageFormat": PLAIN_TEXT},
        )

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

    def _names(self, threads: list[dict]) -> dict[str, str]:
        """The names of the user's labels the listed emails carry, by id. Google is
        asked only when one carries a label that is not Gmail's own."""
        carried = {
            label
            for thread in threads
            for message in thread.get("messages") or []
            if isinstance(message, dict)
            for label in message.get("labelIds") or []
            if _users_label(str(label))
        }
        if not carried:
            return {}
        labels = self._listed_labels() or []
        return {
            str(x["labelId"]): str(x["name"])
            for x in labels
            if x.get("labelType") == USER
            and x.get("labelId") in carried
            and x.get("name")
        }

    def _missing(self, name: str) -> str | None:
        """The sentence for a label the user does not have, or None when they have it
        (or the labels could not be listed)."""
        labels = self._listed_labels()
        if labels is None or _named(labels, name) is not None:
            return None
        return _no_label(labels, name)


def _thread_id(value: Any) -> str:
    """The id the model gave, its surrounding spaces and a leading "id " forgiven."""
    said = str(value).strip()
    if said[:3].lower() == "id ":
        said = said[3:].strip()
    if not said:
        raise Failure("read_email needs the id of an email from a find_emails result.")
    return said


# ---------- marking ----------


def _action(value: Any) -> str | None:
    """The action asked for, stripped and in lower case; None when it is none of
    `ACTIONS`."""
    if not isinstance(value, str):
        return None
    said = value.strip().lower()
    return said if said in ACTIONS else None


def _free(arguments: dict) -> bool:
    """A request of `mark_emails` that runs without asking: its action is one that
    does not ask. Anything that can not be read asks."""
    action = _action(arguments.get("action"))
    return action is not None and not ACTIONS[action].asks


def _ids(value: Any) -> tuple[str, ...]:
    """The ids the model gave: a list, one id, or ids separated by commas or spaces;
    a leading "id " forgiven, each id once, in order."""
    given = value if isinstance(value, list) else [value]
    found: list[str] = []
    for item in given:
        if item is None:
            continue
        for word in re.split(r"[,\s]+", str(item)):
            if word and word.lower() != "id" and word not in found:
                found.append(word)
    return tuple(found)


def _reserved(name: str) -> bool:
    """Whether `name` is one of Gmail's own labels (`RESERVED`)."""
    plain = _plain(name)
    return plain in RESERVED or plain.startswith("category")


def _plain(name: str) -> str:
    return name.lower().replace(" ", "").replace("_", "")


def _users_label(label_id: str) -> bool:
    """Whether a label id on a message is one of the user's labels, not Gmail's own."""
    return label_id not in GMAIL_LABEL_IDS and not label_id.startswith("CATEGORY_")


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


class _Unknown(Failure):
    """No email has the id."""


class _HeldBack(Failure):
    """Google holds the conversation's messages back until the user allows it."""


HELD_BACK = "(held back by Google until the user allows it)"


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

    def line(self) -> str:
        return f"- {self.sender}: {self.subject} (id {self.id})"


@dataclass(frozen=True)
class _Found:
    """The emails a request changes, and whether more matched its description."""

    emails: tuple[_Email, ...]
    more: bool = False


@dataclass(frozen=True)
class _Mark:
    """What `mark_emails` was asked, its arguments made plain: the emails by their
    ids, or by a description (`about`: searched as `find_emails` searches, adverts
    included, `about.count` of the matches, newest first)."""

    action: str
    label: str | None  # the label's name, for label and unlabel
    ids: tuple[str, ...]
    about: _Ask | None

    @classmethod
    def of(
        cls,
        action: Any = None,
        label: Any = None,
        ids: Any = None,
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
        found = _ids(ids)
        if len(found) > IDS_MOST:
            raise Failure(
                f"mark_emails changes at most {IDS_MOST} emails at a time; it was "
                f"given {len(found)}."
            )
        if found:
            return cls(chosen, name, found, None)
        described = (sender, words, which, newer_than_days)
        if all(_text(value) is None for value in described):
            raise Failure(
                "Say which emails to change: who sent them (sender), words they "
                "contain (words), which (unread, read or starred), or their ids from "
                "find_emails. Nothing was changed."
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
    def asks(self) -> bool:
        return ACTIONS[self.action].asks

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
        the permission of the kept sign-in, the label it names, and, for a request
        that asks, the emails it is about (found once, and kept for the yes). Sends
        nothing."""
        mark = _Mark.of(**arguments)
        self._permitted(CHANGE_SCOPES)
        if mark.label is not None:
            labels = self._labels(mark)
            if _named(labels, mark.label) is None:
                if mark.action == "unlabel":
                    raise Failure(_no_label(labels, mark.label))
                self._permitted(CREATE_SCOPES)
        if mark.asks and self.asked.get(mark.key) is None:
            self.asked.keep(mark.key, self._found(mark, strict=True))

    def card(self, arguments: dict) -> Card:
        """The question before archiving or labelling: one row per email, its
        sender and subject."""
        mark = _Mark.of(**arguments)
        if not mark.asks:
            raise Failure(f'"{mark.action}" runs without asking.')
        found = self.asked.get(mark.key)
        if found is None:
            found = self._found(mark, strict=True)
            self.asked.keep(mark.key, found)
        rows = tuple(Row(email.sender, email.subject) for email in found.emails)
        one = len(rows) == 1
        emails = "this email" if one else f"{len(rows)} emails"
        if mark.action == "archive":
            return Card(
                kind="email",
                title=f"Archive {emails}?",
                action="Archive",
                rows=rows,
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
                rows=rows,
                note=f'"{name}" is a new label.' if label is None else None,
                done="Labelled",
                not_done="Not labelled",
                failed="Couldn't label",
            )
        return Card(
            kind="email",
            title=f'Remove the label "{name}" from {emails}?',
            action="Remove label",
            rows=rows,
            note=None,
            done="Label removed",
            not_done="Label kept",
            failed="Couldn't remove the label",
        )

    def run(self, **arguments: Any) -> ToolResult:
        """One change per conversation, in order. The result names each email
        changed and each not changed. A request that asked changes the emails it
        asked about: when its description now finds other emails, nothing is
        changed."""
        mark = _Mark.of(**arguments)
        lines: list[str] = []
        if mark.asks:
            found = self.asked.get(mark.key) or self._found(mark, strict=True)
            if mark.about is not None:
                now = self._found(mark, strict=True)
                if [e.id for e in now.emails] != [e.id for e in found.emails]:
                    return ToolResult(
                        "The emails that match are not the ones the user was asked "
                        "about any more (new mail arrived). Nothing was changed; ask "
                        "the user again.",
                        failed=True,
                    )
        else:
            found = self._found(mark, strict=False, missing=lines)
        what = ACTIONS[mark.action]
        done, made = what.done, None
        label_id = what.label
        if mark.label is not None:
            labels = self._labels(mark)
            label = _named(labels, mark.label)
            if label is None and mark.action == "unlabel":
                return ToolResult(_no_label(labels, mark.label), failed=True)
            if label is None:
                made = self.hub.fetch(
                    self.server, self.create, {"displayName": mark.label}
                )
                if isinstance(made, ToolResult):
                    return ToolResult(
                        f'The label "{mark.label}" could not be made: {made} Nothing '
                        "was changed.",
                        failed=True,
                    )
                label = made
            label_id = str(label.get("labelId") or "")
            name = str(label.get("name") or mark.label)
            if not label_id:
                return ToolResult(
                    f'Gmail gave no id for the label "{name}". Nothing was changed.',
                    failed=True,
                )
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
                lines.append(f"Not changed: id {email.id} (no email has this id).")
            elif LABEL_NOT_FOUND in answer:
                lines.append(
                    f"Not changed: id {email.id} (the label is not in Gmail any more)."
                )
            else:  # the hub's sentence, which says whether it may have run
                lines.append(f"Id {email.id}: {answer}")
        head: list[str] = []
        if changed:
            many = "1 email" if len(changed) == 1 else f"{len(changed)} emails"
            head = [f"{done}: {many}:", *(email.line() for email in changed)]
            if found.more:
                head.append(
                    "Other emails match too; only the newest "
                    f"{len(found.emails)} {'was' if len(found.emails) == 1 else 'were'}"
                    " changed."
                )
        elif made is not None:
            head = [f'The new label "{mark.label}" was made.']
        # failed: an email that was not changed, or none at all
        return ToolResult("\n".join(head + lines), failed=bool(lines) or not changed)

    def _found(
        self, mark: _Mark, *, strict: bool, missing: list[str] | None = None
    ) -> _Found:
        """The emails `mark` is about. By ids: each opened (`Failure` for one that
        can not be, when `strict`; else a line for it in `missing`). By description:
        searched, newest first; `Failure` when none match."""
        if mark.about is None:
            emails = []
            for thread_id in mark.ids:
                try:
                    emails.append(_Email.of(thread_id, self._open(thread_id)))
                except _HeldBack:
                    if strict or missing is None:
                        raise
                    # a change needs no reading: it is made, the email unnamed
                    emails.append(_Email(thread_id, HELD_BACK, "(not shown)"))
                except _Unknown:
                    if strict or missing is None:
                        raise
                    missing.append(
                        f"Not changed: id {thread_id} (no email has this id)."
                    )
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

    def _open(self, thread_id: str) -> dict:
        """The conversation's sender, subject and labels (`MINIMAL`), kept for a
        while; `Failure` when it can not be opened, or when Google holds its messages
        back (it could not be named)."""
        content = self.opened.get(thread_id)
        if content is not None:
            return content
        found = self.hub.fetch(
            self.server, self.opening, {"threadId": thread_id, "messageFormat": MINIMAL}
        )
        if isinstance(found, ToolResult):
            if NOT_FOUND in found:
                raise _Unknown(
                    f"No email has the id {thread_id}. Copy the id exactly from a "
                    "find_emails result, or describe the emails instead."
                )
            raise Failure(str(found))
        if not found.get("messages"):
            raise _HeldBack(
                f"Google holds the email {thread_id} back until the user allows this "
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


def _listing(
    ask: _Ask,
    threads: list[dict],
    more: bool,
    adverts: int | None,
    names: dict[str, str],
) -> list[str]:
    """The lines of a search's result: how many, then each email (`names`: the user's
    labels the emails carry, by id)."""
    held = _adverts_sentence(adverts)
    if not threads:
        if ask.plain:
            return [f"No emails in the inbox.{held}"]
        return [f"No emails matched ({ask.said()}). Try other or fewer words.{held}"]
    head = "1 email." if len(threads) == 1 else f"{len(threads)} emails, newest first."
    if more:
        head += " More match; raise count or narrow the search."
    lines = [head + held]
    for number, thread in enumerate(threads, start=1):
        lines += _entry(number, thread, names)
    return lines


def _adverts_sentence(adverts: int | None) -> str:
    if not adverts:
        return ""
    if adverts >= ADVERTS_MOST:
        many = f"{ADVERTS_MOST} or more adverts"
    else:
        many = "1 advert" if adverts == 1 else f"{adverts} adverts"
    return f" {many} not shown (include_promotions shows them)."


def _entry(number: int, thread: dict, names: dict[str, str]) -> list[str]:
    """One email of a search: a line of what it is, and its preview under it. Its
    labels are the user's labels on any of its messages (`names`, by id)."""
    messages = [m for m in thread.get("messages") or [] if isinstance(m, dict)]
    newest = messages[-1] if messages else {}
    parts = [
        f"{number}. id {thread.get('id', '')}",
        _who(newest),
        _subject(newest),
    ]
    when = _when(newest)
    if when:
        parts.append(when)
    labels = newest.get("labelIds") or []
    if "UNREAD" in labels:
        parts.append("unread")
    if "STARRED" in labels:
        parts.append("starred")
    mine = []
    for message in messages:
        for label in message.get("labelIds") or []:
            name = names.get(str(label))
            if name is not None and name not in mine:
                mine.append(name)
    if mine:
        parts.append(f"labels: {', '.join(mine)}")
    count = thread.get("messageCount")
    if isinstance(count, int) and count > 1:
        parts.append(f"{count} messages")
    lines = [" | ".join(parts)]
    preview = " ".join(html.unescape(str(newest.get("snippet", ""))).split())
    if preview:
        lines.append(f"   {preview}")
    return lines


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


def _evidence(content: dict, text: str, listed: dict) -> list[Evidence]:
    """The opened conversation as a source the answer can cite: its address in Gmail,
    and the text the model read."""
    url = content.get("viewUrl") or listed.get("viewUrl")
    if not url or not content.get("messages"):
        return []
    return [Evidence(id=str(url), text=text, score=1.0, source="mail")]
