"""The Chats rail: list past conversations, pin one, pick one to resume.

Self-contained like the Review panel — it only reads/writes the conversation store and
re-renders its own list. Resuming a thread into the chat view (which touches the chat
state) lives in app.py, where those outputs are in scope.
"""

import gradio as gr

from ..conversations import store as conversations


def _label(thread) -> str:
    mark = "📌 " if thread.pinned else ""
    state = "" if thread.status == "active" else " · compacted"
    title = thread.title or "(untitled chat)"
    return f"{mark}{title}{state}"


def _choices() -> list[tuple[str, str]]:
    return [(_label(t), t.thread_id) for t in conversations.list_threads()]


def load_chats(selected):
    """Refresh the thread list, keeping the current selection if it still exists."""
    choices = _choices()
    value = selected if any(v == selected for _, v in choices) else None
    return (
        gr.update(choices=choices, value=value),
        gr.update(visible=bool(choices)),  # the actions row
    )


def toggle_pin(thread_id):
    """Pin/unpin the selected thread (pinned ones float up and survive cleanup)."""
    if thread_id:
        thread = conversations.get_thread(thread_id)
        if thread:
            conversations.set_pinned(thread_id, not thread.pinned)
    return load_chats(thread_id)
