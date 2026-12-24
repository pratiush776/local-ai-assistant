"""Model calls seen from outside the turn loop: a background job's calls go on the
background lane, and both surfaces ignore the `model_call` event (it is kept for the
trace, never shown). The turn loop's own model calls are pinned in
tests/test_turn_engine.py and tests/test_turn_engine_safety.py.
"""

from assistant.events import Event
from assistant.jobs import Job, runner

# ---- lanes ----


def test_a_headless_job_runs_in_the_background_lane(model_server, monkeypatch):
    written = []
    monkeypatch.setattr(runner, "write_trace", written.append)

    runner.run_job(Job(id="j", title="J", prompt="say hi", tools=[]))

    assert [sent.lane for sent in model_server.replies] == ["background"]
    [record] = written
    assert record["model_calls"][0]["lane"] == "background"
    assert record["turn_id"] == model_server.replies[0].turn


# ---- both surfaces ignore the new event kind ----


def test_the_gui_ignores_a_model_call_event(monkeypatch):
    import copy

    from assistant.gui import chat

    traced = []
    monkeypatch.setattr(
        chat, "capture", lambda text, events, thread_id: traced.append(events)
    )
    monkeypatch.setattr(chat.surface, "finish_in_background", lambda *_: None)
    display = [
        {"role": "user", "content": "q"},
        {"role": "assistant", "content": "partial answer"},
    ]
    ctx = chat._context(
        display, {"ids": [], "texts": []}, "q", "t-model-call", answer="partial answer"
    )
    before = copy.deepcopy(ctx)

    chat._fold(Event("model_call", data={"id": "c1"}), ctx)
    assert ctx == before  # nothing rendered, nothing lost

    stream = iter(
        [
            Event("model_call", data={"id": "c1"}),
            Event("done", text="partial answer"),
        ]
    )
    frames = list(chat._drive(stream, ctx, {}))
    assert frames and frames[-1][1][-1]["content"].startswith("partial answer")
    assert "c1" not in frames[-1][3]  # not in the Flow tab either
    assert [[e.kind for e in events] for events in traced] == [
        ["model_call", "done"]
    ]  # kept for the trace


def test_the_cli_ignores_a_model_call_event(capsys):
    import assistant

    state, events = {"answer": "", "started": False}, []
    stream = iter(
        [
            Event("model_call", data={"id": "c1", "purpose": "agent_step"}),
            Event("delta", text="hi"),
            Event("model_call", data={"id": "c2", "purpose": "agent_step"}),
            Event("done", text="hi"),
        ]
    )

    assert assistant._consume(stream, events, state) is None
    printed = capsys.readouterr().out
    assert (
        state["answer"] == "hi" and "agent_step" not in printed and "c1" not in printed
    )
    assert len(events) == 4  # still collected, so the trace gets them
