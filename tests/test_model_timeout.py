"""Task A: a model call that times out or drops the network ends the turn gracefully
instead of propagating an uncaught exception and crashing it.

Three model-call sites can fail this way — the router's classify call, the agent loop's
generate call, and the escalate-to-Claude stream. Each is driven here with a stubbed call
that raises, and asserted to end in a clean 'try again' turn (a `done` event, no raise).
A fourth test covers the GUI's last-resort backstop for a genuinely unexpected error.
"""

import importlib

import httpx
import pytest

from assistant import agent
from assistant.agent import loop as agent_loop
from assistant.events import MODEL_BUSY_MESSAGE, Event


def _schemas(*names):
    return [{"type": "function", "function": {"name": n}} for n in names]


# ---- the agent loop (the site that crashed live) ----
def test_agent_loop_model_timeout_ends_gracefully(monkeypatch):
    def timeout_chat(messages, schemas, think=False, **_):
        yield from ()  # the common case: no token arrives before the read times out
        raise httpx.ReadTimeout("timed out")

    monkeypatch.setattr(agent_loop, "_chat", timeout_chat)

    events = list(agent.run_agent("what's the weather?", [], _schemas("web_search")))

    done = next(e for e in events if e.kind == "done")
    assert done.data.get("stopped") == "model_error"
    assert done.data.get("error") == "ReadTimeout"
    assert done.text == MODEL_BUSY_MESSAGE
    # the timing shape is still reported (the turn ends cleanly, not mid-exception)
    assert "model_ms" in done.data and "steps" in done.data
    # the apology also rides out as a delta so every surface shows it live
    assert any(e.kind == "delta" and MODEL_BUSY_MESSAGE in e.text for e in events)


def test_agent_loop_marks_a_partial_answer_cut_off(monkeypatch):
    # The model streamed some tokens, then stalled until the read timed out. The partial
    # text stays, and the apology is appended as a delta so it's visibly cut off — not
    # silently truncated.
    def partial_then_timeout(messages, schemas, think=False, **_):
        yield Event("delta", text="The answer is ")
        raise httpx.ReadTimeout("stalled mid-stream")

    monkeypatch.setattr(agent_loop, "_chat", partial_then_timeout)

    events = list(agent.run_agent("q", [], _schemas("web_search")))
    deltas = [e.text for e in events if e.kind == "delta"]

    assert "The answer is " in deltas  # the partial survives
    assert any(MODEL_BUSY_MESSAGE in d for d in deltas)  # and is marked cut off
    done = next(e for e in events if e.kind == "done")
    assert done.data.get("stopped") == "model_error"


def test_agent_loop_does_not_swallow_a_logic_bug(monkeypatch):
    # Only network/timeout errors become a graceful turn; a real bug must still surface
    # loudly rather than hide behind a soothing "try again".
    def buggy_chat(messages, schemas, think=False, **_):
        yield from ()
        raise KeyError("a bug, not a timeout")

    monkeypatch.setattr(agent_loop, "_chat", buggy_chat)
    with pytest.raises(KeyError):
        list(agent.run_agent("q", [], _schemas("web_search")))


# ---- the router (the single-token classify call) ----
def test_router_timeout_ends_gracefully(monkeypatch):
    respond = importlib.import_module("assistant.respond")

    def boom(*_a, **_k):
        raise httpx.ConnectTimeout("router call timed out")

    monkeypatch.setattr(respond, "decide", boom)

    events = list(respond.respond("hello there", []))
    done = next(e for e in events if e.kind == "done")
    assert done.data["label"] == "error"
    assert done.text == MODEL_BUSY_MESSAGE


# ---- the escalate stream (Claude) ----
def test_escalate_timeout_ends_gracefully(monkeypatch):
    respond = importlib.import_module("assistant.respond")

    def boom(messages, system, model):
        raise httpx.ReadTimeout("claude slow")
        yield  # pragma: no cover — makes boom a generator

    monkeypatch.setattr(respond, "_stream_claude", boom)

    events = list(respond.respond("explain quantum tunneling", [], force_escalate=True))
    done = next(e for e in events if e.kind == "done")
    assert MODEL_BUSY_MESSAGE in done.text
    assert done.data["label"] == "escalate"


def test_escalate_marks_a_partial_answer_cut_off(monkeypatch):
    respond = importlib.import_module("assistant.respond")

    def partial(messages, system, model):
        yield "delta", "Quantum tunneling is "
        raise httpx.ReadTimeout("dropped mid-answer")

    monkeypatch.setattr(respond, "_stream_claude", partial)

    events = list(respond.respond("explain quantum tunneling", [], force_escalate=True))
    deltas = [e.text for e in events if e.kind == "delta"]
    assert "Quantum tunneling is " in deltas  # the partial survives
    assert any(MODEL_BUSY_MESSAGE in d for d in deltas)  # and is marked cut off
    done = next(e for e in events if e.kind == "done")
    assert "Quantum tunneling is " in done.text  # partial kept in the final answer


# ---- the GUI backstop (defense in depth for the truly unexpected) ----
def test_gui_backstop_turns_an_unexpected_error_into_a_clean_frame():
    from assistant.gui import legacy_chat as gui

    def boom_stream():
        raise ValueError("something we never anticipated")
        yield  # pragma: no cover — makes boom_stream a generator

    ctx = {
        "display": [{"role": "assistant", "content": "…thinking"}],
        "answer": "",
        "final": "",
        "flow": ["**Flow**"],
        "timings": {},
        "events": [],
        "last_cite": {"ids": [], "texts": []},
    }

    frames = list(gui._stream_frames(boom_stream(), ctx, [], {}))

    assert frames  # it yielded a frame instead of letting the error reach Gradio
    assert "went wrong" in ctx["final"].lower()
    assert "went wrong" in ctx["display"][-1]["content"].lower()
