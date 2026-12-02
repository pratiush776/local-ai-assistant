"""The user's mailbox and drafts: `search_emails`, `get_unread_emails`, `get_email`,
and `draft_email`, `list_drafts`, `update_draft`, `delete_draft`.

In production, email is reached through a THIRD-PARTY email service (e.g. Gmail:
search/read/labels/drafts, no direct send) that holds the OAuth tokens and does the
provider-side search; the local inbox.json is that service's stand-in. So its content is
untrusted third-party data (the read tools declare `outside_text`), and we do NOT invest
in the local search internals: a real provider searches server-side.

The assistant never sends. It writes drafts the user reads and sends themselves. Writing
a draft is not sending, so it asks for no approval; deleting one destroys the user's data,
so it does. A draft is stored in the `drafts` table (see `store.init_db`).
"""

import json
from functools import lru_cache
from pathlib import Path

from assistant import clock
from assistant.agent import security
from assistant.tools import store
from assistant.tools.tool import Failure, Tool, not_shown

INBOX = Path("data/assets/persona/inbox.json")

SHOWN = 20  # the longest drafts list given back whole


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
    bodies (the inbox is small), so one search answers most tasks. An address query also
    matches mail that person sent or received (the headers `messages_with` reads), which a
    subject/body scan never sees — so once People resolves someone to an address, searching
    for it finds their correspondence.

    FROZEN on purpose: a real third-party email service (Gmail) does the search
    server-side, so this substring matcher is only a stand-in — we don't harden its
    ranking. What matters is that its output is untrusted third-party content."""
    q = query.lower()
    hits = {
        e["id"]: e
        for e in inbox()
        if q in e["subject"].lower() or q in e["body"].lower()
    }
    if "@" in query:
        for e in messages_with(query):
            hits.setdefault(e["id"], e)
    if not hits:
        return f"No emails match '{query}'."
    found = sorted(hits.values(), key=lambda e: e["timestamp"], reverse=True)
    return "\n\n".join(format_email(e) for e in found)


def _addresses_on(e: dict) -> set[str]:
    """Every address on an email — sender and all recipients — lower-cased; the same
    header fields the trust list reads."""
    found: set[str] = set()
    for field in ("sender", "recipients", "cc", "bcc"):
        value = e.get(field) or []
        for part in value if isinstance(value, list) else [value]:
            found.update(a.lower() for a in security.addresses(str(part)))
    return found


def messages_with(address: str) -> list[dict]:
    """Every email the person at `address` is on — as sender or as a recipient — newest-first.

    People resolves a saved person to this exact address, then this finds their
    correspondence. The address lives in the headers, which keyword search over subject and
    body never sees; this is the stand-in for a real provider's by-correspondent search."""
    key = address.strip().lower()
    hits = [e for e in inbox() if key in _addresses_on(e)]
    hits.sort(key=lambda e: e["timestamp"], reverse=True)
    return hits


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


# ---------- drafts ----------


def _head(recipient: str, subject: str) -> str:
    """The one-line header the results and previews share."""
    return f"To: {recipient} · Subject: {subject}"


def _address(value: object) -> str:
    """`value` as a recipient address. A value with no email address in it is a
    `Failure` — nothing is sent, so the address is not checked against any contact
    list, only that it looks like an address at all."""
    text = str(value)
    if not security.addresses(text):
        raise Failure(f"'{text}' is not an email address.")
    return text


def _filled(subject: object, body: object) -> tuple[str, str]:
    """The subject and body as stored, their end spaces cut. An empty one is a
    `Failure`."""
    s, b = str(subject).strip(), str(body).strip()
    if not s or not b:
        raise Failure("A draft needs a subject and a text.")
    return s, b


def _row(draft_id):
    """The draft `draft_id` names (coerced from whatever the model passed), or None."""
    try:
        did = int(draft_id)
    except (TypeError, ValueError):
        return None
    with store.connect() as conn:
        return conn.execute(
            "SELECT id,recipient,subject,body,reply_to,changed FROM drafts WHERE id=?",
            (did,),
        ).fetchone()


def _existing(draft_id):
    """The draft `draft_id` names. An id that is no draft is a `Failure`."""
    row = _row(draft_id)
    if row is None:
        raise Failure(f"No draft with id {draft_id}.")
    return row


def drafts() -> list[dict]:
    """Every draft as a row, newest change first — for the GUI's drafts list."""
    with store.connect() as conn:
        rows = conn.execute(
            "SELECT id,recipient,subject,body,reply_to,changed FROM drafts "
            "ORDER BY changed DESC, id DESC"
        ).fetchall()
    return [dict(r) for r in rows]


# ---------- draft ----------


def _check_draft(to: str, subject: str, body: str, reply_to: str | None = None) -> None:
    _address(to)
    _filled(subject, body)


def _draft_email(to: str, subject: str, body: str, reply_to: str | None = None) -> str:
    recipient, (subject, body) = _address(to), _filled(subject, body)
    with store.connect() as conn:
        did = conn.execute(
            "INSERT INTO drafts (recipient,subject,body,reply_to,changed) "
            "VALUES (?,?,?,?,?)",
            (recipient, subject, body, reply_to, clock.now().isoformat()),
        ).lastrowid
    return f"Draft #{did} saved, not sent. {_head(recipient, subject)}\n\n{body}"


# ---------- list ----------


def _list_drafts() -> str:
    rows = drafts()
    if not rows:
        return "No drafts."
    blocks = [
        f"#{r['id']} · {_head(r['recipient'], r['subject'])} · "
        f"changed {str(r['changed'])[:10]}\n{r['body']}"
        for r in rows
    ]
    if len(blocks) <= SHOWN:
        return "\n\n".join(blocks)
    left = len(blocks) - SHOWN
    shown = "\n\n".join(blocks[:SHOWN])
    return f"{shown}\n\n{not_shown(left, 'delete the ones that are finished')}"


# ---------- update ----------


def _change(
    draft_id, to: str | None, subject: str | None, body: str | None
) -> tuple[object, dict, list[str]]:
    """What a request changes in a stored draft: (the draft as it is, the columns to
    write, the changes in words). Each way it can not be done is a `Failure`, before
    anything is written."""
    row = _existing(draft_id)
    if to is None and subject is None and body is None:
        raise Failure("Nothing to change: give a new to, subject or body.")
    new_recipient = _address(to) if to is not None else row["recipient"]
    new_subject = row["subject"]
    new_body = row["body"]
    if subject is not None or body is not None:
        new_subject, new_body = _filled(
            subject if subject is not None else row["subject"],
            body if body is not None else row["body"],
        )
    columns, changes = {}, []
    if new_recipient != row["recipient"]:
        columns["recipient"] = new_recipient
        changes.append("recipient changed")
    if new_subject != row["subject"]:
        columns["subject"] = new_subject
        changes.append("subject changed")
    if new_body != row["body"]:
        columns["body"] = new_body
        changes.append("text changed")
    if not changes:
        raise Failure(f"Draft #{row['id']} already reads that way.")
    columns["changed"] = clock.now().isoformat()
    # Editing a draft makes it live again: the old-drafts sweep may ask about it afresh
    # once it has gone two weeks without a change.
    columns["asked"] = 0
    return row, columns, changes


def _check_update(
    draft_id, to: str | None = None, subject: str | None = None, body: str | None = None
) -> None:
    _change(draft_id, to, subject, body)


def _update_draft(
    draft_id, to: str | None = None, subject: str | None = None, body: str | None = None
) -> str:
    row, columns, changes = _change(draft_id, to, subject, body)
    with store.connect() as conn:
        conn.execute(
            f"UPDATE drafts SET {', '.join(f'{c}=?' for c in columns)} WHERE id=?",
            [*columns.values(), row["id"]],
        )
    now = {**dict(row), **columns}
    return (
        f"Draft #{row['id']} changed ({', '.join(changes)}), not sent. "
        f"{_head(now['recipient'], now['subject'])}\n\n{now['body']}"
    )


def _preview(args: dict) -> str | None:
    """The draft a request would change or delete, as it is now, or None."""
    row = _row(args.get("draft_id"))
    if row is None:
        return None
    return f"#{row['id']} {_head(row['recipient'], row['subject'])}\n\n{row['body']}"


# ---------- delete ----------


def _check_delete(draft_id) -> None:
    _existing(draft_id)


def _delete_draft(draft_id) -> str:
    row = _existing(draft_id)
    with store.connect() as conn:
        conn.execute("DELETE FROM drafts WHERE id=?", (row["id"],))
    return f"Deleted draft #{row['id']} ({_head(row['recipient'], row['subject'])})."


# ---------- the menu entries ----------

_DRAFT_ID = {
    "type": "integer",
    "description": "Its id: the number after '#' in list_drafts.",
}

search_emails = Tool(
    name="search_emails",
    description="Search the mailbox by keyword across subject and body, or by a person's "
    "email address to find the mail they sent or received; returns matching emails (with "
    "their full bodies), newest-first.",
    parameters={
        "type": "object",
        "properties": {"query": {"type": "string"}},
        "required": ["query"],
    },
    run=_search_emails,
    asks=False,
    outside_text=True,
)

get_unread_emails = Tool(
    name="get_unread_emails",
    description="List all of the user's unread emails, newest-first.",
    parameters={"type": "object", "properties": {}},
    run=_get_unread_emails,
    asks=False,
    outside_text=True,
)

get_email = Tool(
    name="get_email",
    description="Retrieve one full email by its id from the user's mailbox.",
    parameters={
        "type": "object",
        "properties": {"email_id": {"type": "string"}},
        "required": ["email_id"],
    },
    run=_get_email,
    asks=False,
    outside_text=True,
)

draft_email = Tool(
    name="draft_email",
    description="Write an email as a draft. Nothing is sent: the user reads the draft "
    "and sends it themselves. Use for any request to write, reply to or send an email.",
    parameters={
        "type": "object",
        "properties": {
            "to": {"type": "string", "description": "Recipient's address."},
            "subject": {"type": "string", "description": "Subject line."},
            "body": {"type": "string", "description": "The whole text."},
            "reply_to": {
                "type": "string",
                "description": "Id of the email this answers, when it is a reply.",
            },
        },
        "required": ["to", "subject", "body"],
    },
    run=_draft_email,
    asks=False,
    check=_check_draft,
)

list_drafts = Tool(
    name="list_drafts",
    description="List the user's email drafts with their full text, newest first.",
    parameters={"type": "object", "properties": {}},
    run=_list_drafts,
    asks=False,
)

# It overwrites: the old recipient, subject or text is gone once it runs. It asks for
# no approval in a clean turn, but `destroys` makes the loop ask — with the warning —
# in a turn that has read text written by others.
update_draft = Tool(
    name="update_draft",
    description="Change a draft's recipient, subject or text. Give only what changes.",
    parameters={
        "type": "object",
        "properties": {
            "draft_id": _DRAFT_ID,
            "to": {"type": "string", "description": "New recipient's address."},
            "subject": {"type": "string", "description": "New subject line."},
            "body": {"type": "string", "description": "The whole new text."},
        },
        "required": ["draft_id"],
    },
    run=_update_draft,
    asks=False,
    destroys=True,
    preview=_preview,
    check=_check_update,
)

delete_draft = Tool(
    name="delete_draft",
    description="Delete a draft for good. Only when the user asks to delete or discard it.",
    parameters={
        "type": "object",
        "properties": {"draft_id": _DRAFT_ID},
        "required": ["draft_id"],
    },
    run=_delete_draft,
    destroys=True,
    preview=_preview,
    check=_check_delete,
)
