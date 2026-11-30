"""C1 rails: the agent path emits the same structured citations the chat path does,
and a per-run allowlist is enforced at execution (not just by hiding the menu).

Deterministic: a scripted model and a fake executor, so nothing touches Ollama or a
retrieval backend.
"""

from assistant import agent
from assistant.agent import tools
from assistant.knowledge.evidence import Evidence

FINAL = {"role": "assistant", "content": "done.", "tool_calls": None}


def _call(name: str, arguments: dict) -> dict:
    return {
        "role": "assistant",
        "content": "",
        "tool_calls": [{"function": {"name": name, "arguments": arguments}}],
    }


def _scripted_chat(script):
    responses = list(script)

    def fake_chat(messages, tool_schemas, think=False, **_):
        msg = responses.pop(0)
        yield from ()  # streaming _chat contract: a scripted reply streams no deltas
        return msg

    return fake_chat


def _schemas(*names: str) -> list[dict]:
    return [{"type": "function", "function": {"name": n}} for n in names]


def test_agent_path_emits_unified_citations(monkeypatch):
    # search_knowledge returns dual-channel: text for the model + Evidence on `.data`.
    ev = [
        Evidence(id="c1", text="$10 copay per prescription", score=0.8),
        Evidence(id="c2", text="$10 copay per test", score=0.6),
    ]

    def fake_execute(name, args):
        if name == "search_knowledge":
            return tools.ToolResult("[c1] …\n\n[c2] …", data={"evidence": ev})
        return tools.ToolResult(f"ran {name}")

    monkeypatch.setattr(
        agent.loop,
        "_chat",
        _scripted_chat([_call("search_knowledge", {"query": "copay"}), FINAL]),
    )
    monkeypatch.setattr(agent.loop, "_execute", fake_execute)

    events = list(agent.run_agent("what's my copay?", [], _schemas("search_knowledge")))
    kinds = [e.kind for e in events]

    cite = next(e for e in events if e.kind == "citations")
    assert cite.data["ids"] == ["c1", "c2"]  # the retrieved passage ids, in order
    assert cite.data["texts"] == [e.text for e in ev]  # with their exact text
    # Emitted BEFORE done so the chat wrapper (which stops forwarding at done) passes it.
    assert kinds.index("citations") < kinds.index("done")


def test_citations_dedupe_across_two_searches(monkeypatch):
    ev1 = [Evidence(id="c1", text="first", score=0.8)]
    ev2 = [
        Evidence(id="c1", text="first-again", score=0.7),
        Evidence(id="c3", text="third", score=0.6),
    ]
    batches = iter([ev1, ev2])

    def fake_execute(name, args):
        if name == "search_knowledge":
            return tools.ToolResult("…", data={"evidence": next(batches)})
        return tools.ToolResult("x")

    monkeypatch.setattr(
        agent.loop,
        "_chat",
        _scripted_chat(
            [
                _call("search_knowledge", {"query": "a"}),
                _call("search_knowledge", {"query": "b"}),
                FINAL,
            ]
        ),
    )
    monkeypatch.setattr(agent.loop, "_execute", fake_execute)

    events = list(agent.run_agent("q", [], _schemas("search_knowledge")))
    cite = next(e for e in events if e.kind == "citations")
    assert cite.data["ids"] == ["c1", "c3"]  # c1 deduped, first text wins
    assert cite.data["texts"] == ["first", "third"]


def test_tool_outside_allowlist_is_blocked_at_execution(monkeypatch):
    ran = []

    def fake_execute(name, args):
        ran.append((name, args))
        return tools.ToolResult("ran")

    monkeypatch.setattr(
        agent.loop,
        "_chat",
        _scripted_chat(
            [_call("add_reminder", {"text": "x", "date": "2024-05-16"}), FINAL]
        ),
    )
    monkeypatch.setattr(agent.loop, "_execute", fake_execute)

    # This run was granted only search_knowledge; the model naming add_reminder must not run it.
    events = list(agent.run_agent("remind me", [], _schemas("search_knowledge")))

    assert "approval_request" not in [
        e.kind for e in events
    ]  # never even reached approval
    tr = next(e for e in events if e.kind == "tool_result")
    assert "not available" in tr.data["result"]
    assert ran == []  # the body never executed
    assert events[-1].kind == "done"
