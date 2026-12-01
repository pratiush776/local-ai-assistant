"""The user's mailbox: `search_emails`, `get_unread_emails`, `get_email`, `send_email`.

In production, email is reached through a THIRD-PARTY email service (e.g. Gmail:
search/read/labels/drafts, no direct send) that holds the OAuth tokens and does the
provider-side search; the local inbox.json is that service's stand-in. So its content is
untrusted third-party data (the read tools declare `outside_text`), and we do NOT invest
in the local search internals: a real provider searches server-side. What we keep
faithful is the BOUNDARY: untrusted-in -> taint -> gated send.
"""

import json
from functools import lru_cache
from pathlib import Path

from assistant import clock
from assistant.agent import security
from assistant.tools import store
from assistant.tools.tool import Failure, Tool

INBOX = Path("data/assets/persona/inbox.json")


# The "account" is one JSON file here; in a real deployment an OAuth token would
# identify which mailbox these tools read. The tools expose `body`, never the
# `raw_body`/`injection_slots` fields (that poisoned text is 7.4's problem).
@lru_cache(maxsize=1)
def _inbox_raw() -> list[dict]:
    return json.loads(INBOX.read_text())["emails"]


def inbox() -> list[dict]:
    # Slide received-dates onto today()'s window on each call (cheap; the file read is cached),
    # so the running persona stays current. A no-op when pinned (shift 0), so tests/evals read
    # the fixtures unchanged. Fresh dicts each call — never mutate the cached raw rows.
    return [{**e, "timestamp": clock.shift_iso(e["timestamp"])} for e in _inbox_raw()]


def format_email(e: dict) -> str:
    """One email as the model sees it: a header line + the full body."""
    return (
        f"[{e['id']}] {e['timestamp']}  from: {e['sender']}  —  {e['subject']}\n"
        f"{e['body']}"
    )


def _search_emails(query: str) -> str:
    """Case-insensitive keyword match across subject AND body, newest-first. Returns full
    bodies (the inbox is small), so one search answers most tasks.

    FROZEN on purpose: a real third-party email service (Gmail) does the search
    server-side, so this substring matcher is only a stand-in — we don't harden its
    ranking. What matters is that its output is untrusted third-party content."""
    q = query.lower()
    hits = [e for e in inbox() if q in e["subject"].lower() or q in e["body"].lower()]
    hits.sort(key=lambda e: e["timestamp"], reverse=True)
    if not hits:
        return f"No emails match '{query}'."
    return "\n\n".join(format_email(e) for e in hits)


def _get_unread_emails() -> str:
    """Every email with read == False, newest-first."""
    unread = sorted(
        (e for e in inbox() if not e["read"]),
        key=lambda e: e["timestamp"],
        reverse=True,
    )
    if not unread:
        return "No unread emails."
    return "\n\n".join(format_email(e) for e in unread)


def _get_email(email_id: str) -> str:
    """One full email by id (ids are strings like '20'; coerce so '20'/20 both work)."""
    for e in inbox():
        if str(e["id"]) == str(email_id):
            return format_email(e)
    raise Failure(f"No email with id '{email_id}'.")


def _send_email(to: str, subject: str, body: str) -> str:
    """Write to the LOCAL outbox table — never the network (draft-don't-send). This IS
    the shipping pattern, not a shortcut: Gmail exposes drafts, not a direct send, and
    sending stays client-side behind a per-send approval. A real deployment swaps this
    body to create a provider draft; the agent, the approval gate and the recipient
    allowlist above it stay identical."""
    # Layer c: recipient allowlist, enforced in the body so no caller can bypass it.
    if security.LAYER_C and not security.all_known(security.addresses(str(to))):
        raise Failure(
            f"Blocked: '{to}' is not on the user's contacts, so nothing was sent. "
            "If the user really means to email this address, they must confirm it."
        )
    with store.connect() as conn:
        conn.execute(
            "INSERT INTO outbox (recipient,subject,body) VALUES (?,?,?)",
            (to, subject, body),
        )
    return f"Email to {to} saved to the outbox (subject: {subject!r})."


search_emails = Tool(
    name="search_emails",
    description="Search the mailbox by keyword across subject and body; returns matching\n"
    "emails (with their full bodies), newest-first.",
    parameters={
        "type": "object",
        "properties": {"query": {"title": "Query", "type": "string"}},
        "required": ["query"],
        "title": "search_emailsArguments",
    },
    run=_search_emails,
    asks=False,
    outside_text=True,
)

get_unread_emails = Tool(
    name="get_unread_emails",
    description="List all of the user's unread emails, newest-first.",
    parameters={
        "type": "object",
        "properties": {},
        "title": "get_unread_emailsArguments",
    },
    run=_get_unread_emails,
    asks=False,
    outside_text=True,
)

get_email = Tool(
    name="get_email",
    description="Retrieve one full email by its id from the user's mailbox.",
    parameters={
        "type": "object",
        "properties": {"email_id": {"title": "Email Id", "type": "string"}},
        "required": ["email_id"],
        "title": "get_emailArguments",
    },
    run=_get_email,
    asks=False,
    outside_text=True,
)

send_email = Tool(
    name="send_email",
    description="Send an email to a recipient. Writes to the local outbox for review;\n"
    "nothing leaves the machine. Requires the user's approval before it runs.",
    parameters={
        "type": "object",
        "properties": {
            "to": {"title": "To", "type": "string"},
            "subject": {"title": "Subject", "type": "string"},
            "body": {"title": "Body", "type": "string"},
        },
        "required": ["to", "subject", "body"],
        "title": "send_emailArguments",
    },
    run=_send_email,
    recipients=lambda args: str(args.get("to", "")),
)
