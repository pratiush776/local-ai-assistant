"""The window's chat (gui/chat.py), driven as the generators Gradio runs, without a
browser.

Every test runs the real loop against the scripted model server
(tests/fake_model_server.py) with a scratch database; tools are stubbed; the paid
model's client is a stand-in (tests/fake_claude.py) that fails the test unless a test
scripts it.
"""

import copy
import importlib
import sqlite3
import threading
import time
from collections import deque
from pathlib import Path
from types import SimpleNamespace

import gradio as gr
import pytest
from fake_claude import Answer, FakeClaude
from fake_model_server import Stalled, final, piece, reply, tool_call

from assistant import clock, surface
from assistant.agent import between_turns, engine
from assistant.context import builder
from assistant.conversations import record
from assistant.conversations import store as conversations
from assistant.gui import app, chat, turn_view
from assistant.models import claude, gateway
from assistant.tools import registry
from assistant.tools.tool import ToolResult
from assistant.trace import recorder

MODEL = "maternion/spark-x2.6:4b"
REMIND = tool_call("add_reminder", {"text": "call Dana", "date": "2024-05-16"})
READ_AHEAD_REPLY = reply("Ok", done_reason="length", output_tokens=1)


@pytest.fixture
def db(tmp_path):
    return tmp_path / "app.db"


@pytest.fixture
def window(db, monkeypatch):
    """The window on a scratch database: tools stubbed (`ran.calls` lists what ran),
    traces folded but not written (`ran.traces`), the paid model a stand-in with
    nothing scripted (`ran.paid`): an unscripted paid call fails the test."""
    state = SimpleNamespace(calls=[], results={}, traces=[], paid=FakeClaude())
    monkeypatch.setattr(chat, "DB_PATH", db)
    monkeypatch.setattr(surface, "thinking", "low")
    # no file list from the default store
    monkeypatch.setattr(turn_view, "_choices", list)

    def execute(name, args):
        state.calls.append((name, args))
        result = state.results.get(name, f"{name} ok")
        return result if isinstance(result, ToolResult) else ToolResult(result)

    monkeypatch.setattr(registry, "run", execute)
    monkeypatch.setattr(
        chat,
        "capture",
        lambda text, events, thread_id: state.traces.append(
            recorder.record_turn(text, events, thread_id=thread_id)
        ),
    )

    monkeypatch.setattr(claude, "client", state.paid)
    started = background_threads(monkeypatch)
    yield state
    with chat._reading_lock:
        chat._reading.clear()
    for thread in started:  # nothing of this test reaches the next one's model server
        thread.join(5)


def background_threads(monkeypatch) -> list[threading.Thread]:
    """The threads `surface` starts (read-aheads, a turn finishing after `done`), kept
    so the test can wait for them."""
    started = []

    def tracked(target, *args):
        thread = threading.Thread(target=target, args=args, daemon=True)
        thread.start()
        started.append(thread)

    monkeypatch.setattr(surface, "_in_background", tracked)
    return started


def frames_of(handler) -> list:
    """Every frame a handler yields, as it was when yielded (Gradio sends each one at
    once; the handler goes on changing the same chat list afterwards)."""
    return [copy.deepcopy(frame) for frame in handler]


def send(text, display=None, *, files=None):
    """One message, run to its end: every frame the handler yields."""
    payload = {"text": text, "files": files or []}
    empty = {"ids": [], "texts": []}
    return frames_of(chat.chat_fn(payload, display or [], empty, {}, None))


def bubble(frame) -> str:
    return frame[1][-1]["content"]


def eventually(check, what: str, seconds: float = 5) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if check():
            return
        time.sleep(0.01)
    raise AssertionError(f"{what} did not happen within {seconds} s")


def current(db):
    return conversations.current_thread_id(db_path=db)


def notes(db, thread_id):
    return [
        (e.payload["what"], e.payload["data"])
        for e in record.entries(thread_id, db_path=db)
        if e.kind == "note"
    ]


def by_purpose(answers, summaries=()):
    """Answer each call by its purpose: the turn's calls from `answers`, a summary from
    `summaries`, a read-ahead with its one token."""
    answers, summaries = deque(answers), deque(summaries)

    def answer(seen):
        if seen.purpose == "read_ahead":
            return READ_AHEAD_REPLY
        return (summaries if seen.purpose == "summary" else answers).popleft()

    return answer


def agent_steps(model_server):
    return [r for r in model_server.chats if r.purpose == "agent_step"]


def read_aheads(model_server):
    return [r for r in model_server.requests if r.purpose == "read_ahead"]


# ---------- 1. a turn with one tool ----------


def test_a_turn_with_one_tool_is_drawn_recorded_and_traced(model_server, db, window):
    model_server.script(
        final(
            tool_calls=[tool_call("web_search", {"query": "rain tomorrow"})],
            prompt_tokens=1200,
            output_tokens=18,
        ),
        reply(pieces=["It will ", "rain."], prompt_tokens=1500, output_tokens=9),
    )

    frames = send("will it rain tomorrow?")

    thread_id = current(db)
    answer_at = next(i for i, f in enumerate(frames) if "It will" in bubble(f))
    assert any("using web_search" in bubble(f) for f in frames[:answer_at])
    last = bubble(frames[-1])
    assert last.startswith("It will rain.")
    assert "<sub>" in last and last.rstrip().endswith("s</sub>")  # the time line
    assert "·" not in last.split("\n\n")[-1]  # the time alone: no model named
    assert frames[-1][7] is None  # nothing waits
    assert engine.history(thread_id, db_path=db) == [
        {"role": "user", "content": "will it rain tomorrow?"},
        {"role": "assistant", "content": "It will rain."},
    ]
    assert conversations.get_thread(thread_id, db_path=db).title == (
        "will it rain tomorrow?"
    )
    flow = frames[-1][3]
    assert "web_search" in flow and "web_search ok" in flow
    for total in ("steps: 2", "model:", "tools:", "tokens: 2700 read · 27 written"):
        assert total in flow
    assert "wall clock:" in flow
    [trace] = window.traces
    assert trace["answer"] == "It will rain."
    assert [s["type"] for s in trace["steps"]] == ["call", "result"]
    assert {"model_ms", "tools_ms"} <= set(trace["timings_ms"])
    assert trace["tokens"]["input_tokens"] == 2700
    assert trace["tokens"]["steps"] == 2
    assert trace["model"] == MODEL


def _noted(monkeypatch) -> list:
    """Attaching files stubbed at the ingestion seam: `noted` lists what was handed
    over, and each file gets the note the real one writes."""
    noted = []

    def remember(files):
        noted.extend(files)
        return [f"📎 **{Path(f).name}** — ingesting in the background." for f in files]

    monkeypatch.setattr(chat, "_remember", remember)
    return noted


def test_a_file_dropped_without_a_message_is_noted_and_starts_no_turn(
    model_server, db, window, monkeypatch
):
    noted = _noted(monkeypatch)
    shown = [
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": "Hello."},
    ]

    frames = send("", shown, files=["/somewhere/lease.pdf"])

    assert noted == ["/somewhere/lease.pdf"]
    [frame] = frames
    assert frame[1] == [
        *shown,
        {
            "role": "assistant",
            "content": "📎 **lease.pdf** — ingesting in the background.",
        },
    ]
    assert frame[7] is None  # nothing waits
    # no turn: no thread was made, nothing recorded, the model was not asked
    assert conversations.list_threads(db_path=db) == []
    assert agent_steps(model_server) == []


def test_a_file_dropped_with_a_message_is_noted_before_the_turn(
    model_server, db, window, monkeypatch
):
    noted = _noted(monkeypatch)
    model_server.script(*[by_purpose([reply("It runs to June.")])] * 4)

    frames = send("when does the lease end?", files=["/somewhere/lease.pdf"])

    assert noted == ["/somewhere/lease.pdf"]
    assert [m["role"] for m in frames[-1][1]] == ["assistant", "user", "assistant"]
    assert frames[-1][1][0]["content"].startswith("📎 **lease.pdf**")
    assert bubble(frames[-1]).startswith("It runs to June.")
    # the note is the window's, not the conversation's: the record holds the turn only
    assert engine.history(current(db), db_path=db) == [
        {"role": "user", "content": "when does the lease end?"},
        {"role": "assistant", "content": "It runs to June."},
    ]


# ---------- 2. a write that needs approval ----------


def ask_for_a_reminder(model_server):
    model_server.script(final(tool_calls=[REMIND]))
    frames = send("remind me to call Dana")
    assert turn_view.APPROVAL_MARK in bubble(frames[-1])
    return frames


def decide_on(frames, approved=True):
    last = frames[-1]
    handler = chat.approve_click if approved else chat.deny_click
    return frames_of(handler(last[7], last[1], last[2], last[4]))


def test_approve_runs_the_tool_once_and_the_card_leaves_the_same_bubble(
    model_server, db, window
):
    asked = ask_for_a_reminder(model_server)
    model_server.script(reply("Dana is on your list."))  # after the yes: dropped
    thread_id = current(db)
    waiting = engine.pending_approval(thread_id, db_path=db)
    assert asked[-1][7] == {
        "thread_id": thread_id,
        "request_id": waiting["request_id"],
    }  # exactly the ids: nothing of the run
    assert "call Dana" in bubble(asked[-1])

    done = decide_on(asked)

    assert window.calls == [
        ("add_reminder", {"text": "call Dana", "date": "2024-05-16"})
    ]
    assert len(done[-1][1]) == len(asked[-1][1])  # the same bubble
    # the card was the confirmation: the model is asked once more, and none of its
    # text, nor the fact line, is shown
    assert turn_view.APPROVAL_MARK not in bubble(done[-1])
    assert "Dana is on your list." not in bubble(done[-1])
    assert "Reminder added:" not in bubble(done[-1])
    assert len(model_server.chats) == 2
    assert done[-1][7] is None
    assert engine.pending_approval(thread_id, db_path=db) is None


def test_deny_shows_the_declined_result_then_the_answer(model_server, db, window):
    asked = ask_for_a_reminder(model_server)
    model_server.script(reply("Alright, I did not set it."))

    done = decide_on(asked, approved=False)

    assert window.calls == []
    assert "declined" in done[-1][3]  # the declined result, in the Flow tab
    assert bubble(done[-1]).startswith("Alright, I did not set it.")


def test_a_second_approve_redraws_from_the_record_and_runs_nothing(
    model_server, db, window
):
    asked = ask_for_a_reminder(model_server)
    model_server.script(reply("Done."))
    decide_on(asked)
    calls_before = len(model_server.chats)

    again = decide_on(asked)  # the same request, clicked again

    assert window.calls == [
        ("add_reminder", {"text": "call Dana", "date": "2024-05-16"})
    ]
    assert len(model_server.chats) == calls_before
    [frame] = again
    assert frame[1][:-1] == engine.history(current(db), db_path=db)
    assert bubble(frame) == chat.NO_LONGER_WAITING
    assert frame[7] is None


# ---------- 3. after `done` the handler does not wait ----------


def fixed_part():
    return builder.build(
        [],
        instructions=f"{engine.INSTRUCTIONS}\n\n{clock.date_line()}",
        tools=registry.menu(),
        settings=engine.context_settings(MODEL),
    ).sizes.before_current_turn


def test_the_handler_ends_at_done_while_the_summary_runs_on(
    model_server, db, window, monkeypatch
):
    fixed = fixed_part()
    context = builder.Settings(
        window=16_384,
        chars_per_token=engine.CHARS_PER_TOKEN,
        summarise_above=fixed + 500,
        summarise_down_to=fixed + 150,
        summary_allowance=60,
    )
    monkeypatch.setattr(surface, "settings", lambda: engine.Settings(context=context))
    thread_id = conversations.start_new(db_path=db)
    long_answer = "Here is a long and careful answer about the trip. " * 12
    for n in range(6):
        turn_id = record.new_turn_id()
        record.append_user(
            thread_id, turn_id, f"question {n}", surface="gui", db_path=db
        )
        record.append_assistant(
            thread_id, turn_id, long_answer, stop_reason="stop", db_path=db
        )
    stalled = Stalled()
    model_server.script(*[by_purpose([reply("First.")], [stalled])] * 2)

    began = time.monotonic()
    frames = send("one more")
    took = time.monotonic() - began

    assert took < 1.0, f"the handler waited {took:.2f} s after done"
    assert bubble(frames[-1]).startswith("First.")
    assert stalled.stalled.wait(5), "the summary never started"
    assert engine.cancel(thread_id) is True
    assert stalled.closed.wait(5), "the stalled summary call was not closed"


# ---------- 4. a handler that goes away ----------


def test_closing_the_handler_mid_answer_records_the_turn_as_stopped(
    model_server, db, window
):
    stalled = Stalled(before=piece("The forecast is "))
    model_server.script(stalled)
    handler = chat.chat_fn(
        {"text": "forecast?"}, [], {"ids": [], "texts": []}, {}, None
    )
    for frame in handler:
        if "The forecast is" in bubble(frame):
            break

    handler.close()  # Gradio closes it when the job ends early

    assert stalled.closed.wait(5)
    thread_id = current(db)
    assert engine.history(thread_id, db_path=db)[-1] == {
        "role": "assistant",
        "content": "The forecast is ",
    }
    assert ("cancelled", {"by": "surface"}) in notes(db, thread_id)


def test_a_handler_left_suspended_does_not_block_the_thread(model_server, db, window):
    stalled = Stalled(before=piece("The forecast is "))
    model_server.script(stalled, reply("Second answer."))
    first = chat.chat_fn({"text": "forecast?"}, [], {"ids": [], "texts": []}, {}, None)
    for frame in first:  # the browser went away here: never resumed, never closed
        if "The forecast is" in bubble(frame):
            break

    began = time.monotonic()
    frames = send("and tomorrow?")

    assert time.monotonic() - began < 1.0
    assert bubble(frames[-1]).startswith("Second answer.")
    thread_id = current(db)
    assert engine.history(thread_id, db_path=db) == [
        {"role": "user", "content": "forecast?"},
        {"role": "assistant", "content": "The forecast is "},
        {"role": "user", "content": "and tomorrow?"},
        {"role": "assistant", "content": "Second answer."},
    ]
    stops = [d.get("stopped") for n, d in notes(db, thread_id) if n == "cleared"]
    assert stops == ["cancelled", None]
    assert stalled.closed.wait(5)
    first.close()  # resumed or closed later, it changes nothing


def keep_the_streams(monkeypatch) -> list:
    """Every stream the window opens on the loop, kept by the test as well: so a stream
    that is merely forgotten (and closed only when Python collects it) can be told from
    one the window closed itself."""
    kept = []
    for name in ("run_turn", "resolve_approval"):
        real = getattr(engine, name)

        def opening(*args, _real=real, **kwargs):
            stream = _real(*args, **kwargs)
            kept.append(stream)
            return stream

        monkeypatch.setattr(engine, name, opening)
    return kept


def closed(stream) -> bool:
    return stream.gi_frame is None


def test_closing_the_handler_closes_the_loops_stream_itself(
    model_server, db, window, monkeypatch
):
    kept = keep_the_streams(monkeypatch)
    stalled = Stalled(before=piece("The forecast is "))
    model_server.script(stalled)
    handler = chat.chat_fn(
        {"text": "forecast?"}, [], {"ids": [], "texts": []}, {}, None
    )
    for frame in handler:
        if "The forecast is" in bubble(frame):
            break
    [stream] = kept
    assert not closed(stream)

    handler.close()

    # closed by the window, not left for the garbage collector: the test still holds it
    assert closed(stream)
    assert ("cancelled", {"by": "surface"}) in notes(db, current(db))
    assert stalled.closed.wait(5)


def test_a_decision_closes_the_stream_its_pause_left_open(
    model_server, db, window, monkeypatch
):
    kept = keep_the_streams(monkeypatch)
    model_server.script(final(tool_calls=[REMIND]), reply("Dana is on your list."))
    asking = chat.chat_fn(
        {"text": "remind me to call Dana"}, [], {"ids": [], "texts": []}, {}, None
    )
    pause = None
    for frame in asking:  # the browser went away at the approval card: never resumed
        if frame[7] is not None:
            pause = copy.deepcopy(frame)
            break
    [left_open] = kept
    assert pause is not None and not closed(left_open)

    frames = frames_of(chat.approve_click(pause[7], pause[1], pause[2], pause[4]))

    assert closed(left_open)  # the decision took the thread over before carrying on
    # the turn carried on to its end: no question waits, and the card is gone
    assert frames[-1][7] is None
    assert turn_view.APPROVAL_MARK not in bubble(frames[-1])
    assert [name for name, _ in window.calls] == ["add_reminder"]
    asking.close()  # resumed or closed later, it changes nothing


# ---------- 5. thinking ----------


def apply(**changed):
    fields = {
        "primary": gateway.primary_model(),
        "escalate": claude.MODEL,
        "embed": app.rag.EMBED_MODEL,
        "top_k": app.rag.TOP_K,
        "rrf_k": app.rag.RRF_K,
        "thr": app.rag.RERANK_THRESHOLD,
        "sysp": claude.SYSTEM_PROMPT,
        "thinking": surface.thinking.capitalize(),
    }
    return app.apply_settings(**{**fields, **changed})


@pytest.mark.parametrize(
    ("choice", "think"), [("Off", False), ("Low", "low"), ("High", "high")]
)
def test_the_thinking_setting_reaches_the_wire_on_the_next_message(
    model_server, db, window, choice, think
):
    model_server.script(*[by_purpose([reply("Fine.")])] * 4)

    apply(thinking=choice)
    send("hello")

    assert surface.thinking == choice.lower()
    assert agent_steps(model_server)[-1].json["think"] == think


# ---------- 6. /claude ----------


def test_claude_goes_through_the_paid_command_and_the_loop_sees_it(
    model_server, db, window, monkeypatch
):
    monkeypatch.setattr(claude, "MODEL", "claude-x")
    window.paid.script(
        Answer(["Tides follow ", "the moon."], input_tokens=31, output_tokens=6)
    )
    model_server.script(reply("Hello."), reply("Yes, the moon."))
    send("hi")
    thread_id = current(db)

    frames = send("/claude why are there tides?")

    [sent] = window.paid.calls
    assert sent["messages"] == [
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": "Hello."},
        {"role": "user", "content": "why are there tides?"},
    ]
    assert sent["model"] == "claude-x"
    last = bubble(frames[-1])
    assert last.startswith("Tides follow the moon.")
    # the line under the answer names the model that answered, then the time
    assert "\n\n<sub>claude-x · " in last and last.rstrip().endswith("s</sub>")
    flow = frames[-1][3]
    assert "- Asking Claude…" in flow
    for total in ("- model: claude-x", "- tokens: 31 read · 6 written", "wall clock:"):
        assert total in flow
    assert "steps:" not in flow
    assert ("answered_by", {"model": "claude-x"}) in notes(db, thread_id)
    send("so the moon does it?")
    sent = agent_steps(model_server)[-1].json["messages"]
    assert {"role": "assistant", "content": "Tides follow the moon."} in [
        {"role": m["role"], "content": m["content"]} for m in sent
    ]


def test_claude_on_a_busy_thread_shows_the_status_and_records_nothing(
    model_server, db, window, monkeypatch
):
    window.paid.script(Answer(["Tides follow the moon."]))
    monkeypatch.setattr(surface, "settings", lambda: engine.Settings(turn_seconds=0.2))
    thread_id = conversations.start_new(db_path=db)
    held = between_turns.thread_lock(thread_id)
    assert held.acquire(timeout=1)
    try:
        frames = send("/claude why are there tides?")
    finally:
        held.release()

    assert surface.NOT_SAVED in bubble(frames[-1])
    assert surface.NOT_SAVED in frames[-1][3]
    assert record.entries(thread_id, db_path=db) == []


# ---------- 7. page load ----------


def test_a_page_load_draws_the_conversation_from_the_record(model_server, db, window):
    model_server.script(reply("Hello."))
    send("hi")

    assert chat.load_thread() == (engine.history(current(db), db_path=db), None)


def test_a_waiting_approval_survives_a_reload_and_a_restart(model_server, db, window):
    ask_for_a_reminder(model_server)
    thread_id = current(db)

    display, kept = chat.load_thread()  # a fresh page, as after a restart

    assert turn_view.APPROVAL_MARK in display[-1]["content"]
    assert kept == {
        "thread_id": thread_id,
        "request_id": engine.pending_approval(thread_id, db_path=db)["request_id"],
    }
    assert turn_view._reveal_approval(display)[1].visible is True
    model_server.script(reply("Done."))
    frames = frames_of(chat.approve_click(kept, display, {"ids": [], "texts": []}, {}))
    assert window.calls == [
        ("add_reminder", {"text": "call Dana", "date": "2024-05-16"})
    ]
    # the card was the confirmation: the card is gone, and the reply after the yes
    # ("Done.", asking for no tool) is not shown
    assert frames[-1][7] is None
    assert turn_view.APPROVAL_MARK not in bubble(frames[-1])
    assert "Done." not in bubble(frames[-1])


def test_a_page_load_with_no_current_thread_creates_none(db, window):
    assert chat.load_thread() == ([], None)
    assert conversations.list_threads(db_path=db) == []
    assert current(db) is None


# ---------- 8. resume, apply, new chat, deleted threads ----------


def test_resume_draws_the_thread_makes_it_current_and_reads_it_ahead_once(
    model_server, db, window, monkeypatch
):
    model_server.script(*[by_purpose([reply("Hello."), reply("Bye.")])] * 6)
    send("hi")
    first = current(db)
    conversations.start_new(db_path=db)
    monkeypatch.setattr(surface, "thinking", "high")

    frame = chat.resume_chat(first)

    assert frame[1] == engine.history(first, db_path=db)
    assert current(db) == first
    eventually(lambda: read_aheads(model_server), "the read-ahead")
    time.sleep(0.2)
    [ahead] = read_aheads(model_server)
    assert ahead.json["think"] == "high"
    assert "Hello." in str(ahead.json["messages"])


def test_apply_reads_ahead_only_when_thinking_or_the_model_changed(
    model_server, db, window
):
    model_server.script(*[by_purpose([reply("Hello.")])] * 6)
    send("hi")

    apply()  # nothing changed
    time.sleep(0.2)
    assert read_aheads(model_server) == []

    apply(thinking="High")
    eventually(lambda: read_aheads(model_server), "the read-ahead")
    time.sleep(0.2)
    [ahead] = read_aheads(model_server)
    assert ahead.json["think"] == "high"

    apply(primary="another-model:2b")
    eventually(lambda: len(read_aheads(model_server)) == 2, "the second read-ahead")
    assert read_aheads(model_server)[-1].json["model"] == "another-model:2b"


def wired(component, event):
    return [
        fn.fn
        for fn in app.demo.fns.values()
        if (component._id, event) in [tuple(t) for t in fn.targets]
    ]


def test_both_new_chat_buttons_start_a_new_thread(model_server, db, window):
    assert wired(app.clear_btn, "click") == [chat.new_chat]
    assert wired(app.chats_new, "click") == [chat.new_chat]
    model_server.script(reply("Hello."))
    send("hi")
    before = current(db)

    model_server.script(*[READ_AHEAD_REPLY] * 4)
    sent = len(model_server.chats)

    frame = chat.new_chat()

    assert current(db) != before
    assert frame[1] == [] and frame[8] is None
    # the model reads the part a new chat begins with, once, with the thinking of now
    eventually(lambda: len(model_server.chats) > sent, "the read-ahead")
    time.sleep(0.2)
    [ahead] = model_server.chats[sent:]
    assert ahead.purpose == "read_ahead"
    assert [m["role"] for m in ahead.json["messages"]] == ["system"]
    assert ahead.json["think"] == "low"  # this fixture's setting


def delete(db, thread_id):
    with sqlite3.connect(db) as con:
        con.execute(
            "UPDATE conversations SET status = 'deleted' WHERE thread_id = ?",
            (thread_id,),
        )


def test_a_deleted_thread_is_never_current_and_never_drawn(model_server, db, window):
    model_server.script(reply("Hello."))
    send("hi")
    gone = current(db)
    delete(db, gone)

    assert chat.load_thread() == ([], None)
    assert chat.resume_chat(gone)[1] == []
    assert conversations.ensure_current_thread(db_path=db) != gone
    assert current(db) != gone


def test_ensure_current_thread_starts_a_new_thread_in_place_of_a_deleted_one(db):
    first = conversations.start_new(db_path=db)
    assert conversations.ensure_current_thread(db_path=db) == first
    delete(db, first)

    second = conversations.ensure_current_thread(db_path=db)

    assert second != first
    assert conversations.get_thread(second, db_path=db).status == "active"
    assert current(db) == second


# ---------- Settings ----------


def labels(blocks) -> list[str]:
    return [
        block.label
        for block in blocks.values()
        if isinstance(block, gr.components.Component) and block.label
    ]


def test_settings_show_only_what_something_reads(db, window):
    shown = labels(app.demo.blocks)
    for gone in ("Router model", "Reranker model", "Grounding prompt"):
        assert gone not in shown
    assert not {"s_router", "s_reranker", "s_ground"} & set(vars(app))
    assert app.s_escalate.label == "Paid model (/claude only)"
    assert app.s_escalate.value == claude.MODEL
    assert app.s_sys.label == "System prompt (/claude only)"
    assert app.s_sys.value == claude.SYSTEM_PROMPT
    assert [c[0] for c in app.s_effort.choices] == ["Off", "Low", "High"]
    assert app.s_effort.value == "Off"  # the default the window starts with
    for kept in (app.s_primary, app.s_embed, app.s_topk, app.s_rrfk, app.s_thr):
        assert kept.visible is not False
    assert wired(app.apply_btn, "click") == [app.apply_settings]


def test_apply_writes_each_setting_where_it_is_read(db, window, monkeypatch):
    for name in ("EMBED_MODEL", "TOP_K", "RRF_K", "RERANK_THRESHOLD"):
        monkeypatch.setattr(app.rag, name, getattr(app.rag, name))
    monkeypatch.setattr(claude, "MODEL", claude.MODEL)
    monkeypatch.setattr(claude, "SYSTEM_PROMPT", claude.SYSTEM_PROMPT)

    status = apply(
        escalate="  claude-other-1 ",
        sysp="Answer in one line.",
        embed=" another-embed ",
        top_k=7,
        rrf_k=30,
        thr=0.4,
        thinking="High",
    )

    assert "Applied" in status
    assert (claude.MODEL, claude.SYSTEM_PROMPT) == (
        "claude-other-1",
        "Answer in one line.",
    )
    assert (app.rag.EMBED_MODEL, app.rag.TOP_K, app.rag.RRF_K) == (
        "another-embed",
        7,
        30,
    )
    assert app.rag.RERANK_THRESHOLD == 0.4
    assert surface.thinking == "high"
    # the next /claude call uses them
    window.paid.script(Answer(["One line."]))
    send("/claude why are there tides?")
    [sent] = window.paid.calls
    assert (sent["model"], sent["system"]) == ("claude-other-1", "Answer in one line.")


# ---------- 13. no call to Gradio's servers ----------


@pytest.fixture
def gradio_calls(monkeypatch):
    """Every way Gradio reaches its own servers, recorded instead of sent."""
    from gradio import analytics

    calls = []
    for name in (
        "version_check",
        "initiated_analytics",
        "launched_analytics",
        "integration_analytics",
        "error_analytics",
        "_do_analytics_request",
    ):
        monkeypatch.setattr(
            analytics, name, lambda *a, _name=name, **k: calls.append(_name)
        )
    monkeypatch.delenv(
        "GRADIO_ANALYTICS_ENABLED", raising=False
    )  # Gradio's default: on
    return calls


def test_building_the_window_contacts_no_gradio_server(gradio_calls):
    built = importlib.reload(app)
    threading.Event().wait(0.1)  # Gradio starts its version check on a thread

    assert gradio_calls == []
    assert built.demo.analytics_enabled is False
    assert wired(built.msg, "submit") == [chat.chat_fn]


# ---------- U7. starting the app ----------


def test_main_starts_the_surface_after_the_model_load_and_before_the_jobs(
    db, monkeypatch
):
    order = []
    monkeypatch.setattr(app.conversations, "current_thread_id", lambda: "t-current")
    monkeypatch.setattr(app.gateway, "keep_loaded", lambda: order.append("keep_loaded"))
    monkeypatch.setattr(surface, "start", lambda thread_id: order.append(thread_id))
    monkeypatch.setattr(app, "schedule_job", lambda *a, **k: None)
    monkeypatch.setattr(app._scheduler, "add_job", lambda *a, **k: None)
    monkeypatch.setattr(app._scheduler, "start", lambda: order.append("scheduler"))
    monkeypatch.setattr(app, "start_worker", lambda: None)
    monkeypatch.setattr(app.atexit, "register", lambda fn: None)
    monkeypatch.setattr(app.demo, "launch", lambda **k: order.append("launch"))

    app.main()

    assert order == ["keep_loaded", "t-current", "scheduler", "launch"]
