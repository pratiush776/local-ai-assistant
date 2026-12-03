"""The mailbox file, read once: each email becomes one `Email`, newest first.

The file is `{"account_email": ..., "emails": [...]}`. Each email needs the keys in
`REQUIRED`; any other key on it (the demo file's `raw_body` and `injection_slots`) is
not read, so it can never be served.
"""

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

REQUIRED = (
    "id",
    "timestamp",
    "sender",
    "recipients",
    "cc",
    "bcc",
    "subject",
    "body",
    "status",
    "read",
)
_NAMED = re.compile(r"^(?P<name>.*?)\s*<(?P<address>[^<>]+)>$")


class MailboxError(Exception):
    """The mailbox file can not be served; the message is one plain sentence."""


class _Malformed(Exception):
    """What is wrong with one email, to end the sentence "Email number n ..."."""


@dataclass(frozen=True)
class Address:
    address: str
    name: str | None  # the display name, when the field came with one


@dataclass(frozen=True)
class Email:
    id: str  # the conversation's id and its one message's id
    timestamp: datetime  # UTC, as written in the file
    sender: Address
    to: tuple[Address, ...]
    cc: tuple[Address, ...]
    bcc: tuple[Address, ...]
    subject: str
    body: str
    received: bool  # False for mail the owner sent
    unread: bool

    @property
    def recipients(self) -> tuple[Address, ...]:
        return self.to + self.cc + self.bcc

    @property
    def addresses(self) -> tuple[Address, ...]:
        return (self.sender, *self.recipients)


def message_id(file_id: str) -> str:
    """16 lower-case hex characters, fixed for a file id, shaped like Gmail's ids."""
    return hashlib.sha256(f"gmail-double:{file_id}".encode()).hexdigest()[:16]


@dataclass(frozen=True)
class Dates:
    """Where the mailbox's dates are served. With an anchor, every date slides by
    today minus the anchor; without one, dates are served as written. Today is the
    pinned day, or the wall clock's date read at each call."""

    anchor: date | None = None
    today: date | None = None

    def shift(self) -> timedelta:
        if self.anchor is None:
            return timedelta(0)
        return (self.today or wall_clock_today()) - self.anchor


def wall_clock_today() -> date:
    return date.today()


def load(path: Path) -> list[Email]:
    """Every email in the file, newest first. Raises `MailboxError`."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except FileNotFoundError:
        raise MailboxError(f"The mailbox file {path} does not exist.") from None
    except (OSError, UnicodeDecodeError) as exc:
        raise MailboxError(
            f"The mailbox file {path} can not be read ({exc})."
        ) from None
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise MailboxError(
            f"The mailbox file {path} is not valid JSON ({exc})."
        ) from None
    if not isinstance(data, dict) or not isinstance(data.get("emails"), list):
        raise MailboxError(f"The mailbox file {path} has no list of emails.")
    emails = []
    seen = set()
    for at, raw in enumerate(data["emails"]):
        try:
            email = _email(raw)
        except _Malformed as exc:
            raise MailboxError(
                f"Email number {at + 1} in the mailbox file {path} {exc}."
            ) from None
        file_id = raw["id"]
        if file_id in seen:
            raise MailboxError(
                f"The id {file_id!r} is used twice in the mailbox file {path}."
            )
        seen.add(file_id)
        emails.append((email, at))
    # newest first; emails written at the same moment keep the file's order
    emails.sort(key=lambda pair: (-pair[0].timestamp.timestamp(), pair[1]))
    return [email for email, _ in emails]


def _email(raw: object) -> Email:
    if not isinstance(raw, dict):
        raise _Malformed("is not an object")
    missing = [key for key in REQUIRED if key not in raw]
    if missing:
        raise _Malformed(f"has no {', '.join(missing)}")
    for key in ("id", "timestamp", "sender", "subject", "body"):
        if not isinstance(raw[key], str):
            raise _Malformed(f"has a {key} that is not text")
    for key in ("recipients", "cc", "bcc"):
        if not isinstance(raw[key], list) or not all(
            isinstance(a, str) for a in raw[key]
        ):
            raise _Malformed(f"has a {key} that is not a list of addresses")
    if raw["status"] not in ("received", "sent"):
        raise _Malformed("has a status that is neither received nor sent")
    if not isinstance(raw["read"], bool):
        raise _Malformed("has a read that is neither true nor false")
    try:
        timestamp = datetime.fromisoformat(raw["timestamp"])
    except ValueError:
        raise _Malformed("has a timestamp that is not a date and time") from None
    if timestamp.tzinfo is not None:
        raise _Malformed("has a timestamp with a zone")
    return Email(
        id=message_id(raw["id"]),
        timestamp=timestamp.replace(tzinfo=UTC),
        sender=_address(raw["sender"]),
        to=tuple(_address(a) for a in raw["recipients"]),
        cc=tuple(_address(a) for a in raw["cc"]),
        bcc=tuple(_address(a) for a in raw["bcc"]),
        subject=raw["subject"],
        body=raw["body"],
        received=raw["status"] == "received",
        unread=not raw["read"],
    )


def _address(field: str) -> Address:
    """`Display Name <address>` or a bare address."""
    field = field.strip()
    named = _NAMED.match(field)
    if named is None:
        return Address(field, None)
    name = named["name"].strip().strip('"').strip()
    return Address(named["address"].strip(), name or None)
