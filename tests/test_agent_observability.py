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
    return lambda messages, schemas: responses.pop(0)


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

    def chat(messages, schemas):
        seen_messages["last"] = list(messages)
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
