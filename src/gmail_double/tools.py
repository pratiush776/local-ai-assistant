"""What the tools answer, as Google's published contract describes it and as Google's
server was seen to answer on 2026-12-04.

Each tool (`Double.search_threads`, `get_thread`, `list_labels`, `label_thread`,
`unlabel_thread`, `create_label`, `send_message`) takes a call's arguments and returns its structured
result, or raises `Refused` with the text of an error result. A conversation (a
thread) has the id of its first message. A search matches messages and gives back
their conversations, the one with the newest message first. Conversations a call is to
hold back (until the user allows them, `server`) are left out of its result and
counted in `omittedContent`, as Google does; a change to labels is never held back.

Every message has labels: Gmail's system labels (`SYSTEM_LABELS`) and the labels the
user made (`create_label`). A message starts with what the mailbox file says (in the
inbox or sent, unread, starred, its category); `label_thread` and `unlabel_thread`
change them on every message of a conversation, for the life of the double, and a
search sees the change. A message's `historyId` moves each time its labels change, as
Gmail's history mark does, so a copy kept in step can tell what changed.

`send_message` sends nothing anywhere: the message is added to the mailbox as one the
owner sent (labelled SENT), for the life of the double, in the conversation it replies
to when it names one (`replyThreadId`, or `replyToMessageId`, a message of it), else in
a conversation of its own; a search and an open see it.
"""

import hashlib
import json
import textwrap
from collections.abc import Callable, Collection
from dataclasses import dataclass
from datetime import datetime
from importlib import resources
from typing import Any

from gmail_double import query as search
from gmail_double.mailbox import Address, Dates, Email, Mailbox, message_id

# Google's own tool list (name, description, input format, output format and
# annotations), pinned from a capture of the live server; `send_message` with only
# what the assistant's review fingerprint reads (name, description, input format).
CONTRACT: dict[str, Any] = json.loads(
    resources.files("gmail_double").joinpath("contract.json").read_text("utf-8")
)

# Observed 2026-12-04: the address of a conversation in Gmail's web view, and of one
# message in it; the decimals are another numbering of the hex ids.
THREAD_URL = "https://mail.google.com/mail/?authuser={owner}#all/thread-f:{thread}"
MESSAGE_URL = THREAD_URL + "|msg-f:{message}"
# Gmail's number for the first signed-in account, for a mailbox file that names no
# owner.
NO_OWNER = "0"
# Observed 2026-12-04: a snippet is the start of the readable text, white space
# squeezed, cut at a word's end to at most this many characters before its escapes,
# with no mark where it was cut.
SNIPPET_CHARACTERS = 200
# Observed 2026-12-04: the escapes in a snippet.
ESCAPES = {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}
# Observed 2026-12-04: Google's text of an HTML email breaks its lines about here.
LINE_CHARACTERS = 75
# Observed 2026-12-04: the summary view of a search gives only a conversation's newest
# message; Google's description says a search gives at most this many.
SEARCH_MESSAGES_MOST = 5
ATTACHMENT_ID_CHARACTERS = 404  # observed 2026-12-04
# A rough size for `sizeEstimate`: the headers, and an HTML email's markup beside its
# text. Attachments, whose contents the mailbox does not hold, add nothing.
HEADER_BYTES = 1000
HTML_BYTES_PER_TEXT_BYTE = 3

PAGE_SIZE_DEFAULT = 20
PAGE_SIZE_MOST = 50
NOT_FOUND = "Requested entity was not found."
LABEL_NOT_FOUND = "labelId not found"  # observed 2026-12-04, for an unknown label id
# Observed 2026-12-04: the system labels of a mailbox, each named by its id. Google's
# descriptions: DRAFT and SENT are set by Gmail alone, and SPAM is not removed with
# `unlabel_thread`. A message has at most one CATEGORY_ label.
SYSTEM_LABELS = (
    "CATEGORY_FORUMS",
    "CATEGORY_PERSONAL",
    "CATEGORY_PROMOTIONS",
    "CATEGORY_SOCIAL",
    "CATEGORY_UPDATES",
    "CHAT",
    "DRAFT",
    "IMPORTANT",
    "INBOX",
    "SENT",
    "SPAM",
    "STARRED",
    "TRASH",
    "UNREAD",
)
READ_ONLY_LABELS = ("DRAFT", "SENT")
NOT_REMOVED_LABELS = ("SPAM",)
CATEGORY = "CATEGORY_"
USER_LABEL_ID = "Label_{n}"  # the id of the n-th label the user made
# Not observed: the visibility Google gives a system label. A label the user makes
# gets the defaults `create_label`'s description names.
LABEL_LIST_VISIBILITIES = ("LABEL_SHOW", "LABEL_SHOW_IF_UNREAD", "LABEL_HIDE")
MESSAGE_LIST_VISIBILITIES = ("SHOW", "HIDE")
COLOR_PRESETS = tuple(
    next(tool for tool in CONTRACT["tools"] if tool["name"] == "create_label")[
        "inputSchema"
    ]["properties"]["colorPreset"]["enum"]
)
WITHHELD = "DATA_PROTECTION_POLICY"  # the reason given for mail held back

# The fields each view of `search_threads` and each format of `get_thread` returns,
# as Google's descriptions state them, with the four every message carried on
# 2026-12-04 though the descriptions do not name them (`threadId`, `internalDate`,
# `historyId`, `sizeEstimate`): (on the conversation, on each message). The live check
# against Gmail corrects this table, here and nowhere else.
_THREAD = ("id", "messageCount", "viewUrl", "messages")
_MINIMAL = (
    "id",
    "snippet",
    "subject",
    "sender",
    "toRecipients",
    "ccRecipients",
    "bccRecipients",
    "addressDisplayNames",
    "date",
    "labelIds",
    "viewUrl",
    "threadId",
    "internalDate",
    "historyId",
    "sizeEstimate",
)
_METADATA = tuple(f for f in _MINIMAL if f not in ("snippet", "subject"))
_PLAIN_TEXT = (*_MINIMAL, "plaintextBody", "attachmentIds", "attachments")
FIELDS: dict[tuple[str, str | None], tuple[tuple[str, ...], tuple[str, ...]]] = {
    ("search_threads", None): (_THREAD, _MINIMAL),
    ("search_threads", "THREAD_VIEW_UNSPECIFIED"): (_THREAD, _MINIMAL),
    ("search_threads", "THREAD_VIEW_MINIMAL"): (_THREAD, _MINIMAL),
    ("search_threads", "THREAD_VIEW_SUMMARY"): (_THREAD, _MINIMAL),
    ("search_threads", "THREAD_VIEW_METADATA_ONLY"): (_THREAD, _METADATA),
    ("search_threads", "THREAD_VIEW_IDS_ONLY"): (("id",), ()),
    ("get_thread", None): (_THREAD, _PLAIN_TEXT),
    ("get_thread", "MESSAGE_FORMAT_UNSPECIFIED"): (_THREAD, _PLAIN_TEXT),
    ("get_thread", "PLAIN_TEXT"): (_THREAD, _PLAIN_TEXT),
    ("get_thread", "MINIMAL"): (_THREAD, _MINIMAL),
    ("get_thread", "METADATA_ONLY"): (_THREAD, _METADATA),
}
SUMMARY = "THREAD_VIEW_SUMMARY"
NOT_SERVED_FORMATS = ("FULL_CONTENT", "RAW")


class Refused(Exception):
    """The call is answered with an error result; the message is its text."""


@dataclass(frozen=True)
class Thread:
    """One conversation: its messages, oldest first."""

    messages: tuple[Email, ...]

    @property
    def id(self) -> str:
        return self.messages[0].id

    @property
    def subject(self) -> str:
        return self.messages[0].subject

    @property
    def received(self) -> bool:
        """Whether it holds mail the owner did not send."""
        return any(m.received for m in self.messages)


@dataclass(frozen=True)
class _Label:
    """A label the user made."""

    id: str
    name: str
    label_list: str = "LABEL_SHOW"
    message_list: str = "SHOW"
    color: str | None = None  # its colour preset, when one was given


@dataclass(frozen=True)
class _Page:
    threads: list[Thread]  # the page's conversations, newest first
    found: int  # how many conversations the query matches in all
    next_token: str | None  # the next page's token, when there is one
    view: str | None


class Double:
    def __init__(self, mailbox: Mailbox, dates: Dates | None = None):
        self.owner = mailbox.owner or NO_OWNER
        self.address = mailbox.owner or ""  # the owner's address, as a sender
        self.emails = mailbox.emails  # newest first
        self.dates = dates or Dates()
        self._group()
        self._sent = 0  # the messages `send_message` added
        # each message's label ids, in the order they were put on
        self._labels = {email.id: _first_labels(email) for email in self.emails}
        self._made: list[_Label] = []  # the labels the user made, in that order
        # how many times each message's labels changed, which moves its `historyId`
        self._changes: dict[str, int] = {}

    def call(
        self,
        name: str,
        arguments: dict[str, Any],
        withhold: Collection[str] = frozenset(),
    ) -> dict[str, Any]:
        """The call's result, the conversations whose ids are in `withhold` held
        back."""
        tool: Callable[[dict[str, Any], Collection[str]], dict[str, Any]] = {
            "search_threads": self.search_threads,
            "get_thread": self.get_thread,
            "list_labels": self.list_labels,
            "label_thread": self.label_thread,
            "unlabel_thread": self.unlabel_thread,
            "create_label": self.create_label,
            "send_message": self.send_message,
        }[name]
        return tool(arguments, withhold)

    def touched(self, name: str, arguments: dict[str, Any]) -> list[Thread]:
        """The conversations the call would give back (none for a call about labels,
        or a send). Raises `Refused` as the call would."""
        if name == "search_threads":
            return self._page(arguments).threads
        if name == "get_thread":
            return [self._opened(arguments)[0]]
        return []

    def search_threads(
        self, arguments: dict[str, Any], withhold: Collection[str] = frozenset()
    ) -> dict[str, Any]:
        page = self._page(arguments)
        if not page.found:
            return {}
        thread_fields, message_fields = FIELDS["search_threads", page.view]
        shown = [t for t in page.threads if t.id not in withhold]
        result: dict[str, Any] = {}
        if shown:
            most = 1 if page.view == SUMMARY else SEARCH_MESSAGES_MOST
            result["threads"] = [
                self._thread(t, thread_fields, message_fields, t.messages[-most:])
                for t in shown
            ]
        if page.next_token is not None:
            result["nextPageToken"] = page.next_token
        if len(shown) < len(page.threads):
            result["omittedContent"] = _omitted(len(page.threads) - len(shown))
        result["resultCountEstimate"] = str(page.found)
        return result

    def get_thread(
        self, arguments: dict[str, Any], withhold: Collection[str] = frozenset()
    ) -> dict[str, Any]:
        thread, form = self._opened(arguments)
        thread_fields, message_fields = FIELDS["get_thread", form]
        if thread.id in withhold:
            # The thread without its messages, what was held back counted in the field
            # a search counts it in.
            fields = tuple(f for f in thread_fields if f != "messages")
            return {
                **self._thread(thread, fields, (), ()),
                "omittedContent": _omitted(1),
            }
        return self._thread(thread, thread_fields, message_fields, thread.messages)

    def list_labels(
        self, arguments: dict[str, Any], withhold: Collection[str] = frozenset()
    ) -> dict[str, Any]:
        _only(arguments, ())
        listed = [
            self._label(label, label, "SYSTEM", "LABEL_SHOW", "SHOW")
            for label in SYSTEM_LABELS
        ]
        listed += [self._made_label(label) for label in self._made]
        return {"labels": listed}

    def label_thread(
        self, arguments: dict[str, Any], withhold: Collection[str] = frozenset()
    ) -> dict[str, Any]:
        thread, labels = self._labelling(arguments)
        for email in thread.messages:
            had = self._labels[email.id]
            before = list(had)
            for label in labels:
                if label.startswith(CATEGORY):  # the category it had is replaced
                    had[:] = [x for x in had if not x.startswith(CATEGORY)]
                if label not in had:
                    had.append(label)
            self._changed(email, before)
        return {}

    def unlabel_thread(
        self, arguments: dict[str, Any], withhold: Collection[str] = frozenset()
    ) -> dict[str, Any]:
        thread, labels = self._labelling(arguments)
        kept = [label for label in labels if label in NOT_REMOVED_LABELS]
        if kept:
            raise Refused(f"{kept[0]} can not be removed with this tool.")
        for email in thread.messages:
            had = self._labels[email.id]
            before = list(had)
            had[:] = [x for x in had if x not in labels]
            self._changed(email, before)
        return {}

    def create_label(
        self, arguments: dict[str, Any], withhold: Collection[str] = frozenset()
    ) -> dict[str, Any]:
        _only(
            arguments,
            (
                "displayName",
                "autoCreateParentLabels",
                "color",
                "colorPreset",
                "labelListVisibility",
                "messageListVisibility",
            ),
        )
        name = _text(arguments, "displayName")
        if name is None or not name.strip():
            raise Refused("displayName is required.")
        name = name.strip()
        parents = arguments.get("autoCreateParentLabels", True)
        if not isinstance(parents, bool):
            raise Refused("autoCreateParentLabels must be true or false.")
        label_list = _choice(arguments, "labelListVisibility", LABEL_LIST_VISIBILITIES)
        message_list = _choice(
            arguments, "messageListVisibility", MESSAGE_LIST_VISIBILITIES
        )
        color = _choice(arguments, "colorPreset", COLOR_PRESETS)
        # `color` is deprecated in Google's description: taken and not kept.
        if self._label_named(name) is not None:
            raise Refused(f"Label name exists or conflicts: {name}")
        steps = name.split("/")
        for n in range(1, len(steps)):
            parent = "/".join(steps[:n])
            if self._label_named(parent) is None:
                if not parents:
                    raise Refused(f"The parent label {parent} does not exist.")
                self._made.append(_Label(self._next_id(), parent))
        made = _Label(
            self._next_id(),
            name,
            label_list or "LABEL_SHOW",
            message_list or "SHOW",
            color,
        )
        self._made.append(made)
        return self._made_label(made)

    def send_message(
        self, arguments: dict[str, Any], withhold: Collection[str] = frozenset()
    ) -> dict[str, Any]:
        _only(
            arguments,
            ("to", "cc", "bcc", "subject", "body", "replyThreadId", "replyToMessageId"),
        )
        to, cc, bcc = (_addresses(arguments, name) for name in ("to", "cc", "bcc"))
        if not to:
            raise Refused("to is required: a list of email addresses.")
        thread = None
        message = _text(arguments, "replyToMessageId")
        if message is not None:
            thread = next(
                (t for t in self.threads if any(m.id == message for m in t.messages)),
                None,
            )
            if thread is None:
                raise Refused(NOT_FOUND)
        thread_id = _text(arguments, "replyThreadId")
        if thread_id is not None:
            named = self._by_id.get(thread_id)
            if named is None or (thread is not None and named is not thread):
                raise Refused(NOT_FOUND)
            thread = named
        self._sent += 1
        email = Email(
            id=message_id(f"sent:{self._sent}"),
            conversation=(
                thread.messages[0].conversation
                if thread is not None
                else f"sent:{self._sent}"
            ),
            timestamp=self._mailbox_now(),
            sender=Address(self.address, None),
            to=to,
            cc=cc,
            bcc=bcc,
            subject=_text(arguments, "subject") or "",
            body=_text(arguments, "body") or "",
            html=(),
            received=False,
            unread=False,
            starred=False,
            category=None,
            attachments=(),
        )
        self.emails.insert(0, email)
        self._labels[email.id] = _first_labels(email)
        self._group()
        sent_in = next(t for t in self.threads if email in t.messages)
        return {
            "id": email.id,
            "threadId": sent_in.id,
            "viewUrl": self._url(sent_in.id, email.id),
        }

    def _group(self) -> None:
        """The conversations of the mailbox's messages: the one with the newest message
        first, each one's messages oldest first."""
        conversations: dict[str, list[Email]] = {}
        for email in self.emails:
            conversations.setdefault(email.conversation, []).append(email)
        self.threads = [Thread(tuple(reversed(m))) for m in conversations.values()]
        self._by_id = {thread.id: thread for thread in self.threads}

    def _labelling(self, arguments: dict[str, Any]) -> tuple[Thread, list[str]]:
        """The conversation and the label ids of a call that adds or removes labels."""
        _only(arguments, ("threadId", "labelIds"))
        thread_id = _text(arguments, "threadId")
        if thread_id is None:
            raise Refused("threadId is required.")
        labels = arguments.get("labelIds")
        if (
            not isinstance(labels, list)
            or not labels
            or not all(isinstance(label, str) for label in labels)
        ):
            raise Refused("labelIds is required: a list of label ids.")
        thread = self._by_id.get(thread_id)
        if thread is None:
            raise Refused(NOT_FOUND)
        known = set(SYSTEM_LABELS) | {made.id for made in self._made}
        if any(label not in known for label in labels):
            raise Refused(LABEL_NOT_FOUND)
        fixed = [label for label in labels if label in READ_ONLY_LABELS]
        if fixed:
            raise Refused(f"{fixed[0]} is set by Gmail and can not be changed.")
        return thread, labels

    def _changed(self, email: Email, before: list[str]) -> None:
        """Move the message's history mark when its labels are not `before` any more."""
        if self._labels[email.id] != before:
            self._changes[email.id] = self._changes.get(email.id, 0) + 1

    def _labels_of(self, email: Email) -> list[str]:
        return self._labels[email.id]

    def _label_named(self, name: str) -> str | None:
        """The id of the label `name` names: a label's name in any case, with `-` for
        a space or a `/`, as a search's `label:` word writes it."""

        def plain(text: str) -> str:
            return text.lower().replace(" ", "-").replace("/", "-")

        for label in SYSTEM_LABELS:
            if plain(label) == plain(name):
                return label
        for made in self._made:
            if plain(made.name) == plain(name):
                return made.id
        return None

    def _next_id(self) -> str:
        return USER_LABEL_ID.format(n=len(self._made) + 1)

    def _made_label(self, made: _Label) -> dict[str, Any]:
        label = self._label(
            made.id, made.name, "USER", made.label_list, made.message_list
        )
        if made.color is not None:
            label["colorPreset"] = made.color
        return label

    def _label(
        self,
        label: str,
        name: str,
        kind: str,
        label_list: str,
        message_list: str,
    ) -> dict[str, Any]:
        """A label as `list_labels` gives it, with its counts now."""
        messages = [e for e in self.emails if label in self._labels[e.id]]
        unread = [e for e in messages if "UNREAD" in self._labels[e.id]]
        return {
            "labelId": label,
            "name": name,
            "labelType": kind,
            "messageListVisibility": message_list,
            "labelListVisibility": label_list,
            "messagesTotal": len(messages),
            "messagesUnread": len(unread),
            "threadsTotal": len({e.conversation for e in messages}),
            "threadsUnread": len({e.conversation for e in unread}),
        }

    def _page(self, arguments: dict[str, Any]) -> _Page:
        _only(arguments, ("query", "view", "pageSize", "pageToken", "includeTrash"))
        text = _text(arguments, "query") or ""
        view = _text(arguments, "view")
        if ("search_threads", view) not in FIELDS:
            raise Refused(f"Unknown view: {view}.")
        page_size = arguments.get("pageSize", PAGE_SIZE_DEFAULT)
        if not isinstance(page_size, int) or isinstance(page_size, bool):
            raise Refused("pageSize must be a whole number.")
        if not 1 <= page_size <= PAGE_SIZE_MOST:
            raise Refused(
                f"pageSize must be from 1 to {PAGE_SIZE_MOST}; it was {page_size}."
            )
        token = _text(arguments, "pageToken")
        if not isinstance(arguments.get("includeTrash", False), bool):
            raise Refused("includeTrash must be true or false.")
        # includeTrash changes nothing: the mailbox has no trash.
        try:
            matches = search.parse(
                text, self._mailbox_now, self._labels_of, self._label_named
            )
        except search.Unsupported as exc:
            raise Refused(str(exc)) from None
        found = [t for t in self.threads if any(matches(m) for m in t.messages)]
        start = _page_start(text, token, len(found)) if token else 0
        more = start + page_size < len(found)
        return _Page(
            threads=found[start : start + page_size],
            found=len(found),
            next_token=_page_token(text, start + page_size) if more else None,
            view=view,
        )

    def _mailbox_now(self) -> datetime:
        """The present moment on the clock the mailbox's dates are written in."""
        return self.dates.now() - self.dates.shift()

    def _opened(self, arguments: dict[str, Any]) -> tuple[Thread, str | None]:
        """The conversation `get_thread` opens, and the format asked for."""
        _only(arguments, ("threadId", "messageFormat"))
        thread_id = _text(arguments, "threadId")
        if thread_id is None:
            raise Refused("threadId is required.")
        form = _text(arguments, "messageFormat")
        if form in NOT_SERVED_FORMATS:
            raise Refused(
                f"This double does not serve the {form} format; use PLAIN_TEXT, "
                "MINIMAL or METADATA_ONLY."
            )
        if ("get_thread", form) not in FIELDS:
            raise Refused(f"Unknown messageFormat: {form}.")
        thread = self._by_id.get(thread_id)
        if thread is None:
            raise Refused(NOT_FOUND)
        return thread, form

    def _thread(
        self,
        thread: Thread,
        thread_fields: tuple[str, ...],
        message_fields: tuple[str, ...],
        messages: tuple[Email, ...],
    ) -> dict[str, Any]:
        result = {
            "id": thread.id,
            "messageCount": len(thread.messages),
            "viewUrl": self._url(thread.id),
            "messages": [self._message(thread, m, message_fields) for m in messages],
        }
        return {field: result[field] for field in thread_fields}

    def _url(self, thread_id: str, message_id: str | None = None) -> str:
        if message_id is None:
            return THREAD_URL.format(owner=self.owner, thread=int(thread_id, 16))
        return MESSAGE_URL.format(
            owner=self.owner, thread=int(thread_id, 16), message=int(message_id, 16)
        )

    def _message(
        self, thread: Thread, email: Email, fields: tuple[str, ...]
    ) -> dict[str, Any]:
        named = []
        for a in email.addresses:
            pair = {"displayName": a.name, "emailAddress": a.address}
            if a.name is not None and pair not in named:
                named.append(pair)
        date = email.timestamp + self.dates.shift()
        body = plaintext(email)
        attachment_ids = [
            _attachment_id(email.id, n) for n in range(len(email.attachments))
        ]
        message = {
            "id": email.id,
            "snippet": snippet(email.body),
            "subject": email.subject,
            "sender": email.sender.address,
            "toRecipients": [a.address for a in email.to],
            "ccRecipients": [a.address for a in email.cc],
            "bccRecipients": [a.address for a in email.bcc],
            "addressDisplayNames": named,
            "date": date.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "labelIds": list(self._labels[email.id]),
            "viewUrl": self._url(thread.id, email.id),
            "threadId": thread.id,
            "internalDate": str(int(date.timestamp()) * 1000),
            "historyId": _history_id(email.id, self._changes.get(email.id, 0)),
            "sizeEstimate": _size(email, body),
            "plaintextBody": body,
            "attachmentIds": attachment_ids,
            "attachments": [
                {
                    "filename": a.filename,
                    "id": attachment_id,
                    "mimeType": a.mime_type,
                    # part 0 is the text; the attachments follow it
                    "partId": str(n + 1),
                }
                for n, (a, attachment_id) in enumerate(
                    zip(email.attachments, attachment_ids, strict=True)
                )
            ],
        }
        # a field with nothing in it is left out, as in Google's JSON
        return {f: message[f] for f in fields if message[f] not in ("", [])}


def _first_labels(email: Email) -> list[str]:
    """The labels a message starts with, from the mailbox file."""
    labels = ["INBOX"] if email.received else ["SENT"]
    if email.unread:
        labels.append("UNREAD")
    if email.starred:
        labels.append("STARRED")
    if email.category is not None:
        labels.append(f"{CATEGORY}{email.category.upper()}")
    return labels


def snippet(text: str) -> str:
    """Google's snippet of `text`, an email's readable text."""
    squeezed = " ".join(text.split())
    if len(squeezed) > SNIPPET_CHARACTERS:
        head = squeezed[: SNIPPET_CHARACTERS + 1]
        squeezed = (
            head[: head.rindex(" ")] if " " in head else squeezed[:SNIPPET_CHARACTERS]
        )
    return "".join(ESCAPES.get(char, char) for char in squeezed)


def plaintext(email: Email) -> str:
    """The `plaintextBody` of an email: a plain email's text as written; an HTML
    email's text as Google converts it, each link written out in angle brackets after
    its words, each image as `[image: Alt text]`, lines broken near 75 characters."""
    if not email.html:
        return email.body
    paragraphs = []
    for part in email.html:
        words = f"[image: {part.text}]" if part.image else part.text
        if part.link is not None:
            words += f" <{part.link}>"
        paragraphs.append(
            textwrap.fill(
                words,
                LINE_CHARACTERS,
                break_long_words=False,
                break_on_hyphens=False,
            )
        )
    return "\n\n".join(paragraphs)


def _size(email: Email, body: str) -> int:
    size = HEADER_BYTES + len(email.subject.encode()) + len(body.encode())
    size += sum(len(a.address.encode()) for a in email.addresses)
    if email.html:
        size += HTML_BYTES_PER_TEXT_BYTE * len(body.encode())
    return size


def _history_id(message_id: str, changes: int) -> str:
    """A six-digit decimal, fixed for a message until its labels change: each of its
    `changes` moves it on by one."""
    return str(100000 + (int(message_id, 16) + changes) % 900000)


def _attachment_id(message_id: str, n: int) -> str:
    """An opaque id of 404 URL-safe characters, fixed for a message's n-th
    attachment."""
    alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
    chars: list[str] = []
    block = 0
    while len(chars) < ATTACHMENT_ID_CHARACTERS:
        digest = hashlib.sha256(f"gmail-double:{message_id}:{n}:{block}".encode())
        chars += [alphabet[byte % 64] for byte in digest.digest()]
        block += 1
    return "".join(chars[:ATTACHMENT_ID_CHARACTERS])


def _omitted(count: int) -> dict[str, Any]:
    """Google's summary of `count` threads held back until the user allows them."""
    return {"omittedReasonCounts": [{"omittedCount": count, "reason": WITHHELD}]}


def _only(arguments: dict[str, Any], known: tuple[str, ...]) -> None:
    unknown = [name for name in arguments if name not in known]
    if unknown:
        raise Refused(f"Unknown argument: {', '.join(unknown)}.")


def _choice(
    arguments: dict[str, Any], name: str, choices: tuple[str, ...]
) -> str | None:
    value = _text(arguments, name)
    if value is not None and value not in choices:
        raise Refused(f"Unknown {name}: {value}.")
    return value


def _addresses(arguments: dict[str, Any], name: str) -> tuple[Address, ...]:
    value = arguments.get(name, [])
    if not isinstance(value, list) or not all(
        isinstance(a, str) and "@" in a for a in value
    ):
        raise Refused(f"{name} must be a list of email addresses.")
    return tuple(Address(a, None) for a in value)


def _text(arguments: dict[str, Any], name: str) -> str | None:
    value = arguments.get(name)
    if value is not None and not isinstance(value, str):
        raise Refused(f"{name} must be a string.")
    return value


# Observed 2026-12-04: a page token is a 20-digit decimal. Here: a 1, the page's start
# in five digits, and fourteen digits of a digest of the query and the start.
_TOKEN_START_DIGITS = 5
_TOKEN_DIGEST_DIGITS = 14


def _digest(text: str, start: int) -> str:
    raw = hashlib.sha256(f"gmail-double\n{text}\n{start}".encode()).hexdigest()
    return f"{int(raw, 16) % 10**_TOKEN_DIGEST_DIGITS:0{_TOKEN_DIGEST_DIGITS}d}"


def _page_token(text: str, start: int) -> str:
    """A token for the page of `text`'s matches that begins at `start`."""
    return f"1{start:0{_TOKEN_START_DIGITS}d}{_digest(text, start)}"


def _page_start(text: str, token: str, found: int) -> int:
    """Where the page of `token` begins. Raises `Refused` for a token this double did
    not issue for this query."""
    length = 1 + _TOKEN_START_DIGITS + _TOKEN_DIGEST_DIGITS
    start = None
    if len(token) == length and token.isascii() and token.isdigit():
        start = int(token[1 : 1 + _TOKEN_START_DIGITS])
        if token != _page_token(text, start):
            start = None
    if start is None or not 0 < start < found:
        raise Refused(f"Invalid page token: {token}.")
    return start
