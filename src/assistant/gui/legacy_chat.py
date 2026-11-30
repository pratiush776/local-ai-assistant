"""The window's chat on the old path (`respond.py`): ASSISTANT_LOOP=legacy.

The window holds the conversation itself here: the model's history in a Gradio state
(`clean_state`) and a paused write's whole run in another (`pending_state`). Moved from
app.py, not rewritten, so that the old path can be deleted whole once the turn loop
(`chat.py`) has proven itself. Two things differ from before the move: a finished turn
is saved through `engine.add_exchange`, and a thread resumed from the Chats tab is drawn
from `engine.history` (the model's history is as before).
"""

import logging
from datetime import UTC, datetime
from html import escape

import gradio as gr

from ..agent import engine
from ..conversations import record
from ..conversations import store as conversations
from ..respond import respond, respond_resume
from ..trace import capture
from .turn_view import (
    _BLANK,
    Components,
    _flow_md,
    _meta,
    _remember,
    _render,
    _reveal_approval,
    approval_text,
)


def _apply_event(ev, ctx: dict) -> None:
    """Fold one event into the render context (mutates ctx)."""
    if ev.kind == "status":
        ctx["flow"].append(f"- {ev.text}")
        if not ctx["answer"]:
            ctx["display"][-1]["content"] = f"<sub>· {ev.text}</sub>"
    elif ev.kind == "compaction":
        ctx["flow"].append(f"- {ev.text}")
        if "history" in ev.data:
            ctx["history"] = ev.data["history"]
    elif ev.kind == "route":
        ctx["route_txt"] = ev.data["label"] or ev.data["route"]
        ctx["flow"].append(
            f"**Route:** `{ctx['route_txt']}` · conf {ev.data['confidence']:.2f}"
        )
    elif ev.kind == "memory_recall":
        ctx["flow"].append(f"- {ev.text}")
        for fact in ev.data["facts"]:
            safe = (
                escape(" ".join(fact.split()))
                .replace("[", "&#91;")
                .replace("`", "&#96;")
            )
            ctx["flow"].append(f"  - {safe}")
    elif ev.kind == "delta":
        ctx["answer"] += ev.text
        ctx["final"] = ctx["answer"]
        ctx["display"][-1]["content"] = ctx["answer"]
    elif ev.kind == "tool_call":
        ctx["flow"].append(f"**→ {ev.text}**(`{ev.data.get('args', {})}`)")
    elif ev.kind == "tool_result":
        res = str(ev.data.get("result", "")).replace("\n", " ")[:80]
        ctx["flow"].append(f"&nbsp;&nbsp;↳ {res}")
    elif ev.kind == "citations":
        ctx["cids"], ctx["ctexts"] = ev.data["ids"], ev.data.get("texts", [])
    elif ev.kind == "timing":
        ctx["timings"] = ev.data
    elif ev.kind == "done" and not ctx["answer"]:
        ctx["final"] = ev.text
        ctx["display"][-1]["content"] = ev.text


def _frame(ctx: dict, clean, turn_cites, *, ask=False, pending=None):
    """One GUI output tuple. `ask` toggles the Approve/Deny buttons."""
    return (
        _BLANK,
        ctx["display"],
        clean,
        ctx["last_cite"],
        _flow_md(ctx["flow"], ctx["timings"]),
        turn_cites,
        gr.update(visible=ask),
        gr.update(visible=ask),
        pending,
    )


def _stream_frames(stream, ctx, clean, turn_cites):
    """Yield a frame per event. Returns the approval_request Event if paused, else None.

    Wrapped in a last-resort backstop. The known failure — a model call timing out or the
    network dropping — is already turned into a graceful `done` at its source (respond/loop),
    so this only fires for a genuinely unexpected error. It logs the traceback to the server
    (where the user can't see it otherwise) and shows a clean apology, rather than letting
    the exception reach Gradio as a raw crash with the bubble stuck on 'thinking…'."""
    try:
        for ev in stream:
            ctx["events"].append(ev)
            if ev.kind == "approval_request":
                return ev
            _apply_event(ev, ctx)
            yield _frame(ctx, clean, turn_cites)
    except Exception:
        logging.getLogger(__name__).exception("turn failed")
        ctx["final"] = (ctx.get("answer") or "") + (
            "\n\n⚠️ Something went wrong on my end. Please try again."
        )
        ctx["display"][-1]["content"] = ctx["final"]
        yield _frame(ctx, clean, turn_cites)
    return None


def _ask_frame(ctx, pause, clean, turn_cites):
    """Pause the turn: show the exact pending write and reveal the buttons."""
    ctx["flow"].append(f"**⏸ approve `{pause.text}`?**")
    ctx["display"][-1]["content"] = approval_text(
        pause.text,
        pause.data.get("args", {}),
        warnings=pause.data.get("warnings"),
        preview=pause.data.get("preview"),
    )
    pending = {
        "state": pause.data["state"],
        "name": pause.text,
        "args": pause.data["args"],
        "tainted": pause.data.get("tainted", False),  # carried so resume stays tainted
        "resume": pause.data.get("resume"),  # budget/repeat-guard/cost carry
        "ctx": ctx,
        "clean": clean,
        "turn_cites": turn_cites,
    }
    return _frame(ctx, clean, turn_cites, ask=True, pending=pending)


def _finish(ctx, clean, turn_cites):
    """Emit the final, buttons-hidden frame. Durable chat history is persisted FIRST and
    independently of the diagnostic trace: a trace failure must never discard the
    conversation (capture is now best-effort too — this ordering is the second guard)."""
    # Persist the completed turn to the thread it ORIGINATED in (captured at turn start),
    # in the thread record under one turn id: durable history + the distiller's source.
    try:
        if not engine.add_exchange(
            ctx["thread_id"], ctx["text"], ctx["final"], surface="gui"
        ):
            logging.getLogger(__name__).warning("thread busy; turn not persisted")
    except Exception:
        logging.getLogger(__name__).exception("could not persist conversation turn")
    capture(ctx["text"], ctx["events"])  # diagnostic trace; best-effort, never fatal
    display = ctx["display"]
    display[-1]["content"] = ctx["final"] + _meta(
        ctx["route_txt"], ctx["timings"], bool(ctx["cids"])
    )
    new_clean = ctx.get("history", clean) + [
        {"role": "user", "content": ctx["text"]},
        {"role": "assistant", "content": ctx["final"]},
    ]
    new_cite = {"ids": ctx["cids"], "texts": ctx["ctexts"]}
    new_turn_cites = {**turn_cites, len(display) - 1: new_cite}
    yield (
        _BLANK,
        display,
        new_clean,
        new_cite,
        _flow_md(ctx["flow"], ctx["timings"]),
        new_turn_cites,
        gr.update(visible=False),
        gr.update(visible=False),
        None,
    )


def chat_fn(payload, display, clean, last_cite, turn_cites, pending):
    text = ((payload or {}).get("text") or "").strip()
    files = (payload or {}).get("files") or []
    notes = _remember(files) if files else []
    hide = gr.update(visible=False)

    low = text.lower()
    force = False
    if low.startswith("/claude"):
        force, text = True, text[7:].strip()
    elif low.startswith("/local"):
        text = text[6:].strip()

    if not text:  # files only
        if notes:
            display = display + [{"role": "assistant", "content": "\n".join(notes)}]
        yield (
            _BLANK,
            display,
            clean,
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
        {"role": "assistant", "content": "<sub>· thinking…</sub>"},
    ]

    ctx = {
        "observed_at": datetime.now(UTC),
        "display": display,
        "flow": ["**Flow**"],
        "answer": "",
        "final": "",
        "route_txt": "",
        "timings": {},
        "cids": [],
        "ctexts": [],
        "events": [],
        "last_cite": last_cite,
        "text": text,
        # Bind this turn to the thread it STARTED in, so switching threads mid-stream can't
        # misroute the saved turn into the newly-selected one (the record appends in _finish).
        "thread_id": conversations.ensure_current_thread(),
    }

    pause = yield from _stream_frames(
        respond(text, clean, force_escalate=force, use_memory=True),
        ctx,
        clean,
        turn_cites,
    )
    if pause is not None:  # a write is waiting — reveal Approve/Deny and stop
        yield _ask_frame(ctx, pause, clean, turn_cites)
        return
    yield from _finish(ctx, clean, turn_cites)


def resume_fn(approved: bool, pending):
    """Continue a paused action turn after the human clicked Approve/Deny."""
    if not pending:
        return
    ctx = pending["ctx"]
    stream = respond_resume(
        pending["state"],
        pending["name"],
        pending["args"],
        approved,
        tainted=pending.get("tainted", False),
        resume=pending.get("resume"),
    )
    pause = yield from _stream_frames(
        stream, ctx, pending["clean"], pending["turn_cites"]
    )
    if pause is not None:  # another write — ask again
        yield _ask_frame(ctx, pause, pending["clean"], pending["turn_cites"])
        return
    yield from _finish(ctx, pending["clean"], pending["turn_cites"])


def approve_click(pending):
    yield from resume_fn(True, pending)


def deny_click(pending):
    yield from resume_fn(False, pending)


def clear_all():
    nav = [("files", None)]
    empty = {"ids": [], "texts": []}
    return (
        {"text": "", "files": []},
        [],
        [],
        empty,
        nav,
        "*Send a message to see the routing flow.*",
        {},
        gr.update(visible=False),  # approve_btn
        gr.update(visible=False),  # deny_btn
        None,  # pending_state
        *_render(nav, empty),
    )


def new_chat():
    """Open a fresh conversation thread and clear the chat view."""
    conversations.start_new()
    return clear_all()


def resume_chat(thread_id):
    """Load a past thread back into the chat and make it current. An active thread
    reloads its messages verbatim; a retired (compacted) one continues from its stored
    whole-thread recap (light context), its raw messages shown for reference."""
    frame = list(clear_all())
    if not thread_id or conversations.get_thread(thread_id) is None:
        return tuple(frame)
    conversations.set_current(thread_id)
    thread = conversations.get_thread(thread_id)
    msgs = record.messages(thread_id)
    frame[1] = engine.history(thread_id)  # chatbot
    if thread.status == "compacted" and thread.resume_summary:
        frame[2] = [  # clean_state: the model continues from the light recap
            {
                "role": "assistant",
                "content": f"Earlier conversation summary:\n{thread.resume_summary}",
            }
        ]
    else:
        frame[2] = [{"role": m.role, "content": m.content} for m in msgs]
    return tuple(frame)


def wire(ui: Components) -> None:
    """Wire the old path's chat into the window's layout (called inside it)."""
    clean_state = gr.State([])
    chat_reset_out = [
        ui.msg,
        ui.chatbot,
        clean_state,
        ui.cite_state,
        ui.nav_state,
        ui.flow_md,
        ui.turn_cites_state,
        ui.approve_btn,
        ui.deny_btn,
        ui.pending_state,
        *ui.render_out,
    ]
    ui.chats_new.click(new_chat, None, chat_reset_out)
    ui.chats_resume.click(resume_chat, [ui.chats_select], chat_reset_out)

    chat_out = [
        ui.msg,
        ui.chatbot,
        clean_state,
        ui.cite_state,
        ui.flow_md,
        ui.turn_cites_state,
        ui.approve_btn,
        ui.deny_btn,
        ui.pending_state,
    ]
    sub = ui.msg.submit(
        chat_fn,
        [
            ui.msg,
            ui.chatbot,
            clean_state,
            ui.cite_state,
            ui.turn_cites_state,
            ui.pending_state,
        ],
        chat_out,
    )
    # Reveal/hide the Approve/Deny buttons as a discrete event (see _reveal_approval):
    # a Button visibility change does not render from a streaming generator's final
    # frame in Gradio 6, so a plain .then returning gr.Button instances does it,
    # reading the chatbot (which DOES update from the generator) to decide.
    reveal = (_reveal_approval, [ui.chatbot], [ui.msg, ui.approve_btn, ui.deny_btn])
    sub.then(_render, [ui.nav_state, ui.cite_state], ui.render_out).then(*reveal)
    ui.approve_btn.click(approve_click, [ui.pending_state], chat_out).then(*reveal)
    ui.deny_btn.click(deny_click, [ui.pending_state], chat_out).then(*reveal)

    ui.clear_btn.click(
        clear_all,
        None,
        [
            ui.msg,
            ui.chatbot,
            clean_state,
            ui.cite_state,
            ui.nav_state,
            ui.flow_md,
            ui.turn_cites_state,
            ui.approve_btn,
            ui.deny_btn,
            ui.pending_state,
            *ui.render_out,
        ],
    )
