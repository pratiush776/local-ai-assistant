"""The local-model handler: profile selection and structured_output dispatch.

Proves swapping qwen<->spark changes only the method the handler uses — a tool call with
thinking on for qwen, constrained JSON with thinking off for Spark — behind one call, and
that a malformed roll is retried. The model is a scripted server behind the gateway, so
each test reads back exactly what went on the wire.
"""

import pytest
from fake_model_server import final, overflow, reply, tool_call
from pydantic import BaseModel

from assistant.models import gateway, local


class Demo(BaseModel):
    x: int


SCHEMA = Demo.model_json_schema()
MESSAGES = [{"role": "user", "content": "report x"}]


def test_profile_picks_method_and_sampling():
    assert local.profile_for("qwen3.5:9b").structured_via == "tool_call"
    assert local.profile_for("maternion/spark-x2.6:4b").structured_via == "json"
    # an unknown model falls back to the qwen-shaped default
    assert local.profile_for("mystery:7b").structured_via == "tool_call"
    # qwen uses the server default (empty); Spark carries its card-recommended sampling
    assert local.sampling_for("qwen3.5:9b") == {}
    assert local.sampling_for("spark-x2.6:4b")["temperature"] == 1.0


def test_a_profile_carries_sampling_and_never_a_window():
    # A free-generation call's options are the model's recommended sampling and nothing
    # else: Spark carries its card values, qwen uses the server default. The window is not
    # a profile's (or any caller's) to choose — the gateway adds the one window.
    spark = local.sampling_for("maternion/spark-x2.6:4b")
    assert spark == {"temperature": 1.0, "top_p": 0.95, "top_k": 0}
    assert local.sampling_for("qwen3.5:9b") == {}
    assert not hasattr(local, "gen_options")
    for profile in local.PROFILES:
        assert "num_ctx" not in profile.sampling


def test_structured_output_tool_call_for_qwen(model_server):
    model_server.script(final(tool_calls=[tool_call("report", {"x": 5})]))
    out = local.structured_output(
        "qwen3.5:9b",
        MESSAGES,
        SCHEMA,
        Demo.model_validate,
        tool_name="report",
        description="d",
        purpose="eval",
    )
    assert out.x == 5
    sent = model_server.chats[-1]
    assert sent.json["think"] is True  # tool-call path, thinking on
    assert sent.json["tools"][0]["function"] == {
        "name": "report",
        "description": "d",
        "parameters": SCHEMA,
    }
    assert "format" not in sent.json
    assert (sent.purpose, sent.lane) == ("eval", "foreground")


def test_structured_output_constrained_json_for_spark(model_server):
    model_server.script(reply('{"x": 7}'))
    out = local.structured_output(
        "spark-x2.6:4b",
        MESSAGES,
        SCHEMA,
        Demo.model_validate,
        tool_name="report",
        description="d",
        purpose="memory_decision",
        lane="background",
        num_predict=128,
    )
    assert out.x == 7
    sent = model_server.chats[-1]
    assert (
        sent.json["think"] is False and sent.json["format"] == SCHEMA
    )  # JSON, no thinking
    assert "tools" not in sent.json
    # greedy for fidelity, the profile's top_p/top_k, the caller's cap — and the window
    # is the gateway's, never the caller's
    assert sent.json["options"] == {
        "temperature": 0,
        "top_p": 0.95,
        "top_k": 0,
        "num_predict": 128,
        "num_ctx": gateway.DEFAULT_WINDOW,
    }
    assert (sent.purpose, sent.lane) == ("memory_decision", "background")


def test_structured_output_retries_then_raises(model_server):
    model_server.script(*[reply("not valid json")] * 3)
    with pytest.raises(ValueError):
        local.structured_output(
            "spark-x2.6:4b",
            MESSAGES,
            SCHEMA,
            Demo.model_validate,
            tool_name="report",
            description="d",
            purpose="eval",
            attempts=3,
        )
    assert len(model_server.chats) == 3  # all attempts spent before giving up


def test_structured_output_does_not_retry_a_prompt_that_cannot_fit(model_server):
    # Overflow is not a malformed roll: asking again with the same prompt cannot help.
    model_server.script(overflow(20000, 16384))
    with pytest.raises(gateway.ContextOverflow):
        local.structured_output(
            "spark-x2.6:4b",
            MESSAGES,
            SCHEMA,
            Demo.model_validate,
            tool_name="report",
            description="d",
            purpose="distill",
            attempts=3,
        )
    assert len(model_server.chats) == 1


def test_structured_output_has_no_window_of_its_own():
    with pytest.raises(TypeError):
        local.structured_output(
            "spark-x2.6:4b",
            MESSAGES,
            SCHEMA,
            Demo.model_validate,
            tool_name="report",
            description="d",
            purpose="distill",
            num_ctx=16384,
        )
