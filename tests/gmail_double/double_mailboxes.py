"""Mailbox files for the double's tests, written into a test's temporary folder."""

import json
from pathlib import Path

from gmail_double.mailbox import Dates, load
from gmail_double.tools import Double

DEMO = (
    Path(__file__).resolve().parents[2] / "data" / "assets" / "persona" / "inbox.json"
)
# A small mailbox of the kinds of mail Google's server was seen serving.
SYNTHETIC = Path(__file__).resolve().parent / "synthetic_mailbox.json"
OWNER = "owner@example.com"


def raw(
    file_id: str,
    *,
    timestamp: str = "2024-05-10T09:00:00",
    sender: str = "Ann Example <ann@example.com>",
    recipients: tuple[str, ...] = (OWNER,),
    cc: tuple[str, ...] = (),
    bcc: tuple[str, ...] = (),
    subject: str = "Hello",
    body: str = "Hello there.",
    status: str = "received",
    read: bool = True,
    **extra,
) -> dict:
    """One email in the mailbox file's shape."""
    return {
        "id": file_id,
        "timestamp": timestamp,
        "sender": sender,
        "recipients": list(recipients),
        "cc": list(cc),
        "bcc": list(bcc),
        "subject": subject,
        "body": body,
        "status": status,
        "read": read,
        **extra,
    }


def write(folder: Path, emails: list[dict], name: str = "mailbox.json") -> Path:
    path = folder / name
    path.write_text(json.dumps({"account_email": OWNER, "emails": emails}))
    return path


def double(folder: Path, emails: list[dict], dates: Dates | None = None) -> Double:
    """A double over `emails`; dates as written unless `dates` says otherwise."""
    return Double(load(write(folder, emails)), dates)
