"""The user's email drafts: `draft_email`, `list_drafts`, `update_draft`,
`delete_draft`.

Reading and marking mail is not here: the mail tools (`find_emails`, `read_email`,
`mark_emails`) are made in the door from the Gmail server's results
(`mcp/shapers/gmail.py`), served by the user's Gmail server, or by the Gmail double
over the demo mailbox until one is connected (`mcp/demo.py`).

Saving, changing or deleting a draft can be undone, so in a chat it asks first only
where `agent.engine` says. Only the user can send it. Drafts live in the `drafts` table
(see `store.init_db`). Mail shows them on a tab of their own, where the person edits or
deletes one by hand (`assistant.mail_view`); a draft's ref there, and on the question
asked before it is changed, is `draft_ref`. In a chat turn `list_drafts` shows that tab
and tells the model how many, and `draft_email` and `update_draft` open the draft they
wrote there.
"""

from assistant import clock
from assistant.agent import security
from assistant.app_view import Ref
from assistant.tools import approval_guard, store
from assistant.tools.tool import Card, Failure, Row, Tool, ToolResult, not_shown, turn

SHOWN = 20  # the longest drafts list given back whole
DRAFT = "draft"  # the kind of a draft's ref
NO_DRAFTS = "No drafts."


def draft_ref(draft_id: int) -> Ref:
    """A draft as the page and a question name it: its kind, and ``draft-<id>``, an id
    that is never a Gmail conversation's."""
    return Ref(DRAFT, f"{DRAFT}-{draft_id}")


# ---------- drafts ----------


def _head(recipient: str, subject: str) -> str:
    """The one-line header of the results."""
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
            "SELECT id,recipient,subject,body,reply_to,changed,approval_version, "
            "send_attempt IS NOT NULL AS sending FROM drafts WHERE id=?",
            (did,),
        ).fetchone()


def _existing(draft_id):
    """The draft `draft_id` names. An id that is no draft is a `Failure`."""
    row = _row(draft_id)
    if row is None:
        raise Failure(f"No draft with id {draft_id}.")
    if row["sending"]:
        raise Failure("Check the send of this draft in Mail before changing it.")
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


def _card_draft(args: dict) -> Card:
    """Preview exactly the fields that would be saved, including the full body."""
    recipient = _address(args["to"])
    subject, body = _filled(args["subject"], args["body"])
    link = _reply_link(recipient, subject, args.get("reply_to"))
    approval_guard.bind("draft_email", None, recipient, subject, body, link)
    return Card(
        kind="draft",
        title="Save this draft?",
        action="Save draft",
        rows=(Row("To", recipient), Row("Subject", subject), Row("Text", body)),
        note="Only you can send it.",
        done="Draft saved",
        not_done="Draft not saved",
        failed="Couldn't save the draft",
    )


def _shown(said: str, draft_id: int) -> str | ToolResult:
    """What `draft_email` and `update_draft` give back: in a chat turn, `said` with the
    draft opened on the screen (`mail_view.opened_draft`); else `said`."""
    if turn() is None:
        return said
    from assistant import mail_view  # it reads this module: not at import

    return mail_view.opened_draft(said, draft_id)


def _reply_link(to: str, subject: str, given: str | None) -> str | None:
    """The conversation the draft answers, decided by code (`mail_view.reply_link`)."""
    from assistant import mail_view  # it reads this module: not at import

    return mail_view.reply_link(to, subject, given)


def _kept_link(reply_to: str | None, subject: str) -> str | None:
    """The conversation a draft answers once its subject changes to `subject`
    (`mail_view.kept_link`)."""
    from assistant import mail_view  # it reads this module: not at import

    return mail_view.kept_link(reply_to, subject)


def _draft_email(
    to: str, subject: str, body: str, reply_to: str | None = None
) -> str | ToolResult:
    recipient, (subject, body) = _address(to), _filled(subject, body)
    reply_to = _reply_link(recipient, subject, reply_to)
    approval_guard.bind("draft_email", None, recipient, subject, body, reply_to)
    with store.connect() as conn:
        did = conn.execute(
            "INSERT INTO drafts (recipient,subject,body,reply_to,changed) "
            "VALUES (?,?,?,?,?)",
            (recipient, subject, body, reply_to, clock.now().isoformat()),
        ).lastrowid
    said = f"Draft #{did} saved, not sent. {_head(recipient, subject)}\n\n{body}"
    return _shown(said, did)


# ---------- list ----------


def block(row) -> str:
    """A stored draft as `list_drafts` gives it: its id, whom it is to, its subject and
    the day it was changed, then its text."""
    return _draft_header(row) + row["body"]


def _draft_header(row) -> str:
    return (
        f"#{row['id']} · {_head(row['recipient'], row['subject'])} · "
        f"changed {str(row['changed'])[:10]}\n"
    )


def _list_drafts() -> str | ToolResult:
    """The drafts: in a chat turn, the Drafts tab shown to the person, the model told
    how many (`mail_view.receipt`); else as text, each `block`."""
    if turn() is not None:
        from assistant import mail_view  # it reads this module: not at import

        return mail_view.receipt()
    rows = drafts()
    if not rows:
        return NO_DRAFTS
    blocks = [block(r) for r in rows]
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
        raise Failure("Nothing to change: give a new recipient, subject or text.")
    new_recipient = _address(to) if to is not None else row["recipient"]
    new_subject = row["subject"]
    new_body = row["body"]
    if subject is not None or body is not None:
        # A model can echo the exact list heading along with its revision.
        # Remove only our own prefix, before both preview and approval binding.
        if isinstance(body, str) and body.lstrip().startswith(f"#{row['id']} · "):
            header = _draft_header(row)
            if not row["body"].startswith(header):
                body = body.lstrip().removeprefix(header)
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


def _settle_update(args: dict, waiting: dict | None) -> tuple[str, dict]:
    """A change of a draft that is not saved yet corrects its question
    (`which.Corrects`)."""
    from assistant.tools import which  # it reads what the apps show: not at import

    return which.DRAFT_CHANGE.settle(args, waiting)


def _check_update(
    draft_id, to: str | None = None, subject: str | None = None, body: str | None = None
) -> None:
    _change(draft_id, to, subject, body)


def _bind_update(row, columns: dict) -> None:
    """Resolve the reply thread for the preview and again before writing."""
    if "recipient" in columns:  # a reply to one person is not a reply to another
        columns["reply_to"] = _reply_link(
            columns["recipient"], columns.get("subject", row["subject"]), None
        )
    if "subject" in columns:  # another subject is a new email, as in Gmail
        columns["reply_to"] = _kept_link(
            columns.get("reply_to", row["reply_to"]), columns["subject"]
        )
    approval_guard.bind(
        "update_draft",
        row,
        *(
            columns.get(key, row[key])
            for key in ("recipient", "subject", "body", "reply_to")
        ),
    )


def _update_draft(
    draft_id, to: str | None = None, subject: str | None = None, body: str | None = None
) -> str | ToolResult:
    row, columns, changes = _change(draft_id, to, subject, body)
    _bind_update(row, columns)
    with store.connect() as conn:
        written = conn.execute(
            f"UPDATE drafts SET {', '.join(f'{c}=?' for c in columns)} "
            "WHERE id=? AND approval_version=? AND send_attempt IS NULL",
            [*columns.values(), row["id"], row["approval_version"]],
        ).rowcount
        if not written:
            raise Failure("The draft changed or is being sent. Check it in Mail.")
    now = {**dict(row), **columns}
    said = (
        f"Draft #{row['id']} changed ({', '.join(changes)}), not sent. "
        f"{_head(now['recipient'], now['subject'])}\n\n{now['body']}"
    )
    return _shown(said, row["id"])


def _card_update(args: dict) -> Card:
    """The question before a draft is changed: the draft as it will be, each value that
    changes with what it is now; a yes acts on that draft (`refs`)."""
    row, columns, _ = _change(
        args.get("draft_id"), args.get("to"), args.get("subject"), args.get("body")
    )

    _bind_update(row, columns)

    def shown(label: str, column: str) -> Row:
        was = row[column] if column in columns else None
        return Row(label, columns.get(column, row[column]), was)

    return Card(
        kind="draft",
        title="Change this draft?",
        action="Change draft",
        rows=(
            shown("To", "recipient"),
            shown("Subject", "subject"),
            shown("Text", "body"),
        ),
        note=None,
        done="Draft changed",
        not_done="Not changed",
        failed="Couldn't change the draft",
        refs=(draft_ref(row["id"]),),
    )


# ---------- delete ----------


def _check_delete(draft_id) -> None:
    _existing(draft_id)


def _card_delete(args: dict) -> Card:
    """The question before a draft is deleted: whom it is to, and its subject; a yes acts
    on that draft (`refs`)."""
    row = _existing(args.get("draft_id"))
    approval_guard.bind("delete_draft", row)
    return Card(
        kind="draft",
        title="Delete this draft?",
        action="Delete draft",
        rows=(Row("To", row["recipient"]), Row("Subject", row["subject"])),
        note=None,
        done="Draft deleted",
        not_done="Not deleted",
        failed="Couldn't delete the draft",
        refs=(draft_ref(row["id"]),),
    )


def _delete_draft(draft_id) -> ToolResult:
    row = _existing(draft_id)
    approval_guard.bind("delete_draft", row)
    with store.connect() as conn:
        deleted = conn.execute(
            "DELETE FROM drafts WHERE id=? AND approval_version=? AND send_attempt IS NULL",
            (row["id"], row["approval_version"]),
        ).rowcount
        if not deleted:
            raise Failure("The draft changed or is being sent. Check it in Mail.")
    return ToolResult(
        f"Deleted draft #{row['id']} ({_head(row['recipient'], row['subject'])}).",
        data={"changed": [draft_ref(row["id"])]},
    )


# ---------- the menu entries ----------

_DRAFT_ID = {
    "type": "integer",
    "description": "The draft's id.",
}

draft_email = Tool(
    name="draft_email",
    description="Write an email as a draft. Nothing is sent: the user reads the draft "
    "and sends it themselves. Use for any request to write, reply to or send an email.",
    parameters={
        "type": "object",
        "properties": {
            "to": {
                "type": "string",
                "description": "Recipient's address. With only a name, find the "
                "address first (find_emails for their email, or find_people): do "
                "not ask the user for it.",
            },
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
    undo=True,
    card=_card_draft,
    check=_check_draft,
)

list_drafts = Tool(
    name="list_drafts",
    description="List the user's email drafts with their full text, newest first.",
    parameters={"type": "object", "properties": {}},
    run=_list_drafts,
    asks=False,
)

update_draft = Tool(
    name="update_draft",
    description="Change a draft's recipient, subject or text. Give only what changes. "
    "Asked to make a draft shorter, longer, or to reword it: call this with the whole "
    "new text. The draft only changes when this is called.",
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
    destroys=True,
    undo=True,
    card=_card_update,
    check=_check_update,
    settle=_settle_update,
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
    deletes=True,
    undo=True,
    card=_card_delete,
    check=_check_delete,
)
