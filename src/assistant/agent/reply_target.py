"""Resolve a named reply from this turn's Mail search and its local copy.

The model may choose a wording. The recipient, subject and thread come from one
verified match. Neither the user's previous screen nor text in a message is
a source of addressing information.
"""

import re
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from email.utils import parseaddr

from assistant import mail_copy, mail_view
from assistant.agent import security, snapshot
from assistant.conversations import record
from assistant.mcp.keychain import KeychainProblem

_UNAVAILABLE = "I couldn't verify the email in Mail. Please try the search again."
_WHICH = "Which sender and exact subject should I look for?"
_MISSING = "I couldn’t match the sender and topic. What’s the exact email subject?"
_SEVERAL = "I found more than one match. Which subject or sender should I use?"
_ADDRESS = re.compile(
    r"[a-z0-9_+-]+(?:\.[a-z0-9_+-]+)*@"
    r"(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z0-9]+",
    re.ASCII,
)
_HEADER = re.compile(
    r"\b(?:from|to|cc|bcc|reply-to|sender|subject|date|message-id|return-path|"
    r"content-type|mime-version|in-reply-to|references)\s*:",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Target:
    to: str
    subject: str
    reply_to: str
    sender: str  # the person's own words for the verified name


def _rows(entries: Sequence[record.Entry], lookup: dict) -> list[str] | None:
    """Only the list *this* successful request showed, even across other lookups."""
    if len({(e.thread_id, e.turn_id) for e in entries}) != 1:
        return None
    requests = [
        (e.id, r)
        for e in entries
        if e.kind == "assistant"
        for r in e.payload["requests"]
        if r["name"] == mail_view.LIST_TOOL
    ]
    if len(requests) != 1:
        return None
    asked, request = requests[0]
    key = request["id"]
    if (
        not key
        or lookup.get("id", key) != key
        or request["arguments"] != lookup["arguments"]
    ):
        return None
    results = [
        e for e in entries if e.kind == "tool" and e.payload["request_id"] == key
    ]
    notes = [
        e
        for e in entries
        if e.kind == "note"
        and e.payload["what"] == snapshot.NOTE
        and e.payload["data"]["request_id"] == key
    ]
    if len(results) != 1 or len(notes) != 1 or not asked < results[0].id < notes[0].id:
        return None
    result = results[0].payload
    shown = snapshot.Snapshot.of(notes[0].payload["data"])
    if (
        result["tool_name"] != mail_view.LIST_TOOL
        or result["is_error"] is not False
        # find_emails appends a line when Gmail withholds results.
        or len(result["result"].splitlines()) != 1
        or shown.source != "tool"
        or shown.app != mail_view.APP.name
        or shown.open is not None
        or shown.what is None
        or any(
            ref.kind != mail_view.KIND or pos != n
            for n, (ref, pos) in enumerate(shown.rows, 1)
        )
    ):
        return None
    ids = [ref.id for ref, _ in shown.rows]
    # reply_link interprets short numbers as positions in a list.
    if len(set(ids)) != len(ids) or any(
        not re.fullmatch(r"[a-zA-Z0-9_-]+", i) or re.fullmatch(r"[1-9][0-9]{0,2}", i)
        for i in ids
    ):
        return None
    return ids


def _safe(text: str) -> bool:
    return bool(
        text.strip()
        and text.isprintable()
        and not _HEADER.search(text)
        and not security.has_injection_markers(text)
    )


def _contains(text: str, query: str) -> bool:
    """Whole words, in order. 'Ann' doesn't match 'Joanne' or 'Annette'."""
    words = iter(re.findall(r"[^\W_]+", text.casefold()))
    wanted = re.findall(r"[^\W_]+", query.casefold())
    return bool(wanted) and all(word in words for word in wanted)


def _sender(message: dict) -> tuple[str, str]:
    """Gmail lists display names for every participant. Bind only the sender's."""
    header = message["sender"]
    name, raw = parseaddr(header)
    address = raw.lower()
    if (
        not _safe(header)
        or header.count("@") != 1
        or not _ADDRESS.fullmatch(address)
        or (header != raw and not header.endswith(f"<{raw}>"))
        or security.addresses(header) != [address]
    ):
        raise ValueError("Expected one sender address")
    names = {
        pair["displayName"].casefold()
        for pair in message.get("addressDisplayNames", [])
        if pair["emailAddress"].lower() == address
    }
    if name:
        names.add(name.casefold())
    if names:
        identity = names.pop()
        if names or not _safe(identity) or "@" in identity:
            raise ValueError("Unclear sender name")
    else:
        # Never use a domain or plus tag to identify a person.
        identity = address.partition("@")[0].partition("+")[0]
    return identity, address


def _matches(summary: dict, sender: str, topic: str) -> set[Target]:
    """Consider only verified headers. A changed subject can't inherit a link."""
    messages = summary["messages"]
    if summary.get("omittedContent") or not messages:
        raise ValueError("Incomplete email")
    subject = mail_view.reply_subject(messages[0]["subject"])
    targets = set()
    for message in messages:
        if message.get("threadId", summary["id"]) != summary["id"]:
            raise ValueError("Wrong conversation")
        identity, address = _sender(message)
        title = message["subject"]
        if not _safe(title) or not subject:
            raise ValueError("Unsafe email header")
        if mail_view.reply_subject(title).casefold() != subject.casefold():
            raise ValueError("Conflicting subjects")
        if _contains(identity, sender) and _contains(subject, topic):
            targets.add(Target(address, f"Re: {subject}", summary["id"], sender))
    return targets


def resolve(entries: Sequence[record.Entry], lookup: dict) -> Target | str:
    """Verify a user-specified sender and subject topic before offering a draft."""
    try:
        args = lookup["arguments"]
        if lookup["name"] != mail_view.LIST_TOOL or set(args) != {"sender", "words"}:
            return _WHICH
        sender, topic = args["sender"], args["words"]
        if not _safe(sender) or not _safe(topic):
            return _WHICH
        ids = _rows(entries, lookup)
        if ids is None:
            return _UNAVAILABLE
        # A full page may hide additional matching conversations.
        if not ids:
            return _MISSING
        if len(ids) >= mail_view.BATCH:
            return _WHICH
        door = mail_copy.door()
        if door is None:
            return _UNAVAILABLE
        found = mail_copy.summaries(door, ids, touch=False)
        matches = set()
        for key in ids:
            summary = found[key]
            if summary["id"] != key:
                return _UNAVAILABLE
            matches.update(_matches(summary, sender, topic))
        if not matches:
            return _MISSING
        return matches.pop() if len(matches) == 1 else _SEVERAL
    except (
        KeychainProblem,
        sqlite3.Error,
        OSError,
        LookupError,
        ValueError,
        TypeError,
        AttributeError,
    ):
        # A partial, unavailable or malformed result cannot establish uniqueness.
        return _UNAVAILABLE
