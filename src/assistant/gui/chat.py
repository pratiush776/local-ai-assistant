"""The window's chat, answered by the turn loop (`agent/engine.py`).

The backend holds the conversation, in the thread record. The window sends a thread id
and a message and draws the events it gets back; what it keeps between events is only
what it draws, plus, while a write waits for a decision, the thread and request ids.
So a page reload draws the conversation again from the record (`thread_view`), and an
approval asked before a restart can be given after it.

A turn: `chat_fn` starts it (`engine.run_turn`, or the paid-model command for
``/claude``); `_drive` folds its events into frames until ``done`` and then hands the
rest of the stream to `surface.finish_in_background`: the loop may go on working after
the answer (a summary, reading ahead) and the window never waits on it. Until ``done``
the handler owns the stream: closing the handler closes the stream, and the loop
records the turn as stopped with what was shown. Since a browser tab that goes away can
leave a handler that is never resumed nor closed, the stream each thread is being read
through is kept here (`_reading`), and the next message (or decision) on that thread
closes it first, so an abandoned turn can never keep its thread busy.
"""

import logging
import threading
import time
from collections.abc import Iterator
from datetime import UTC, datetime

import gradio as gr

from .. import surface
from ..agent import engine
from ..conversations import store as conversations
from ..storage import APP_DB_PATH
from ..trace import capture
from .turn_view import (
    _BLANK,
    Components,
    _fmt_time,
    _meta,
    _remember,
    _render,
    _reveal_approval,
    approval_text,
)

log = logging.getLogger(__name__)

# Where the conversations live. Read at each call (not bound as a default argument),
# so a test can point the window at a scratch database.
DB_PATH = APP_DB_PATH

APOLOGY = "\n\n⚠️ Something went wrong on my end. Please try again."
NO_LONGER_WAITING = "That request is no longer waiting for a decision."
FLOW_EMPTY = "*Send a message to see the steps and totals of its turn.*"

# The stream each thread's turn is being read through by this window, until `done`.
_reading: dict[str, Iterator] = {}
_reading_lock = threading.Lock()


def _hold(thread_id: str, stream: Iterator) -> None:
    with _reading_lock:
        _reading[thread_id] = stream


def _let_go(thread_id: str, stream: Iterator) -> None:
    with _reading_lock:
        if _reading.get(thread_id) is stream:
            del _reading[thread_id]


def _take_over(thread_id: str) -> None:
    """Before a new part of a turn on `thread_id`: close the stream a handler of this
    window left there (its browser went away and it was never resumed nor closed). The
    loop then records that turn as stopped with what was shown, and frees the thread.
    If that stream is running on another thread right now it can not be closed from
    here: the turn is cancelled instead, and ends as soon as its model call stops."""
    with _reading_lock:
        left = _reading.pop(thread_id, None)
    if left is None:
        return
    try:
        left.close()
    except ValueError:  # "generator already executing"
        engine.cancel(thread_id)


def _live(thread_id: str | None) -> bool:
    """A thread to draw: it exists and has not been deleted."""
    if not thread_id:
        return False
    thread = conversations.get_thread(thread_id, db_path=DB_PATH)
    return thread is not None and thread.status != "deleted"


def current_thread() -> str | None:
    """The current thread, when there is one to draw (a deleted one is not)."""
    thread_id = conversations.current_thread_id(db_path=DB_PATH)
    return thread_id if _live(thread_id) else None


# ---------------- drawing a conversation from the record ----------------


def thread_view(thread_id: str) -> tuple[list[dict], dict | None]:
    """The chat view of a thread, from the record alone: what the user was shown, and,
    when a write is waiting for a decision, its approval card as the last bubble with
    the ids the buttons answer it by (None when nothing waits). The card takes the place
    of what the paused turn had shown, as it does live."""
    display = [dict(m) for m in engine.history(thread_id, db_path=DB_PATH)]
    waiting = engine.pending_approval(thread_id, db_path=DB_PATH)
    if waiting is None:
        return display, None
    card = {
        "role": "assistant",
        "content": approval_text(
            waiting["name"],
            waiting["args"],
            warnings=waiting["warnings"],
            preview=waiting["preview"],
            replaces=waiting["replaces"],
        ),
    }
    if display and display[-1]["role"] == "assistant":
        display[-1] = card  # the paused turn's text so far: the latest turn's
    else:
        display.append(card)
    return display, {
        "thread_id": waiting["thread_id"],
        "request_id": waiting["request_id"],
    }


def load_thread():
    """Page load: the current thread, drawn from the record. A load never starts a
    thread; a deleted one is not drawn."""
    thread_id = current_thread()
    if thread_id is None:
        return [], None
    return thread_view(thread_id)


def _cleared() -> list:
    """The reset frame: (msg, chatbot, cite, nav, flow, turn_cites, approve, deny,
    pending, *the Memory rail)."""
    nav = [("files", None)]
    empty = {"ids": [], "texts": []}
    hide = gr.update(visible=False)
    return [
        _BLANK,
        [],
        empty,
        nav,
        FLOW_EMPTY,
        {},
        hide,
        hide,
        None,
        *_render(nav, empty),
    ]


def new_chat():
    """Both New chat buttons: start a new thread and clear the view. The view and the
    thread can not be allowed to differ. The model reads the part every request begins
    with again now if it has to (after a long sitting it may no longer hold it), so the
    new chat's first message starts fast."""
    conversations.start_new(db_path=DB_PATH)
    surface.read_ahead_soon(None, db_path=DB_PATH)
    return tuple(_cleared())


def resume_chat(thread_id):
    """Resume in the Chats tab, or Open in chat in the Inbox: draw the thread from the
    record, make it current, and have the model read its next request now, so the first
    message there starts fast."""
    frame = _cleared()
    if not _live(thread_id):
        return tuple(frame)
    conversations.set_current(thread_id, db_path=DB_PATH)
    frame[1], frame[8] = thread_view(thread_id)
    surface.read_ahead_soon(thread_id, db_path=DB_PATH)
    return tuple(frame)


# ---------------- a turn ----------------


def _status(text: str) -> str:
    return f"<sub>· {text}</sub>"


def _fold(ev, ctx: dict) -> None:
    """Fold one event into the render context (mutates ctx): the loop's events and the
    paid-model command's (status, delta, done)."""
    if ev.kind == "delta":
        ctx["answer"] += ev.text
        ctx["display"][-1]["content"] = ctx["answer"]
    elif ev.kind == "tool_call":
        ctx["flow"].append(f"**→ {ev.text}**(`{ev.data.get('args', {})}`)")
        if not ctx["answer"]:  # the signal that a slow tool is running
            ctx["display"][-1]["content"] = _status(f"using {ev.text}…")
    elif ev.kind == "tool_result":
        res = str(ev.data.get("result", "")).replace("\n", " ")[:80]
        ctx["flow"].append(f"&nbsp;&nbsp;↳ {res}")
    elif ev.kind == "citations":
        ctx["cids"], ctx["ctexts"] = ev.data["ids"], ev.data.get("texts", [])
    elif ev.kind == "status":
        ctx["flow"].append(f"- {ev.text}")
        if ev.data.get("not_saved"):
            ctx["notes"].append(ev.text)
        if not ctx["answer"]:
            ctx["display"][-1]["content"] = _status(ev.text)
    elif ev.kind == "done":
        ctx["done"] = ev
        # the paid model's name; the loop's `done` names none
        ctx["answered_by"] = (ev.data or {}).get("model") or ""
    # model_call (the trace's), compaction (comes after done): not drawn


def _flow(ctx: dict) -> str:
    return "\n".join(ctx["flow"])


def _frame(ctx: dict, turn_cites, *, ask=False, pending=None):
    """One output tuple: (msg, chatbot, cite, flow, turn_cites, approve, deny,
    pending). `ask` shows the Approve/Deny buttons."""
    return (
        _BLANK,
        ctx["display"],
        ctx["last_cite"],
        _flow(ctx),
        turn_cites,
        gr.update(visible=ask),
        gr.update(visible=ask),
        pending,
    )


def _totals(ctx: dict, wall_ms: int) -> list[str]:
    """The Flow tab's totals at `done`: the loop's own (steps, model time, tool time,
    tokens) or, for the paid-model command, the model and the tokens it read and wrote
    (when it reported them); and the wall-clock time."""
    data = ctx["done"].data or {}
    if "steps" in data:
        lines = [
            f"- steps: {data['steps']}",
            f"- model: {data['model_ms']} ms",
            f"- tools: {data['tools_ms']} ms",
            f"- tokens: {data['input_tokens']} read · {data['output_tokens']} written",
        ]
        if data.get("stopped"):
            lines.append(f"- stopped: {data['stopped']}")
    else:  # the paid-model command
        lines = [f"- model: {data.get('model', '')}"]
        if "input_tokens" in data:
            lines.append(
                f"- tokens: {data['input_tokens']} read · "
                f"{data['output_tokens']} written"
            )
    return ["", "**Totals**", "", *lines, f"- wall clock: {_fmt_time(wall_ms)}"]


def _last_frame(ctx: dict, turn_cites):
    """The frame that ends the turn: what streamed (or `done`'s text when nothing did),
    the line under it (the paid model's name, the wall-clock time), the totals;
    buttons hidden."""
    wall_ms = round((time.perf_counter() - ctx["t0"]) * 1000)
    final = ctx["answer"] or ctx["done"].text
    meta = _meta(ctx["answered_by"], wall_ms, bool(ctx["cids"]))
    notes = "".join(f"\n\n<sub>⚠️ {n}</sub>" for n in ctx["notes"])
    display = ctx["display"]
    display[-1]["content"] = final + meta + notes
    cite = {"ids": ctx["cids"], "texts": ctx["ctexts"]}
    ctx["flow"] += _totals(ctx, wall_ms)
    return (
        _BLANK,
        display,
        cite,
        _flow(ctx),
        {**turn_cites, len(display) - 1: cite},
        gr.update(visible=False),
        gr.update(visible=False),
        None,
    )


def _ask_frame(ctx: dict, pause, turn_cites):
    """The turn paused on a write: the approval card and the buttons. What the window
    keeps while it waits is the thread and request ids, and nothing of the run."""
    ctx["flow"].append(f"**⏸ approve `{pause.text}`?**")
    ctx["display"][-1]["content"] = approval_text(
        pause.text,
        pause.data.get("args", {}),
        warnings=pause.data.get("warnings"),
        preview=pause.data.get("preview"),
        replaces=pause.data.get("replaces"),
    )
    pending = {
        "thread_id": pause.data["thread_id"],
        "request_id": pause.data["request_id"],
    }
    return _frame(ctx, turn_cites, ask=True, pending=pending)


def _no_longer_waiting(thread_id: str, turn_cites):
    """A decision on a request that is not waiting any more: the conversation drawn
    again from the record, with one plain line."""
    display, pending = thread_view(thread_id)
    line = {"role": "assistant", "content": NO_LONGER_WAITING}
    if pending is None:
        display.append(line)
    else:  # a newer write waits: its card stays last, so its buttons show
        display.insert(len(display) - 1, line)
    ask = pending is not None
    return (
        _BLANK,
        display,
        {"ids": [], "texts": []},
        f"**Flow**\n- {NO_LONGER_WAITING}",
        turn_cites,
        gr.update(visible=ask),
        gr.update(visible=ask),
        pending,
    )


def _drive(stream: Iterator, ctx: dict, turn_cites):
    """Draw one part of a turn, a frame per event, until `done` or a pause.

    At `done` the window is finished with the turn: the last frame, the trace, then
    the rest of the stream goes to `surface.finish_in_background`. Before it, closing
    this handler (Gradio does when the turn's job ends early) closes the loop's stream,
    and the loop records the turn as stopped. A failure is logged and shown as the
    apology line; the window stays usable."""
    thread_id = ctx["thread_id"]
    _hold(thread_id, stream)
    try:
        for ev in stream:
            ctx["events"].append(ev)
            if ev.kind == "approval_request":
                capture(ctx["text"], ctx["events"])  # the part before the pause
                yield _ask_frame(ctx, ev, turn_cites)
                return
            _fold(ev, ctx)
            if ev.kind == "done":
                _let_go(thread_id, stream)
                yield _last_frame(ctx, turn_cites)
                return
            yield _frame(ctx, turn_cites)
        # The stream ended without `done`: another message on this thread closed it.
        ctx["display"][-1]["content"] = ctx["answer"] or _status("stopped")
        yield _frame(ctx, turn_cites)
    except engine.ApprovalError:
        yield _no_longer_waiting(thread_id, turn_cites)
    except Exception:
        log.exception("turn failed")
        ctx["display"][-1]["content"] = ctx["answer"] + APOLOGY
        yield _frame(ctx, turn_cites)
    finally:
        _let_go(thread_id, stream)
        if "done" in ctx:
            capture(ctx["text"], ctx["events"])  # diagnostic trace; never fatal
            surface.finish_in_background(stream)
        else:
            # Before `done` the loop records the turn as stopped, with what was shown.
            # After a pause, or a stream that raised or was closed, it changes nothing.
            stream.close()


def _context(display, last_cite, text: str, thread_id: str, answer: str = "") -> dict:
    return {
        "t0": time.perf_counter(),
        "observed_at": datetime.now(UTC),
        "display": display,
        "flow": ["**Flow**"],
        "answer": answer,
        "answered_by": "",
        "cids": [],
        "ctexts": [],
        "notes": [],
        "events": [],
        "last_cite": last_cite,
        "text": text,
        "thread_id": thread_id,
    }


def chat_fn(payload, display, last_cite, turn_cites, pending):
    text = ((payload or {}).get("text") or "").strip()
    files = (payload or {}).get("files") or []
    notes = _remember(files) if files else []
    hide = gr.update(visible=False)

    low = text.lower()
    paid = False
    if low.startswith("/claude"):
        paid, text = True, text[7:].strip()
    elif low.startswith("/local"):
        text = text[6:].strip()

    if not text:  # files only
        if notes:
            display = display + [{"role": "assistant", "content": "\n".join(notes)}]
        yield (
            _BLANK,
            display,
            {"ids": [], "texts": []},
            gr.update(),
            turn_cites,
            hide,
            hide,
            None,
        )
        return

    if notes:
        display = display + [{"role": "assistant", "content": "\n".join(notes)}]
    display = display + [
        {"role": "user", "content": text},
        {"role": "assistant", "content": _status("thinking…")},
    ]
    # The turn belongs to the thread current when it was sent: switching threads while
    # it streams can not move it.
    thread_id = conversations.ensure_current_thread(db_path=DB_PATH)
    ctx = _context(display, last_cite, text, thread_id)
    yield _frame(ctx, turn_cites)

    _take_over(thread_id)
    if paid:
        stream = surface.ask_paid_model(thread_id, text, surface="gui", db_path=DB_PATH)
    else:
        stream = engine.run_turn(
            thread_id,
            text,
            surface="gui",
            settings=surface.settings(),
            db_path=DB_PATH,
        )
    yield from _drive(stream, ctx, turn_cites)


def _decide(approved: bool, pending, display, last_cite, turn_cites):
    """Approve or Deny: the turn carries on in the same bubble."""
    if not pending:
        return
    thread_id, request_id = pending["thread_id"], pending["request_id"]
    _take_over(thread_id)
    shown = engine.history(thread_id, db_path=DB_PATH)
    asked = next((m["content"] for m in reversed(shown) if m["role"] == "user"), "")
    so_far = shown[-1]["content"] if shown and shown[-1]["role"] == "assistant" else ""
    display = list(display or [{"role": "assistant", "content": ""}])
    display[-1] = {"role": "assistant", "content": so_far or _status("working…")}
    ctx = _context(display, last_cite, asked, thread_id, answer=so_far)
    ctx["flow"].append(f"- {'approved' if approved else 'denied'}")
    try:
        stream = engine.resolve_approval(
            thread_id,
            request_id,
            approved,
            settings=surface.settings(),
            db_path=DB_PATH,
        )
    except engine.ApprovalError:
        yield _no_longer_waiting(thread_id, turn_cites)
        return
    yield from _drive(stream, ctx, turn_cites)


def approve_click(pending, display, last_cite, turn_cites):
    yield from _decide(True, pending, display, last_cite, turn_cites)


def deny_click(pending, display, last_cite, turn_cites):
    yield from _decide(False, pending, display, last_cite, turn_cites)


def wire(ui: Components) -> None:
    """Wire the chat into the window's layout (called inside it)."""
    reveal = (_reveal_approval, [ui.chatbot], [ui.msg, ui.approve_btn, ui.deny_btn])
    reset_out = [
        ui.msg,
        ui.chatbot,
        ui.cite_state,
        ui.nav_state,
        ui.flow_md,
        ui.turn_cites_state,
        ui.approve_btn,
        ui.deny_btn,
        ui.pending_state,
        *ui.render_out,
    ]
    ui.demo.load(load_thread, None, [ui.chatbot, ui.pending_state]).then(*reveal)
    ui.chats_new.click(new_chat, None, reset_out).then(*reveal)
    ui.clear_btn.click(new_chat, None, reset_out).then(*reveal)
    ui.chats_resume.click(resume_chat, [ui.chats_select], reset_out).then(*reveal)
    ui.inbox_open.click(resume_chat, [ui.inbox_select], reset_out).then(*reveal)

    chat_out = [
        ui.msg,
        ui.chatbot,
        ui.cite_state,
        ui.flow_md,
        ui.turn_cites_state,
        ui.approve_btn,
        ui.deny_btn,
        ui.pending_state,
    ]
    sub = ui.msg.submit(
        chat_fn,
        [ui.msg, ui.chatbot, ui.cite_state, ui.turn_cites_state, ui.pending_state],
        chat_out,
    )
    # Reveal/hide the Approve/Deny buttons as a discrete event (see _reveal_approval).
    sub.then(_render, [ui.nav_state, ui.cite_state], ui.render_out).then(*reveal)
    decision_in = [ui.pending_state, ui.chatbot, ui.cite_state, ui.turn_cites_state]
    ui.approve_btn.click(approve_click, decision_in, chat_out).then(*reveal)
    ui.deny_btn.click(deny_click, decision_in, chat_out).then(*reveal)
