"""The window: a Gradio app over the assistant.

Run:  uv run assistant-gui     (or: uv run python -m assistant.gui)

Left: an ink-on-off-white chat (New chat starts a new conversation). Right: a tabbed
dev rail — Memory (your files, with citation tracing), Flow (the steps and totals of
the last turn), Inbox, Review, Chats (past conversations) and Settings. Click an answer
bubble to open its cited sources.

Which loop answers is `surface.LOOP` (the ASSISTANT_LOOP setting): by default the turn
loop (`agent/engine.py`), wired by `chat.py`. The conversation lives in the backend, in
the thread record: a page reload draws it again, and an approval asked before a restart
can be given after it. ASSISTANT_LOOP=legacy wires the old path instead
(`legacy_chat.py`, over `respond.py`), which keeps the model's history in the page. The
paid-model command (``/claude``) answers through `respond.py` on both. This module keeps
the layout, the other panels, Settings and `main()`; building the layout starts nothing
and contacts no server (Gradio's own usage reporting is off).
"""

import atexit
import logging
import sys
from datetime import UTC, datetime, timedelta

import gradio as gr
import httpx

from .. import clock, surface
from ..conversations import harvest as conv_harvest
from ..conversations import retirement as conv_retirement
from ..conversations import store as conversations
from ..ingest import start_worker, stop_worker
from ..jobs import Job
from ..jobs import pending as jobs_pending
from ..jobs.briefs import morning_brief_job
from ..jobs.control import jobs_enabled, set_jobs_enabled
from ..jobs.scheduler import build_scheduler, schedule_job
from ..jobs.suggest import scan_inbox
from ..knowledge import rag
from ..models import gateway
from . import chat, chats_panel, inbox_panel, legacy_chat, memory_panel, review_panel
from .turn_view import Components, _render

# The real modules for live config writes. We fetch them from sys.modules (not via
# `import assistant.respond`) because the package __init__ rebinds `respond`/`decide`
# to FUNCTIONS, so a plain import would hand us the function, not the module.
_RESP = sys.modules["assistant.respond"]
_DEC = sys.modules["assistant.router.decide"]
_DELIB = sys.modules["assistant.deliberation"]

# One in-process scheduler for background jobs (Unit 9). Started in main().
_scheduler = build_scheduler()


def _schedule_demo_job():
    """Lesson 9.1 Done-when: schedule a job to run itself ~1 min from now, with
    nobody watching. Its proposed write should appear in the Inbox on its own."""
    when = datetime.now(UTC) + timedelta(seconds=60)
    job = Job(
        id="demo-inbox",
        title="Demo: expense-report reminder",
        prompt="Add a reminder to submit the expense report on 2024-05-16.",
    )
    schedule_job(_scheduler, job, "date", run_date=when)
    return gr.update(
        value=(
            f"<p class='inbox-status'>Scheduled “{job.title}” for "
            f"{when:%H:%M:%S} UTC (~1 min). It runs headless — watch it appear here.</p>"
        ),
        visible=True,
    )


def _run_brief_soon():
    """Schedule the morning brief to run ~1 min from now (so the Done-when is
    testable in-session); the real daily cron is registered in main()."""
    when = datetime.now(UTC) + timedelta(seconds=60)
    schedule_job(_scheduler, morning_brief_job(), "date", run_date=when)
    return gr.update(
        value=(
            f"<p class='inbox-status'>Morning brief scheduled for {when:%H:%M:%S} UTC "
            f"(~1 min). It runs headless — watch Briefs below.</p>"
        ),
        visible=True,
    )


def _toggle_jobs(on: bool):
    """Settings kill switch: pause/resume all background jobs (Lesson 9.4)."""
    set_jobs_enabled(on)
    state = "running" if on else "PAUSED"
    return gr.update(
        value=f"<p class='inbox-status'>Background jobs are {state}.</p>", visible=True
    )


def _run_scan():
    """Scan unread email for dated commitments and queue proposals (Lesson 9.3)."""
    if not jobs_enabled():
        logging.getLogger(__name__).info("scan skipped — background jobs paused")
        return
    try:
        n = scan_inbox(model=gateway.primary_model(), today=clock.today())
        logging.getLogger(__name__).info("suggestion scan queued %d proposal(s)", n)
    except Exception:
        logging.getLogger(__name__).exception("suggestion scan failed")


def _run_retirement():
    """Retire idle chat threads (whole-thread recap + compacted), honouring the kill
    switch like the other background work."""
    if not jobs_enabled():
        logging.getLogger(__name__).info("retirement skipped — background jobs paused")
        return
    try:
        retired = conv_retirement.run_sweep()
        if retired:
            logging.getLogger(__name__).info("retired %d idle thread(s)", len(retired))
    except Exception:
        logging.getLogger(__name__).exception("conversation retirement failed")


def _run_harvest():
    """Distil retired threads into memory + the detail store (the deliberate distiller)."""
    if not jobs_enabled():
        logging.getLogger(__name__).info("harvest skipped — background jobs paused")
        return
    try:
        harvested = conv_harvest.run_harvest()
        if harvested:
            logging.getLogger(__name__).info("harvested %d thread(s)", len(harvested))
    except Exception:
        logging.getLogger(__name__).exception("conversation harvest failed")


def _run_pending_recovery():
    """Recover approval-writes orphaned by a crash (stuck 'executing'): flag them for
    review so they never sit invisible forever. Never re-runs a write — the un-undoable
    side effect may already have happened — so it is always safe, but gated by the kill
    switch like the sibling sweeps for one consistent on/off."""
    if not jobs_enabled():
        return
    try:
        orphaned = jobs_pending.recover_pending_actions()
        if orphaned:
            logging.getLogger(__name__).warning(
                "flagged %d orphaned approval-write(s) for review: %s",
                len(orphaned),
                orphaned,
            )
    except Exception:
        logging.getLogger(__name__).exception("pending-action recovery failed")


def _run_thread_delete():
    """Drop raw messages + recap for long-idle, already-harvested threads (D4)."""
    if not jobs_enabled():
        logging.getLogger(__name__).info(
            "thread delete skipped — background jobs paused"
        )
        return
    try:
        cleared = conv_harvest.run_delete()
        if cleared:
            logging.getLogger(__name__).info(
                "cleared %d expired thread(s)", len(cleared)
            )
    except Exception:
        logging.getLogger(__name__).exception("conversation delete failed")


def _scan_now():
    """Run a suggestion scan on a background thread; hits appear in the Inbox to
    approve. Runs headless like the other jobs so the UI never blocks on the model."""
    when = datetime.now(UTC) + timedelta(seconds=2)
    _scheduler.add_job(
        _run_scan, "date", run_date=when, id="suggest-scan-now", replace_existing=True
    )
    return gr.update(
        value=(
            "<p class='inbox-status'>Scanning unread email for commitments — "
            "proposals will appear above in a few seconds.</p>"
        ),
        visible=True,
    )


CSS = """
footer { display: none !important; }
.gradio-container { height: 100vh !important; background: #faf8f4 !important;
    color: #15130f !important;
    font-family: ui-sans-serif, -apple-system, "Segoe UI", Roboto, sans-serif; }
.block, .form, .wrap { background: transparent !important; border: none !important;
    box-shadow: none !important; }
/* left column flexes to fill the width the fixed-width rail leaves */
#maincol { flex: 1 1 0 !important; min-width: 0 !important; }
/* chat: fixed viewport-based height that leaves room for the composer; scrolls
   INTERNALLY so content never pushes the input off-screen */
#chat { background: #fdfcfa !important; border: 1px solid #e7e2d9 !important;
    border-radius: 14px !important; height: calc(100vh - 214px) !important; }
#chat .icon-button-wrapper, #chat .message-buttons, #chat button[aria-label],
#chat .icon-buttons { display: none !important; }
/* fixed-height bottom slot: holds the input OR the Approve/Deny row, never reflows */
#composer { height: 88px; margin-bottom: 16px; }
#composer #msgbox { margin-bottom: 0; }
#approvalbar { gap: 10px; }
#approvalbar button { min-height: 46px; }
#newchat { max-width: 110px; }
#newchat button { background: transparent !important; border: 1px solid #ddd6c9 !important;
    border-radius: 10px !important; color: #15130f !important; font-size: 12px !important;
    padding: 3px 12px !important; min-width: 0 !important; }
/* right rail: fixed width, pinned to the right boundary (does not grow) */
#rail { border-left: 1px solid #e7e2d9; padding-left: 18px; flex: 0 0 360px !important; }
/* each rail tab panel scrolls internally when its content exceeds the viewport */
#rail .tabitem { max-height: calc(100vh - 96px); overflow-y: auto; padding-right: 6px; }
#content, #flow { font-size: 13.5px; line-height: 1.5; padding-right: 8px; }
button.primary { background: #15130f !important; color: #faf8f4 !important; }
@media (max-width: 720px) {
    #assistant-layout { flex-direction: column; }
    #rail { flex: 1 1 auto !important; min-width: 0 !important; width: 100%;
        border-left: 0; border-top: 1px solid #e7e2d9; padding: 12px 0 0; }
    #chat { height: 52vh !important; }
}
"""


# ---------------- settings data ----------------
def _ollama_models() -> list[str]:
    """The models the model server has, for the Settings dropdowns ([] if it is down)."""
    try:
        return gateway.list_models(purpose="list_models")
    except (httpx.HTTPError, ValueError, KeyError):
        return []


# ---------------- the navigable Memory rail ----------------
def go_pick(source, nav, last_cite):
    if source:
        nav = nav + [("doc", source)]
    return (nav, *_render(nav, last_cite))


def go_back(nav, last_cite):
    nav = nav[:-1] if len(nav) > 1 else nav
    return (nav, *_render(nav, last_cite))


def open_sources(turn_cites, cur_cite, nav, evt: gr.SelectData):
    """Click an answer bubble → show that turn's cited sources in the Memory tab."""
    idx = evt.index[0] if isinstance(evt.index, list) else evt.index
    cite = turn_cites.get(idx) or turn_cites.get(str(idx))
    if not cite or not cite.get("ids"):
        return (gr.skip(), gr.skip(), cur_cite, nav, *_render(nav, cur_cite))
    nav2 = [("files", None), ("cites", None)]
    return (
        gr.Tabs(selected="memory"),
        gr.Tabs(selected="memory-files"),
        cite,
        nav2,
        *_render(nav2, cite),
    )


# ---------------- settings ----------------
def apply_settings(
    primary,
    router,
    escalate,
    embed,
    reranker,
    top_k,
    rrf_k,
    thr,
    sysp,
    groundp,
    effort,
):
    # The gateway holds which local model answers, and the agent loop reads it at every
    # call — so this takes effect on the next message. (It used to set a module constant
    # the loop had already copied at import: the selector changed nothing.)
    gateway.set_primary_model(primary)
    _RESP.ESCALATE_MODEL = escalate.strip()
    _RESP.SYSTEM_PROMPT = sysp
    # Thinking-effort override: Auto hands it back to the difficulty classifier.
    _DELIB.FORCED = None if effort == "Auto" else effort.lower()
    _DEC.MODEL = router.strip()
    rag.EMBED_MODEL = embed.strip()
    rag.TOP_K = int(top_k)
    rag.RRF_K = int(rrf_k)
    rag.RERANK_THRESHOLD = float(thr)
    rag.RAG_SYSTEM_PROMPT = groundp
    if reranker.strip() != rag.RERANKER_NAME:
        rag.RERANKER_NAME = reranker.strip()
        rag._RERANKER = None
    return "✅ Applied — effective on the next message."


def apply_loop_settings(primary, escalate, embed, top_k, rrf_k, thr, sysp, thinking):
    """Apply on the turn loop: only the controls something on its path reads. The
    thinking setting and the primary model change the start of every request the model
    reads, so when either changes the model reads the current thread's next request
    again now, not during the next message."""
    before = (gateway.primary_model(), surface.thinking)
    gateway.set_primary_model(primary)
    surface.thinking = thinking.lower()
    _RESP.ESCALATE_MODEL = escalate.strip()  # the paid-model command's
    _RESP.SYSTEM_PROMPT = sysp  # the paid-model command's
    rag.EMBED_MODEL = embed.strip()
    rag.TOP_K = int(top_k)
    rag.RRF_K = int(rrf_k)
    rag.RERANK_THRESHOLD = float(thr)
    if (gateway.primary_model(), surface.thinking) != before:
        surface.read_ahead_soon(chat.current_thread(), db_path=chat.DB_PATH)
    return "✅ Applied — effective on the next message."


# ---------------- layout ----------------
# On the turn loop Settings shows only what the loop's path reads; on the old path the
# panel is as it was.
ON_LOOP = surface.LOOP == "engine"

# analytics_enabled=False: Gradio otherwise checks for a newer version and reports usage
# to its own servers when the layout is built and when the app launches.
with gr.Blocks(title="assistant", fill_height=True, analytics_enabled=False) as demo:
    cite_state = gr.State({"ids": [], "texts": []})
    nav_state = gr.State([("files", None)])
    turn_cites_state = gr.State({})
    pending_state = gr.State(None)  # a write awaiting Approve/Deny
    selected_memory_state = gr.State(None)
    memory_confirmation_state = gr.State(None)

    with gr.Row(equal_height=False, elem_id="assistant-layout"):
        with gr.Column(scale=1, elem_id="maincol"):
            with gr.Row():
                clear_btn = gr.Button("New chat", scale=0, size="sm", elem_id="newchat")
            chatbot = gr.Chatbot(elem_id="chat", show_label=False, autoscroll=True)
            # One fixed-height bottom slot: the full-width input OR the Approve/Deny
            # row occupies it, swapped by _reveal_approval — same spot, no reflow.
            with gr.Column(elem_id="composer"):
                msg = gr.MultimodalTextbox(
                    show_label=False,
                    elem_id="msgbox",
                    placeholder="Message   ·   /claude to ask Claude   ·   drop a file to remember it",
                    file_types=[".pdf", ".md", ".txt"],
                    submit_btn=True,
                )
                with gr.Row(elem_id="approvalbar"):
                    approve_btn = gr.Button(
                        "✓ Approve", variant="primary", visible=False, scale=1
                    )
                    deny_btn = gr.Button(
                        "✗ Deny", variant="stop", visible=False, scale=1
                    )
        with gr.Column(scale=0, min_width=360, elem_id="rail"):
            with gr.Tabs() as rail_tabs:
                with gr.Tab("Memory", id="memory") as memory_tab:
                    with gr.Tabs(elem_id="memory-views") as memory_views:
                        with gr.Tab("Saved facts", id="saved-facts") as saved_tab:
                            memory_select = gr.Radio(
                                [],
                                value=None,
                                label="Saved facts",
                                show_label=False,
                                interactive=True,
                                elem_id="saved-facts-list",
                            )
                            with gr.Group(
                                visible=False, elem_id="saved-fact-detail"
                            ) as memory_detail:
                                memory_summary = gr.HTML("")
                                with gr.Row(elem_id="saved-fact-actions"):
                                    memory_edit = gr.Button("Edit", size="sm")
                                    memory_forget = gr.Button("Forget…", size="sm")
                            with gr.Group(visible=False) as memory_editor:
                                memory_text = gr.Textbox(
                                    label="Edit saved fact", lines=3
                                )
                                with gr.Row():
                                    memory_cancel_edit = gr.Button(
                                        "Cancel edit", size="sm"
                                    )
                                    memory_save = gr.Button(
                                        "Save edit", size="sm", variant="primary"
                                    )
                            with gr.Group(
                                visible=False, elem_id="saved-fact-confirm"
                            ) as memory_confirmation:
                                gr.Markdown("**Forget this saved fact?**")
                                with gr.Row():
                                    memory_cancel_forget = gr.Button(
                                        "Keep fact", size="sm"
                                    )
                                    memory_confirm = gr.Button(
                                        "Confirm forget", variant="stop", size="sm"
                                    )
                            memory_message = gr.HTML(
                                visible=False, elem_id="saved-fact-status"
                            )
                            memory_reload = gr.Button(
                                "Refresh facts",
                                size="sm",
                                scale=0,
                                elem_id="saved-fact-refresh",
                            )
                        with gr.Tab("Files", id="memory-files"):
                            with gr.Row():
                                back_btn = gr.Button("← Back", scale=0, visible=False)
                            rail_title = gr.Markdown("")
                            selector = gr.Dropdown(
                                choices=[],
                                label="Your files",
                                interactive=True,
                                value=None,
                            )
                            content = gr.Markdown(
                                "*Select a file to read its contents.*",
                                elem_id="content",
                            )
                with gr.Tab("Flow", id="flow"):
                    flow_md = gr.Markdown(
                        "*Send a message to see the routing flow.*", elem_id="flow"
                    )
                with gr.Tab("Inbox", id="inbox") as inbox_tab:
                    inbox_select = gr.Radio(
                        [],
                        value=None,
                        label="Pending from background jobs",
                        interactive=True,
                        elem_id="inbox-list",
                    )
                    inbox_detail = gr.HTML("", visible=False)
                    with gr.Row(visible=False) as inbox_actions:
                        inbox_approve = gr.Button(
                            "✓ Approve", variant="primary", size="sm"
                        )
                        inbox_deny = gr.Button("✗ Deny", variant="stop", size="sm")
                    inbox_status = gr.HTML("", visible=False)
                    with gr.Row():
                        inbox_refresh = gr.Button("Refresh", size="sm", scale=0)
                        inbox_scan = gr.Button(
                            "🔎 Scan email for commitments", size="sm", scale=0
                        )
                        inbox_demo = gr.Button(
                            "⏱ Schedule demo job (+1 min)", size="sm", scale=0
                        )
                    gr.Markdown("---\n#### Briefs & notifications")
                    inbox_briefs = gr.Radio(
                        [],
                        value=None,
                        label="",
                        interactive=True,
                        elem_id="briefs-list",
                    )
                    inbox_brief_body = gr.Markdown("")
                    inbox_brief_now = gr.Button(
                        "⏱ Run morning brief in 1 min", size="sm", scale=0
                    )
                    inbox_timer = gr.Timer(3.0, active=True)
                with gr.Tab("Review", id="review") as review_tab:
                    gr.Markdown("#### Documents held for review")
                    review_select = gr.Radio(
                        [],
                        value=None,
                        label="Near-duplicate uploads",
                        interactive=True,
                        elem_id="review-list",
                    )
                    review_detail = gr.HTML("", visible=False)
                    with gr.Row(visible=False) as review_actions:
                        review_keep = gr.Button("Keep both", size="sm")
                        review_replace = gr.Button(
                            "Replace", variant="primary", size="sm"
                        )
                        review_cancel = gr.Button("Cancel", variant="stop", size="sm")
                    review_status = gr.HTML("", visible=False)
                    review_refresh = gr.Button("Refresh", size="sm", scale=0)
                with gr.Tab("Chats", id="chats") as chats_tab:
                    gr.Markdown("#### Conversations")
                    chats_new = gr.Button("＋ New chat", size="sm")
                    chats_select = gr.Radio(
                        [],
                        value=None,
                        label="Your chats",
                        interactive=True,
                        elem_id="chats-list",
                    )
                    with gr.Row(visible=False) as chats_actions:
                        chats_resume = gr.Button("Resume", variant="primary", size="sm")
                        chats_pin = gr.Button("Pin / Unpin", size="sm")
                    chats_refresh = gr.Button("Refresh", size="sm", scale=0)
                with gr.Tab("Settings", id="settings"):
                    ollama = _ollama_models()
                    with gr.Accordion("Models", open=True):
                        s_primary = gr.Dropdown(
                            ollama,
                            value=gateway.primary_model(),
                            allow_custom_value=True,
                            label="Primary local model",
                        )
                        s_router = gr.Dropdown(
                            ollama,
                            value=_DEC.MODEL,
                            allow_custom_value=True,
                            label="Router model",
                            visible=not ON_LOOP,  # the loop has no router
                        )
                        s_escalate = gr.Textbox(
                            _RESP.ESCALATE_MODEL,
                            label="Paid model (/claude only)"
                            if ON_LOOP
                            else "Escalate model (Claude)",
                        )
                        s_embed = gr.Textbox(rag.EMBED_MODEL, label="Embedding model")
                        s_reranker = gr.Textbox(
                            rag.RERANKER_NAME,
                            label="Reranker model",
                            visible=not ON_LOOP,  # read only when reranking is on
                        )
                        if ON_LOOP:
                            s_effort = gr.Dropdown(
                                ["Off", "Low", "High"],
                                value=surface.thinking.capitalize(),
                                label="Thinking",
                                info="How much the model thinks before every answer. "
                                "Off answers at once. Low gets more look-ups right "
                                "but starts a few seconds later, and can think for "
                                "half a minute on open-ended requests. Takes effect "
                                "on the next message.",
                            )
                        else:
                            s_effort = gr.Dropdown(
                                ["Auto", "Off", "Low", "High"],
                                value="Auto",
                                label="Thinking effort (override)",
                                info="Auto = the difficulty classifier decides per "
                                "turn; Off/Low/High forces every turn.",
                            )
                    with gr.Accordion("Background jobs", open=True):
                        s_jobs_on = gr.Checkbox(
                            value=jobs_enabled(),
                            label="Background jobs enabled (kill switch)",
                        )
                        s_jobs_status = gr.HTML("", visible=False)
                    with gr.Accordion("Retrieval", open=True):
                        s_topk = gr.Slider(
                            1, 50, value=rag.TOP_K, step=1, label="Top-K"
                        )
                        s_rrfk = gr.Slider(
                            1, 200, value=rag.RRF_K, step=1, label="RRF k"
                        )
                        s_thr = gr.Number(
                            value=rag.RERANK_THRESHOLD,
                            label="Rerank keep-threshold",
                            minimum=0,
                            maximum=1,
                        )
                    with gr.Accordion("Prompts", open=False):
                        s_sys = gr.Textbox(
                            _RESP.SYSTEM_PROMPT,
                            label="System prompt (/claude only)"
                            if ON_LOOP
                            else "System prompt",
                            lines=3,
                        )
                        s_ground = gr.Textbox(
                            rag.RAG_SYSTEM_PROMPT,
                            label="Grounding prompt",
                            lines=6,
                            visible=not ON_LOOP,  # nothing reads it
                        )
                    apply_btn = gr.Button("Apply", variant="primary")
                    apply_status = gr.Markdown("")

    render_out = [rail_title, back_btn, selector, content]
    saved_out = [
        memory_select,
        selected_memory_state,
        memory_detail,
        memory_summary,
        memory_editor,
        memory_text,
        memory_confirmation,
        memory_confirmation_state,
        memory_message,
    ]
    demo.load(memory_panel.load_memories, outputs=saved_out)
    for change in (
        memory_tab.select,
        saved_tab.select,
        memory_select.input,
        memory_reload.click,
    ):
        change(memory_panel.load_memories, [memory_select], saved_out)
    memory_edit.click(
        memory_panel.open_edit,
        [selected_memory_state],
        [memory_editor, memory_text, memory_confirmation, memory_confirmation_state],
    )
    memory_forget.click(
        memory_panel.open_confirmation,
        [selected_memory_state],
        [memory_editor, memory_confirmation, memory_confirmation_state],
    )
    memory_cancel_edit.click(lambda: gr.update(visible=False), outputs=memory_editor)
    memory_cancel_forget.click(
        lambda: (gr.update(visible=False), None),
        outputs=[memory_confirmation, memory_confirmation_state],
    )
    memory_save.click(
        memory_panel.save_edit, [selected_memory_state, memory_text], saved_out
    )
    memory_confirm.click(
        memory_panel.forget,
        [memory_confirmation_state],
        saved_out,
        api_visibility="private",
    )
    inbox_out = [inbox_select, inbox_detail, inbox_actions, inbox_status]
    demo.load(inbox_panel.load_inbox, outputs=inbox_out)
    for ev in (inbox_tab.select, inbox_select.input, inbox_refresh.click):
        ev(inbox_panel.load_inbox, [inbox_select], inbox_out)
    inbox_timer.tick(
        inbox_panel.load_inbox,
        [inbox_select],
        inbox_out,
        queue=False,
        api_visibility="private",
        show_progress="hidden",
    )
    inbox_approve.click(inbox_panel.approve, [inbox_select], inbox_out)
    inbox_deny.click(inbox_panel.deny, [inbox_select], inbox_out)

    review_out = [review_select, review_detail, review_actions, review_status]
    demo.load(review_panel.load_review, outputs=review_out)
    for ev in (review_tab.select, review_select.input, review_refresh.click):
        ev(review_panel.load_review, [review_select], review_out)
    review_keep.click(review_panel.keep_both, [review_select], review_out)
    review_replace.click(review_panel.replace, [review_select], review_out)
    review_cancel.click(review_panel.cancel, [review_select], review_out)

    # --- Chats rail: list / pin (new and resume are the chat's, wired below) ---
    chats_out = [chats_select, chats_actions]
    demo.load(chats_panel.load_chats, [chats_select], chats_out)
    for ev in (chats_tab.select, chats_select.input, chats_refresh.click):
        ev(chats_panel.load_chats, [chats_select], chats_out)
    chats_pin.click(chats_panel.toggle_pin, [chats_select], chats_out)
    inbox_demo.click(_schedule_demo_job, None, inbox_status)
    inbox_scan.click(_scan_now, None, inbox_status)
    s_jobs_on.change(_toggle_jobs, [s_jobs_on], s_jobs_status)

    briefs_out = [inbox_briefs, inbox_brief_body]
    demo.load(inbox_panel.load_briefs, outputs=briefs_out)
    inbox_briefs.input(inbox_panel.load_briefs, [inbox_briefs], briefs_out)
    inbox_timer.tick(
        inbox_panel.load_briefs,
        [inbox_briefs],
        briefs_out,
        queue=False,
        api_visibility="private",
        show_progress="hidden",
    )
    inbox_brief_now.click(_run_brief_soon, None, inbox_status)

    # --- the chat: the turn loop's, or the old path's ---
    (chat if ON_LOOP else legacy_chat).wire(
        Components(
            demo=demo,
            msg=msg,
            chatbot=chatbot,
            approve_btn=approve_btn,
            deny_btn=deny_btn,
            clear_btn=clear_btn,
            cite_state=cite_state,
            nav_state=nav_state,
            turn_cites_state=turn_cites_state,
            pending_state=pending_state,
            flow_md=flow_md,
            chats_new=chats_new,
            chats_resume=chats_resume,
            chats_select=chats_select,
            render_out=render_out,
        )
    )

    chatbot.select(
        open_sources,
        [turn_cites_state, cite_state, nav_state],
        [rail_tabs, memory_views, cite_state, nav_state, *render_out],
    )
    selector.input(go_pick, [selector, nav_state, cite_state], [nav_state, *render_out])
    back_btn.click(go_back, [nav_state, cite_state], [nav_state, *render_out])
    if ON_LOOP:
        apply_btn.click(
            apply_loop_settings,
            [s_primary, s_escalate, s_embed, s_topk, s_rrfk, s_thr, s_sys, s_effort],
            apply_status,
        )
        # the thinking control shows the value in use, also after a page reload
        demo.load(lambda: surface.thinking.capitalize(), None, s_effort)
    else:
        apply_btn.click(
            apply_settings,
            [
                s_primary,
                s_router,
                s_escalate,
                s_embed,
                s_reranker,
                s_topk,
                s_rrfk,
                s_thr,
                s_sys,
                s_ground,
                s_effort,
            ],
            apply_status,
        )
    demo.load(_render, [nav_state, cite_state], render_out)


def main() -> None:
    # The clock is the real date (clock.today()) and the persona loaders slide Emma's fixtures
    # onto it, so the demo shows a CURRENT world — "today" has today's events. Pin a specific
    # day by exporting ASSISTANT_TODAY=YYYY-MM-DD before launch (e.g. to reproduce a dated
    # scenario); a stale data/assistant.db keeps its already-seeded dates, so delete it to
    # re-seed onto the current window.
    # Keep the local model in memory for as long as the app is up, start loading it now on
    # a background thread (the UI comes up meanwhile), and unload it on a clean exit. Before
    # this the GUI never warmed the model, and the server dropped it after five idle
    # minutes — so the first message after start-up or after a pause paid the whole load.
    gateway.keep_loaded()
    # Carry the old stored messages into the record, say which loop answers, and (on the
    # loop) have the model read the current thread's next request while the window
    # comes up.
    surface.start(conversations.current_thread_id())
    # Register the real recurring jobs, then start the scheduler. (Jobs live in the
    # in-memory store, so they are re-registered on each launch — see 9.1 parking note.)
    schedule_job(_scheduler, morning_brief_job(), "cron", hour=7, minute=0)
    # Daily suggestion scan: read new mail, queue any dated commitments for approval.
    _scheduler.add_job(
        _run_scan, "cron", hour=7, minute=5, id="suggest-scan", replace_existing=True
    )
    # Retire idle chat threads: summarise the whole thread, flip it to compacted.
    _scheduler.add_job(
        _run_retirement,
        "interval",
        minutes=conv_retirement.SWEEP_INTERVAL_MINUTES,
        id="conversation-retirement",
        replace_existing=True,
    )
    # Harvest retired threads into memory + the detail store (the deliberate distiller),
    # then delete long-idle harvested threads' raw content (D4).
    _scheduler.add_job(
        _run_harvest,
        "interval",
        minutes=conv_retirement.SWEEP_INTERVAL_MINUTES,
        id="conversation-harvest",
        replace_existing=True,
    )
    # Recover approval-writes orphaned by a crash (stuck 'executing' -> flagged for review).
    _scheduler.add_job(
        _run_pending_recovery,
        "interval",
        minutes=conv_retirement.SWEEP_INTERVAL_MINUTES,
        id="pending-recovery",
        replace_existing=True,
    )
    _scheduler.add_job(
        _run_thread_delete,
        "cron",
        hour=4,
        minute=0,
        id="conversation-delete",
        replace_existing=True,
    )
    _scheduler.start()  # background jobs run while the app is up
    start_worker()  # dedicated ingestion worker drains the queue (K0.1)
    atexit.register(stop_worker)
    demo.launch(
        theme=gr.themes.Monochrome(),
        css=CSS + memory_panel.CSS + inbox_panel.CSS,
        # Reject oversized uploads at the server, before they're read into memory
        # (matches the ingest-side MAX_UPLOAD_BYTES cap).
        max_file_size="25mb",
    )


if __name__ == "__main__":
    main()
