"""The local-model handler: profile selection and structured_output dispatch.

Proves swapping qwen<->spark changes only the method the handler uses — a tool call with
thinking on for qwen, constrained JSON with thinking off for Spark — behind one call, and
that a malformed roll is retried.
"""

import pytest
from pydantic import BaseModel

from assistant.models import local


class Demo(BaseModel):
    x: int


SCHEMA = Demo.model_json_schema()


def test_profile_picks_method_and_sampling():
    assert local.profile_for("qwen3.5:9b").structured_via == "tool_call"
    assert local.profile_for("maternion/spark-x2.6:4b").structured_via == "json"
    # an unknown model falls back to the qwen-shaped default
    assert local.profile_for("mystery:7b").structured_via == "tool_call"
    # qwen uses the server default (empty); Spark carries its card-recommended sampling
    assert local.sampling_for("qwen3.5:9b") == {}
    assert local.sampling_for("spark-x2.6:4b")["temperature"] == 1.0


def test_think_for_deliberates_on_reason_only():
    # The thinking knob: a multi-step reason turn deliberates; every other free-gen task
    # (chat, fact, the agent loop, clarify) stays fast. One policy, model-agnostic for now.
    assert local.think_for("maternion/spark-x2.6:4b", task="reason") is True
    for task in ("chat", "fact", "agent", "clarify"):
        assert local.think_for("maternion/spark-x2.6:4b", task=task) is False
    assert local.think_for("maternion/spark-x2.6:4b") is False  # default task = chat


def test_gen_options_assembles_window_and_sampling():
    # One place assembles a free-gen call's options: the context window + the model's
    # recommended sampling. Spark carries its card values; qwen uses the server default.
    spark = local.gen_options("maternion/spark-x2.6:4b")
    assert spark["num_ctx"] == local.LOCAL_CONTEXT_WINDOW
    assert spark["temperature"] == 1.0 and spark["top_p"] == 0.95
    qwen = local.gen_options("qwen3.5:9b")
    assert qwen == {"num_ctx": local.LOCAL_CONTEXT_WINDOW}  # no extra sampling


def test_structured_output_tool_call_for_qwen(monkeypatch):
    seen = {}

    def fake(messages, model, **kw):
        seen.update(kw)
        return {"tool_calls": [{"function": {"name": "report", "arguments": {"x": 5}}}]}

    monkeypatch.setattr(local, "chat_message", fake)
    out = local.structured_output(
        "qwen3.5:9b",
        [],
        SCHEMA,
        Demo.model_validate,
        tool_name="report",
        description="d",
    )
    assert out.x == 5
    assert seen["think"] is True and "tools" in seen  # tool-call path, thinking on
    assert "format_schema" not in seen


def test_structured_output_constrained_json_for_spark(monkeypatch):
    seen = {}

    def fake(messages, model, **kw):
        seen.update(kw)
        return {"content": '{"x": 7}'}

    monkeypatch.setattr(local, "chat_message", fake)
    out = local.structured_output(
        "spark-x2.6:4b",
        [],
        SCHEMA,
        Demo.model_validate,
        tool_name="report",
        description="d",
    )
    assert out.x == 7
    assert (
        seen["think"] is False and seen["format_schema"] == SCHEMA
    )  # JSON, no thinking
    assert "tools" not in seen


def test_structured_output_retries_then_raises(monkeypatch):
    calls = {"n": 0}

    def fake(messages, model, **kw):
        calls["n"] += 1
        return {"content": "not valid json"}

    monkeypatch.setattr(local, "chat_message", fake)
    with pytest.raises(ValueError):
        local.structured_output(
            "spark-x2.6:4b",
            [],
            SCHEMA,
            Demo.model_validate,
            tool_name="report",
            description="d",
            attempts=3,
        )
    assert calls["n"] == 3  # all attempts spent before giving up
