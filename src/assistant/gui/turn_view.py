"""What both chat paths of the window draw with (the turn loop's `chat.py` and the old
path's `legacy_chat.py`): the time and meta lines, the Flow text, the approval card and
the buttons' swap, attaching files, the Memory rail's reset, and the components both
paths wire (`Components`).

Moved from app.py unchanged, except the approval card's text, which is one function
here (`approval_text`) so both paths show the identical card.
"""

from dataclasses import dataclass
from pathlib import Path

import gradio as gr

from ..agent import format_approval
from ..ingest import documents as ingest_docs
from ..ingest import ingest as enqueue_ingest
from ..knowledge import rag
from ..mcp import client as mcp_client


@dataclass(frozen=True)
class Components:
    """The window's components a chat path wires: the chat column, the Flow tab, the
    states the Memory rail shares with the chat, the two New chat buttons and Resume."""

    demo: gr.Blocks
    msg: gr.MultimodalTextbox
    chatbot: gr.Chatbot
    approve_btn: gr.Button
    deny_btn: gr.Button
    clear_btn: gr.Button  # New chat, above the chat
    cite_state: gr.State
    nav_state: gr.State
    turn_cites_state: gr.State
    pending_state: gr.State
    flow_md: gr.Markdown
    chats_new: gr.Button  # New chat, in the Chats tab
    chats_resume: gr.Button
    chats_select: gr.Radio
    render_out: list  # the Memory rail: title, back, selector, content


# ---------------- memory data ----------------
def _choices() -> list[tuple[str, str]]:
    try:
        # a chunk's `source` is now a stable doc_id; resolve it to the (renamable)
        # display name via the registry (falls back to a basename for CLI corpora).
        return [
            (f"{ingest_docs.display_name(s)}  ·  {n}", s) for s, n in rag.list_sources()
        ]
    except Exception:  # noqa: BLE001 — panel fallback: any backend error -> empty list
        return []


def _remember(files: list[str]) -> list[str]:
    # The blob store captures the original bytes (K0.2), so there's no ad-hoc copy and
    # no MEMORY_DIR. Enqueue and return at once — the dedicated worker ingests in the
    # background so the user keeps chatting; identical content dedups to one document.
    notes = []
    for f in files:
        handle = enqueue_ingest(f)
        name = Path(f).name
        if handle.task_id is None:
            notes.append(f"📎 **{name}** — already in memory.")
        else:
            notes.append(f"📎 **{name}** — ingesting in the background.")
    return notes


# ---------------- the navigable Memory rail ----------------
def _render(nav: list, last_cite: dict):
    """Returns updates for (title, back, selector, content)."""
    view, arg = nav[-1]
    back = gr.update(visible=len(nav) > 1)
    if view == "files":
        return (
            "",
            back,
            gr.update(choices=_choices(), value=None, label="Your files", visible=True),
            "*Select a file to read its contents.*",
        )
    if view == "cites":
        texts = last_cite.get("texts", [])
        md = (
            "\n\n".join(f"**[{i}]**\n\n{t}" for i, t in enumerate(texts, 1))
            or "*No sources.*"
        )
        ids = last_cite.get("ids", [])
        # memory facts cite as "memory:<row>" and have no document to open; only file
        # chunk ids resolve to a source document, so keep them out of the chunk lookup.
        file_ids = [c for c in ids if not c.startswith("memory:")]
        srcmap = rag.sources_for_chunks(file_ids)
        srcs = list(dict.fromkeys(s for s in (srcmap.get(c) for c in file_ids) if s))
        choices = [(f"Open: {ingest_docs.display_name(s)}", s) for s in srcs]
        return (
            "### Cited sources",
            back,
            gr.update(
                choices=choices,
                value=None,
                label="Open full document",
                visible=bool(choices),
            ),
            md,
        )
    rows = rag.chunks_for_source(arg)  # doc view
    md = (
        "\n\n".join(f"**{i}.**\n\n{t}" for i, (_, t) in enumerate(rows, 1))
        or "*Empty.*"
    )
    return (f"### {Path(arg).name}", back, gr.update(visible=False), md)


# ---------------- the turn ----------------
def _fmt_time(ms: float) -> str:
    s = ms / 1000
    return f"{s:.1f}s" if s < 60 else f"{s / 60:.1f}min"


def _meta(route: str, timings: dict, has_cites: bool) -> str:
    t = _fmt_time(timings["total_ms"]) if timings.get("total_ms") else ""
    line = " · ".join(b for b in (route, t) if b)
    out = f"\n\n<sub>{line}</sub>" if line else ""
    if has_cites:
        out += "\n\n<sub>📎 click this message to view its sources</sub>"
    return out


def _flow_md(lines: list[str], timings: dict) -> str:
    md = "\n".join(lines)
    if timings:
        steps = [
            f"- {k[:-3].replace('_', ' ')}: {v} ms"
            for k, v in timings.items()
            if k.endswith("_ms")
        ]
        md += "\n\n**Timings**\n\n" + "\n".join(steps)
    return md


_BLANK = {"text": "", "files": []}


def approval_text(
    name: str, args: dict, *, warnings: list | None, preview: str | None
) -> str:
    """The approval card: the bubble that shows the exact pending write."""
    # The faithful payload the user authorizes (WYSIWYS): real args + the tool's own
    # description as subordinate context. A monospace block wraps/scrolls inside the
    # chat; the Approve/Deny buttons sit in a separate fixed row, so a long body
    # can't push them off-screen.
    payload = format_approval(
        name,
        args,
        mcp_client.describe(name),
        warnings=warnings,
        preview=preview,
    )
    # Signal the pause in the chat itself, not just the Flow tab: the bubble
    # otherwise stays on "Working on it…" and reads as stuck.
    return (
        "⏸ **Approval needed.** I'd like to run this:\n\n"
        f"```\n{payload}\n```\n\n"
        "Click **✓ Approve** or **✗ Deny** below."
    )


APPROVAL_MARK = "Approval needed"


def _msg_text(msg) -> str:
    """Extract the text of a chatbot message, tolerating Gradio's content shapes
    (a plain str, or a list of {'text': ...} parts)."""
    if not isinstance(msg, dict):
        return ""
    c = msg.get("content")
    if isinstance(c, str):
        return c
    if isinstance(c, list):
        return " ".join(
            str(p.get("text", "")) if isinstance(p, dict) else str(p) for p in c
        )
    return str(c or "")


def _reveal_approval(chat_history):
    """While a write is pending, swap the message box for the Approve/Deny buttons
    — they are mutually exclusive (you are either typing or deciding), and hiding
    the input also stops a stray message from dropping the pending approval. Runs
    as a discrete `.then()`: a visibility change does NOT render when it rides on a
    streaming generator's final frame (Gradio 6), but a plain event returning
    component instances does. Reads the chatbot (whose updates DO land) to decide."""
    last = _msg_text(chat_history[-1]) if chat_history else ""
    pending = APPROVAL_MARK in last
    return (
        gr.update(visible=not pending),  # message box: hidden while deciding
        gr.Button(visible=pending),  # ✓ Approve
        gr.Button(visible=pending),  # ✗ Deny
    )
