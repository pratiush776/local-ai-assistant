"""The Inbox tab: the threads background jobs started (`jobs.inbox`).

One list, newest first, each with what it needs: a decision, or nothing (done, declined,
stopped, approved with no result recorded). Selecting one shows what it was about (a
suggestion's email subject and evidence phrase), the conversation as it was shown, and,
when a write waits, its approval card with Approve and Deny (`inbox.decide`). Open in
chat (wired by `chat.wire`) carries the thread on in the chat.

Everything shown comes from the record; a job's text can hold a stranger's words, so
all of it is escaped.
"""

from html import escape

import gradio as gr

from ..agent import engine
from ..jobs import inbox
from ..storage import APP_DB_PATH
from .turn_view import approval_text

# Where the conversations live. Read at each call, so a test can point the panel at a
# scratch database.
DB_PATH = APP_DB_PATH

TAINTED = "⚠ this job read untrusted content before proposing this"


def _status_of(item: inbox.Item) -> str:
    if item.waiting is not None:
        return "needs your decision"
    if any(d["approved"] and d["ok"] is None for d in item.decisions) or any(
        d["result"] == engine.UNCERTAIN_AFTER_APPROVAL for d in item.decisions
    ):
        return "approved, result unknown"
    if item.stopped:
        return f"stopped: {item.stopped}"
    if any(not d["approved"] for d in item.decisions):
        return "declined"
    return "done"


def _label(item: inbox.Item) -> str:
    when = item.last_at[5:16].replace("T", " ")
    return f"{item.title} · {when} · {_status_of(item)}"


def _card(waiting: dict) -> str:
    warnings = list(waiting["warnings"])
    if waiting["tainted"] and not warnings:
        warnings.append(TAINTED)
    return approval_text(
        waiting["name"],
        waiting["args"],
        warnings=warnings,
        preview=waiting["preview"],
        replaces=waiting["replaces"],
    )


def _detail(item: inbox.Item | None) -> str:
    if item is None:
        return ""
    parts = ["<div class='inbox-detail'>"]
    if item.about:
        parts.append(
            "<div class='inbox-about'>From the email "
            f"<b>{escape(str(item.about.get('subject', '')))}</b>: "
            f"“{escape(str(item.about.get('evidence', '')))}”</div>"
        )
    for message in engine.history(item.thread_id, db_path=DB_PATH):
        text = escape(message["content"])
        if message["role"] == "user":
            parts.append(
                f"<details class='inbox-msg'><summary>The job's message</summary>"
                f"<pre>{text}</pre></details>"
            )
        else:
            parts.append(f"<pre class='inbox-msg'>{text}</pre>")
    if item.waiting is not None:
        parts.append(f"<pre class='inbox-action'>{escape(_card(item.waiting))}</pre>")
    parts.append("</div>")
    return "".join(parts)


def load_inbox(selected: str | None = None, message: str = ""):
    """Refresh the list, keeping the selection while its thread is listed. Returns
    updates for (list, detail, Approve/Deny row, Open in chat, status)."""
    items = inbox.items(db_path=DB_PATH)
    item = next((i for i in items if i.thread_id == selected), None)
    return (
        gr.update(
            choices=[(_label(i), i.thread_id) for i in items],
            value=selected if item else None,
        ),
        gr.update(value=_detail(item), visible=item is not None),
        gr.update(visible=item is not None and item.waiting is not None),
        gr.update(visible=item is not None),
        gr.update(
            value=f"<p class='inbox-status'>{escape(message)}</p>",
            visible=bool(message),
        ),
    )


def _decide(selected: str | None, approved: bool):
    waiting = engine.pending_approval(selected, db_path=DB_PATH) if selected else None
    if waiting is None:
        return load_inbox(selected, "Nothing is waiting for a decision there.")
    try:
        outcome = inbox.decide(
            selected, waiting["request_id"], approved, db_path=DB_PATH
        )
    except engine.ApprovalError:
        return load_inbox(selected, "That was already decided.")
    if outcome.get("busy"):
        return load_inbox(selected, "That thread is busy. Nothing was decided.")
    name = outcome["name"]
    if not approved:
        return load_inbox(selected, f"Declined: {name} was not run.")
    ran = "ran" if outcome["ok"] else "failed"
    return load_inbox(selected, f"Approved: {name} {ran}. {outcome['result']}")


def approve(selected: str | None):
    return _decide(selected, True)


def deny(selected: str | None):
    return _decide(selected, False)


CSS = """
#inbox-list .wrap { display: grid; gap: 8px; max-height: 200px; overflow-y: auto; }
.inbox-detail { font-size: 13px; }
.inbox-about { color: #60584c; margin-bottom: 6px; }
.inbox-msg, .inbox-action { background: #fffdf9; border: 1px solid #e2dbcf;
    border-radius: 8px; padding: 8px; white-space: pre-wrap; font-size: 12px; }
.inbox-status { color: #60584c; font-size: 12px; }
"""
