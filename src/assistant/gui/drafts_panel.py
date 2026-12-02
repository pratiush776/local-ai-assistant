"""The Drafts tab: the email drafts the assistant has written, read-only.

The assistant never sends. Each draft is shown in full — recipient, subject, the day it
last changed, and the whole text — so the user can read it and copy it into their own
mail client. Nothing on this tab changes a draft; drafts are written, revised and
deleted through chat. The text is the user's own, but it is escaped all the same.
"""

from html import escape

import gradio as gr

from ..tools import mail, store


def _draft_html(row: dict) -> str:
    changed = str(row.get("changed") or "")[:10]
    return (
        "<div class='draft'>"
        f"<div class='draft-head'>#{row['id']} · To: {escape(str(row['recipient']))}"
        f" · {escape(str(row['subject']))}"
        f" <span class='draft-date'>· changed {escape(changed)}</span></div>"
        f"<pre class='draft-body'>{escape(str(row['body']))}</pre>"
        "</div>"
    )


def load_drafts():
    """The drafts list as HTML, newest change first; a plain line when there are none."""
    # The panel can load before any tool has run, so the tables may not exist yet on a
    # database that predates drafts; make them first (idempotent).
    store.ensure_ready()
    rows = mail.drafts()
    if not rows:
        return gr.update(value="<p class='drafts-empty'>No drafts.</p>")
    return gr.update(
        value="<div class='drafts-list'>"
        + "\n".join(_draft_html(r) for r in rows)
        + "</div>"
    )
