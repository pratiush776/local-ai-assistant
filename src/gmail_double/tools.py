"""What the two tools answer, as Google's published contract describes it.

`Double.search_threads` and `Double.get_thread` take a call's arguments and return its
structured result, or raise `Refused` with the text of an error result. Each email is a
conversation of one message, and both carry the same id (in Gmail a conversation has
the id of its first message).
"""

import base64
import binascii
import hashlib
import json
from collections.abc import Callable
from importlib import resources
from typing import Any

from gmail_double import query as search
from gmail_double.mailbox import Dates, Email

# Google's own tool list (name, description, input format, output format and
# annotations), pinned from a capture of the live server.
CONTRACT: dict[str, Any] = json.loads(
    resources.files("gmail_double").joinpath("contract.json").read_text("utf-8")
)

# An assumption about Google's output: the conversation's address in Gmail's web view.
VIEW_URL = "https://mail.google.com/mail/u/0/#all/{id}"
# An assumption about Google's output: how much of the body a snippet holds.
SNIPPET_CHARACTERS = 200

PAGE_SIZE_DEFAULT = 20
PAGE_SIZE_MOST = 50
NOT_FOUND = "Requested entity was not found."

# The fields each view of `search_threads` and each format of `get_thread` returns,
# as Google's descriptions state them: (on the conversation, on each message). The
# live check against Gmail corrects this table, here and nowhere else.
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
)
_METADATA = tuple(f for f in _MINIMAL if f not in ("snippet", "subject"))
FIELDS: dict[tuple[str, str | None], tuple[tuple[str, ...], tuple[str, ...]]] = {
    ("search_threads", None): (_THREAD, _MINIMAL),
    ("search_threads", "THREAD_VIEW_UNSPECIFIED"): (_THREAD, _MINIMAL),
    ("search_threads", "THREAD_VIEW_MINIMAL"): (_THREAD, _MINIMAL),
    ("search_threads", "THREAD_VIEW_SUMMARY"): (_THREAD, _MINIMAL),
    ("search_threads", "THREAD_VIEW_METADATA_ONLY"): (_THREAD, _METADATA),
    ("search_threads", "THREAD_VIEW_IDS_ONLY"): (("id",), ()),
    ("get_thread", None): (_THREAD, (*_MINIMAL, "plaintextBody")),
    ("get_thread", "MESSAGE_FORMAT_UNSPECIFIED"): (
        _THREAD,
        (*_MINIMAL, "plaintextBody"),
    ),
    ("get_thread", "PLAIN_TEXT"): (_THREAD, (*_MINIMAL, "plaintextBody")),
    ("get_thread", "MINIMAL"): (_THREAD, _MINIMAL),
    ("get_thread", "METADATA_ONLY"): (_THREAD, _METADATA),
}
NOT_SERVED_FORMATS = ("FULL_CONTENT", "RAW")


class Refused(Exception):
    """The call is answered with an error result; the message is its text."""


class Double:
    def __init__(self, emails: list[Email], dates: Dates | None = None):
        self.emails = emails  # newest first
        self.dates = dates or Dates()
        self._by_id = {email.id: email for email in emails}

    def call(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        tool: Callable[[dict[str, Any]], dict[str, Any]] = {
            "search_threads": self.search_threads,
            "get_thread": self.get_thread,
        }[name]
        return tool(arguments)

    def search_threads(self, arguments: dict[str, Any]) -> dict[str, Any]:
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
            matches = search.parse(text)
        except search.Unsupported as exc:
            raise Refused(str(exc)) from None
        found = [email for email in self.emails if matches(email)]
        start = _page_start(text, token, len(found)) if token else 0
        if not found:
            return {}
        page = found[start : start + page_size]
        thread_fields, message_fields = FIELDS["search_threads", view]
        result: dict[str, Any] = {
            "threads": [self._thread(e, thread_fields, message_fields) for e in page]
        }
        if start + page_size < len(found):
            result["nextPageToken"] = _page_token(text, start + page_size)
        result["resultCountEstimate"] = str(len(found))
        return result

    def get_thread(self, arguments: dict[str, Any]) -> dict[str, Any]:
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
        email = self._by_id.get(thread_id)
        if email is None:
            raise Refused(NOT_FOUND)
        return self._thread(email, *FIELDS["get_thread", form])

    def _thread(
        self,
        email: Email,
        thread_fields: tuple[str, ...],
        message_fields: tuple[str, ...],
    ) -> dict[str, Any]:
        thread = {
            "id": email.id,
            "messageCount": 1,
            "viewUrl": VIEW_URL.format(id=email.id),
            "messages": [self._message(email, message_fields)],
        }
        return {field: thread[field] for field in thread_fields}

    def _message(self, email: Email, fields: tuple[str, ...]) -> dict[str, Any]:
        named = []
        for a in email.addresses:
            pair = {"emailAddress": a.address, "displayName": a.name}
            if a.name is not None and pair not in named:
                named.append(pair)
        labels = ["INBOX"] if email.received else ["SENT"]
        if email.unread:
            labels.append("UNREAD")
        date = email.timestamp + self.dates.shift()
        message = {
            "id": email.id,
            "snippet": " ".join(email.body.split())[:SNIPPET_CHARACTERS],
            "subject": email.subject,
            "sender": email.sender.address,
            "toRecipients": [a.address for a in email.to],
            "ccRecipients": [a.address for a in email.cc],
            "bccRecipients": [a.address for a in email.bcc],
            "addressDisplayNames": named,
            "date": date.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "labelIds": labels,
            "viewUrl": VIEW_URL.format(id=email.id),
            "plaintextBody": email.body,
        }
        # a field with nothing in it is left out, as in Google's JSON
        return {f: message[f] for f in fields if message[f] not in ("", [])}


def _only(arguments: dict[str, Any], known: tuple[str, ...]) -> None:
    unknown = [name for name in arguments if name not in known]
    if unknown:
        raise Refused(f"Unknown argument: {', '.join(unknown)}.")


def _text(arguments: dict[str, Any], name: str) -> str | None:
    value = arguments.get(name)
    if value is not None and not isinstance(value, str):
        raise Refused(f"{name} must be a string.")
    return value


def _digest(text: str, start: int) -> str:
    return hashlib.sha256(f"gmail-double\n{text}\n{start}".encode()).hexdigest()[:16]


def _page_token(text: str, start: int) -> str:
    """An opaque token for the page of `text`'s matches that begins at `start`."""
    raw = f"{start}:{_digest(text, start)}".encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _page_start(text: str, token: str, found: int) -> int:
    """Where the page of `token` begins. Raises `Refused` for a token this double did
    not issue for this query."""
    try:
        raw = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4)).decode()
        start_text, digest = raw.split(":")
        start = int(start_text)
    except (binascii.Error, UnicodeDecodeError, ValueError):
        start = None
    if start is None or digest != _digest(text, start) or not 0 < start < found:
        raise Refused(f"Invalid page token: {token}.")
    return start
