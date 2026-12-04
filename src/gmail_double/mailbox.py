"""The mailbox file, read once: each email becomes one `Email`, newest first.

The file is `{"account_email": ..., "emails": [...]}`; `account_email`, the owner's
address, is optional. Each email needs the keys in `REQUIRED` and exactly one of
`body` and `html`. These keys are optional:

- `body`: the text of a plain email, as written.
- `html`: the parts of an HTML email (marketing mail), one paragraph each, in order:
  `{"text": "words", "link": "https://..."}` is words, linked when `link` is given;
  `{"image": "Alt text", "link": "https://..."}` is an image, linked when `link` is
  given. What Google converts it to is made by `tools`.
- `thread`: any text; emails with the same `thread` are one conversation. An email
  without it is a conversation of its own.
- `category`: one of `CATEGORIES`, the inbox tab the email sits under.
- `starred`: true or false (false when absent).
- `attachments`: `[{"filename": "plan.pdf", "mimeType": "application/pdf"}]`.

A sender or recipient written `Display Name <address>` carries that display name. Any
other key on an email (the demo file's `raw_body` and `injection_slots`) is not read, so
it can never be served.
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
    "status",
    "read",
)
CATEGORIES = ("personal", "social", "promotions", "updates", "forums")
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
class Part:
    """One paragraph of an HTML email: words, or an image's alt text."""

    text: str
    image: bool
    link: str | None


@dataclass(frozen=True)
class Attachment:
    filename: str
    mime_type: str


@dataclass(frozen=True)
class Email:
    id: str  # the message's id
    conversation: str  # emails with the same value are one conversation
    timestamp: datetime  # UTC, as written in the file
    sender: Address
    to: tuple[Address, ...]
    cc: tuple[Address, ...]
    bcc: tuple[Address, ...]
    subject: str
    # The readable text: a plain email's text as written; an HTML email's words, one
    # paragraph for each part that is not an image.
    body: str
    html: tuple[Part, ...]  # empty for a plain email
    received: bool  # False for mail the owner sent
    unread: bool
    starred: bool
    category: str | None
    attachments: tuple[Attachment, ...]

    @property
    def recipients(self) -> tuple[Address, ...]:
        return self.to + self.cc + self.bcc

    @property
    def addresses(self) -> tuple[Address, ...]:
        return (self.sender, *self.recipients)


@dataclass(frozen=True)
class Mailbox:
    owner: str | None  # the owner's address, when the file names it
    emails: list[Email]  # newest first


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

    def now(self) -> datetime:
        """The present moment where dates are served: the wall clock, on the pinned
        day when there is one."""
        clock = wall_clock_now()
        if self.today is None:
            return clock
        return datetime.combine(self.today, clock.timetz())


def wall_clock_today() -> date:
    return date.today()


def wall_clock_now() -> datetime:
    return datetime.now(UTC)


def load(path: Path) -> Mailbox:
    """The owner and every email in the file, newest first. Raises `MailboxError`."""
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
    owner = data.get("account_email")
    if owner is not None and (not isinstance(owner, str) or not owner.strip()):
        raise MailboxError(
            f"The mailbox file {path} has an account_email that is empty or not text."
        )
    # newest first; emails written at the same moment keep the file's order
    emails.sort(key=lambda pair: (-pair[0].timestamp.timestamp(), pair[1]))
    return Mailbox(owner and owner.strip(), [email for email, _ in emails])


def _email(raw: object) -> Email:
    if not isinstance(raw, dict):
        raise _Malformed("is not an object")
    missing = [key for key in REQUIRED if key not in raw]
    if "body" not in raw and "html" not in raw:
        missing.append("body")
    if missing:
        raise _Malformed(f"has no {', '.join(missing)}")
    if "body" in raw and "html" in raw:
        raise _Malformed("has both a body and an html")
    for key in ("id", "timestamp", "sender", "subject", "body", "thread"):
        if key in raw and not isinstance(raw[key], str):
            raise _Malformed(f"has a {key} that is not text")
    for key in ("recipients", "cc", "bcc"):
        if not isinstance(raw[key], list) or not all(
            isinstance(a, str) for a in raw[key]
        ):
            raise _Malformed(f"has a {key} that is not a list of addresses")
    if raw["status"] not in ("received", "sent"):
        raise _Malformed("has a status that is neither received nor sent")
    for key in ("read", "starred"):
        if key in raw and not isinstance(raw[key], bool):
            raise _Malformed(f"has a {key} that is neither true nor false")
    if "category" in raw and raw["category"] not in CATEGORIES:
        raise _Malformed(f"has a category that is not one of {', '.join(CATEGORIES)}")
    try:
        timestamp = datetime.fromisoformat(raw["timestamp"])
    except ValueError:
        raise _Malformed("has a timestamp that is not a date and time") from None
    if timestamp.tzinfo is not None:
        raise _Malformed("has a timestamp with a zone")
    html = _html(raw["html"]) if "html" in raw else ()
    body = (
        raw["body"]
        if "body" in raw
        else "\n\n".join(p.text for p in html if not p.image)
    )
    return Email(
        id=message_id(raw["id"]),
        conversation=raw.get("thread", f"email:{raw['id']}"),
        timestamp=timestamp.replace(tzinfo=UTC),
        sender=_address(raw["sender"]),
        to=tuple(_address(a) for a in raw["recipients"]),
        cc=tuple(_address(a) for a in raw["cc"]),
        bcc=tuple(_address(a) for a in raw["bcc"]),
        subject=raw["subject"],
        body=body,
        html=html,
        received=raw["status"] == "received",
        unread=not raw["read"],
        starred=raw.get("starred", False),
        category=raw.get("category"),
        attachments=_attachments(raw.get("attachments", [])),
    )


def _html(parts: object) -> tuple[Part, ...]:
    if not isinstance(parts, list) or not parts:
        raise _Malformed("has an html that is not a list of parts")
    found = []
    for part in parts:
        if not isinstance(part, dict) or len({"text", "image"} & set(part)) != 1:
            raise _Malformed("has an html part that is neither a text nor an image")
        unknown = set(part) - {"text", "image", "link"}
        if unknown:
            raise _Malformed(f"has an html part with {', '.join(sorted(unknown))}")
        image = "image" in part
        text, link = part["image" if image else "text"], part.get("link")
        if not isinstance(text, str) or not text.strip():
            raise _Malformed("has an html part with no words")
        if link is not None and (
            not isinstance(link, str) or not link.startswith(("https://", "http://"))
        ):
            raise _Malformed("has an html part whose link is not a web address")
        found.append(Part(text.strip(), image, link))
    return tuple(found)


def _attachments(attachments: object) -> tuple[Attachment, ...]:
    if not isinstance(attachments, list):
        raise _Malformed("has attachments that are not a list")
    found = []
    for attachment in attachments:
        if (
            not isinstance(attachment, dict)
            or set(attachment) != {"filename", "mimeType"}
            or not all(isinstance(v, str) and v for v in attachment.values())
        ):
            raise _Malformed("has an attachment that is not a filename and mimeType")
        found.append(Attachment(attachment["filename"], attachment["mimeType"]))
    return tuple(found)


def _address(field: str) -> Address:
    """`Display Name <address>` or a bare address."""
    field = field.strip()
    named = _NAMED.match(field)
    if named is None:
        return Address(field, None)
    name = named["name"].strip().strip('"').strip()
    return Address(named["address"].strip(), name or None)
