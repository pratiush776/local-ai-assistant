"""C7: the agent path reports the same latency/cost shape the chat path does, so A/B/C
are equally observable (the rest of Gap 2).

Deterministic: a scripted model (carrying token usage like the real _chat attaches) and
a fake executor, so model_ms/tools_ms are real wall-clock (~0 here) but the token sums,
step count, per-tool ms, and the approval-pause timing are exact.
"""

from assistant import agent
from assistant.agent import tools

TIMING_KEYS = {"model_ms", "tools_ms", "input_tokens", "output_tokens", "steps"}


def _asst(content="", tool_calls=None, usage=None):
    m = {"role": "assistant", "content": content, "tool_calls": tool_calls}
    if usage:
        m["usage"] = usage
    return m


def _call(name, arguments):
    return _asst(tool_calls=[{"function": {"name": name, "arguments": arguments}}])


def _scripted(script):
    responses = list(script)

    def fake_chat(messages, schemas, think=False, **_):
        msg = responses.pop(0)
        yield from ()  # streaming _chat contract: a scripted reply streams no deltas
        return msg

    return fake_chat


def _schemas(*names):
    return [{"type": "function", "function": {"name": n}} for n in names]


def test_done_carries_the_full_timing_shape_with_summed_tokens(monkeypatch):
    script = [
        _call("search_knowledge", {"query": "x"})
        | {"usage": {"input_tokens": 100, "output_tokens": 10}},
        _asst("here is your answer", usage={"input_tokens": 120, "output_tokens": 20}),
    ]
    monkeypatch.setattr(agent.loop, "_chat", _scripted(script))
    monkeypatch.setattr(agent.loop, "_execute", lambda n, a: tools.ToolResult("ok"))

    events = list(agent.run_agent("q", [], _schemas("search_knowledge")))
    done = next(e for e in events if e.kind == "done")

    assert TIMING_KEYS <= set(done.data)
    assert done.data["steps"] == 2
    assert done.data["input_tokens"] == 220  # summed across both model calls
    assert done.data["output_tokens"] == 30
    assert isinstance(done.data["model_ms"], int) and done.data["model_ms"] >= 0
    assert isinstance(done.data["tools_ms"], int) and done.data["tools_ms"] >= 0


def test_each_tool_result_carries_its_own_duration(monkeypatch):
    monkeypatch.setattr(
        agent.loop,
        "_chat",
        _scripted([_call("search_knowledge", {"query": "x"}), _asst("done")]),
    )
    monkeypatch.setattr(agent.loop, "_execute", lambda n, a: tools.ToolResult("ok"))

    events = list(agent.run_agent("q", [], _schemas("search_knowledge")))
    tr = next(e for e in events if e.kind == "tool_result")
    assert "ms" in tr.data and isinstance(tr.data["ms"], int)


def test_usage_never_leaks_into_the_conversation(monkeypatch):
    # The msg appended to `messages` must not keep the private "usage" key (it would be
    # resent to Ollama). We prove it by having the model echo the prior assistant turn.
    seen_messages = {}

    def chat(messages, schemas, think=False, **_):
        seen_messages["last"] = list(messages)
        yield from ()  # scripted reply streams no deltas
        if len(messages) <= 2:  # system + user -> first assistant turn with a tool call
            return _call("search_knowledge", {"query": "x"}) | {
                "usage": {"input_tokens": 5, "output_tokens": 5}
            }
        return _asst("final")

    monkeypatch.setattr(agent.loop, "_chat", chat)
    monkeypatch.setattr(agent.loop, "_execute", lambda n, a: tools.ToolResult("ok"))
    list(agent.run_agent("q", [], _schemas("search_knowledge")))

    assistant_turns = [m for m in seen_messages["last"] if m.get("role") == "assistant"]
    assert assistant_turns and all("usage" not in m for m in assistant_turns)


def test_approval_pause_carries_cost_so_far(monkeypatch):
    # add_reminder needs approval; the loop pauses BEFORE executing, but the model call
    # that proposed it already cost tokens -> the pause must report them.
    monkeypatch.setattr(
        agent.loop,
        "_chat",
        _scripted(
            [
                _call("add_reminder", {"text": "x", "date": "2024-05-16"})
                | {"usage": {"input_tokens": 42, "output_tokens": 7}}
            ]
        ),
    )
    events = list(agent.run_agent("remind me", [], _schemas("add_reminder")))
    ap = events[-1]
    assert ap.kind == "approval_request"
    assert ap.data["timing"]["input_tokens"] == 42
    assert ap.data["timing"]["steps"] == 1


# ---- C10: a resumed run continues the SAME run's state across the approval pause ----


def test_resume_reports_cumulative_cost_and_honours_budget(monkeypatch):
    # One continuous script spans both phases (same patched _chat): the pre-pause call
    # that proposes the write, then the post-approval call that answers. The resumed run
    # must report the SUM of both — not reset its tally to the post-approval segment.
    script = [
        _call("add_reminder", {"text": "x", "date": "2024-05-16"})
        | {"usage": {"input_tokens": 42, "output_tokens": 7}},
        _asst("reminder set", usage={"input_tokens": 100, "output_tokens": 20}),
    ]
    monkeypatch.setattr(agent.loop, "_chat", _scripted(script))
    monkeypatch.setattr(agent.loop, "_execute", lambda n, a: tools.ToolResult("ok"))

    paused = list(agent.run_agent("remind me", [], _schemas("add_reminder")))
    ap = paused[-1]
    assert ap.kind == "approval_request"
    assert ap.data["resume"]["steps"] == 1  # one model call spent before the pause

    resumed = list(
        agent.resume_agent(
            ap.data["state"],
            ap.text,
            ap.data["args"],
            True,
            _schemas("add_reminder"),
            resume=ap.data["resume"],
        )
    )
    done = next(e for e in resumed if e.kind == "done")
    assert done.data["steps"] == 2  # cumulative across the pause, not reset to 1
    assert done.data["input_tokens"] == 142  # 42 pre + 100 post
    assert done.data["output_tokens"] == 27


def test_resume_carries_the_repeat_guard(monkeypatch):
    # The model re-proposes the EXACT write it already had approved. The carried repeat-
    # guard catches it -> the run STOPS rather than pausing for a duplicate approval
    # (which would risk a second, un-undoable write). Without the carry, `seen` would be
    # empty on resume and the duplicate would surface as a fresh approval_request.
    dup = _call("add_reminder", {"text": "x", "date": "2024-05-16"})
    monkeypatch.setattr(agent.loop, "_chat", _scripted([dict(dup), dict(dup)]))
    monkeypatch.setattr(agent.loop, "_execute", lambda n, a: tools.ToolResult("ok"))

    paused = list(agent.run_agent("remind me", [], _schemas("add_reminder")))
    ap = paused[-1]
    assert ap.kind == "approval_request"

    resumed = list(
        agent.resume_agent(
            ap.data["state"],
            ap.text,
            ap.data["args"],
            True,
            _schemas("add_reminder"),
            resume=ap.data["resume"],
        )
    )
    assert not any(e.kind == "approval_request" for e in resumed)  # no duplicate pause
    done = next(e for e in resumed if e.kind == "done")
    assert done.data.get("stopped") == "repeat"
