"""The local-model handler: a model's facts, looked up by its exact name, and
structured_output's dispatch.

Proves a model's facts change only the method the handler uses — a tool call with
thinking on for qwen3.5:9b, constrained JSON with thinking off for Spark — behind one
call, that a model in no table gets the values every model shares and never another
model's, and that a malformed roll is retried. The model is a scripted server behind the
gateway, so each test reads back exactly what went on the wire.
"""

import logging
import threading

import pytest
from fake_model_server import Stalled, final, overflow, piece, reply, tool_call
from pydantic import BaseModel

from assistant import machine
from assistant.models import gateway, local

SPARK = "maternion/spark-x2.6:4b"


class Demo(BaseModel):
    x: int


SCHEMA = Demo.model_json_schema()
MESSAGES = [{"role": "user", "content": "report x"}]


def test_a_models_facts_are_looked_up_by_its_exact_name():
    assert gateway.model_facts(SPARK).structured == "json"
    assert gateway.model_facts(SPARK).structured_think is False
    # Spark carries its card-recommended values; Gemma, a label only, the server's own
    assert local.sampling_for(SPARK) == {"temperature": 1.0, "top_p": 0.95, "top_k": 0}
    assert local.sampling_for("gemma4-e4b-hauhau:q4_k_m") == {}


@pytest.mark.parametrize(
    "name",
    [
        "qwen3.5:9b",  # removed from this Mac on 7 December: in no table now
        "spark-x2.6:4b",  # Spark's name without its namespace
        "gemma4-e4b-hauhau:q4_k_m",  # in the table, with no sampling or shape of its own
        "gemma4:e4b",
        "mystery:7b",
    ],
)
def test_a_model_no_table_drives_gets_the_shared_values_never_another_models(name):
    facts = gateway.model_facts(name)
    assert (facts.structured, facts.structured_think) == ("json", False)
    assert local.sampling_for(name) == {}


def test_a_model_in_no_table_returns_a_shape_as_json_without_thinking(model_server):
    model_server.script(reply('{"x": 3}'))
    out = local.structured_output(
        "qwen3.5:9b-q4_K_M",
        MESSAGES,
        SCHEMA,
        Demo.model_validate,
        tool_name="report",
        description="d",
        purpose="eval",
    )
    assert out.x == 3
    sent = model_server.chats[-1]
    assert sent.json["think"] is False and sent.json["format"] == SCHEMA
    assert "tools" not in sent.json
    assert sent.json["options"] == {"temperature": 0, "num_ctx": gateway.DEFAULT_WINDOW}


def test_a_models_sampling_is_options_a_caller_may_send_and_never_a_window():
    # A free-generation call's options are the model's sampling and nothing else. The
    # window is not a model fact's (or any caller's) to choose — the gateway adds the one
    # window.
    assert set(machine.SAMPLING) <= gateway._CALLER_OPTIONS
    assert "num_ctx" not in machine.SAMPLING
    assert not hasattr(local, "gen_options")
    for name in machine.Chat().models:
        assert set(local.sampling_for(name)) <= set(machine.SAMPLING)


def test_structured_output_tool_call_when_the_models_facts_say_so(
    model_server, monkeypatch
):
    tools = machine.Model(structured="tool_call", structured_think=True)
    monkeypatch.setattr(gateway, "_chat", machine.Chat(models={"tools:1b": tools}))
    model_server.script(final(tool_calls=[tool_call("report", {"x": 5})]))
    out = local.structured_output(
        "tools:1b",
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
        SPARK,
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
    # greedy for fidelity, Spark's top_p/top_k, the caller's cap — and the window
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
            SPARK,
            MESSAGES,
            SCHEMA,
            Demo.model_validate,
            tool_name="report",
            description="d",
            purpose="eval",
            attempts=3,
        )
    assert len(model_server.chats) == 3  # all attempts spent before giving up


def test_a_retry_samples_since_a_greedy_roll_repeated_is_the_same_roll(model_server):
    model_server.script(reply(""), reply("not valid json"), reply('{"x": 1}'))

    got = local.structured_output(
        SPARK,
        MESSAGES,
        SCHEMA,
        Demo.model_validate,
        tool_name="report",
        description="d",
        purpose="eval",
        attempts=3,
    )

    assert got == Demo(x=1)
    asked = [chat.json["options"]["temperature"] for chat in model_server.chats]
    assert asked == [0, local.RETRY_TEMPERATURE, local.RETRY_TEMPERATURE]
    assert local.RETRY_TEMPERATURE > 0


def test_structured_output_does_not_retry_a_prompt_that_cannot_fit(model_server):
    # Overflow is not a malformed roll: asking again with the same prompt cannot help.
    model_server.script(overflow(20000, 16384))
    with pytest.raises(gateway.ContextOverflow):
        local.structured_output(
            SPARK,
            MESSAGES,
            SCHEMA,
            Demo.model_validate,
            tool_name="report",
            description="d",
            purpose="distill",
            attempts=3,
        )
    assert len(model_server.chats) == 1


def test_a_preempted_structured_call_hands_nothing_on_and_spends_no_attempt(
    model_server, caplog
):
    # What the model wrote before it was stopped would even pass as an answer here:
    # it must reach neither the validator nor the caller.
    body = Stalled(piece('{"x": 4}'))
    model_server.script(body)
    validated: list[dict] = []
    box: dict = {}

    def validate(raw):
        validated.append(raw)
        return Demo.model_validate(raw)

    def distil():
        try:
            box["value"] = local.structured_output(
                SPARK,
                MESSAGES,
                SCHEMA,
                validate,
                tool_name="report",
                description="d",
                purpose="distill",
                lane="background",
                attempts=3,
            )
        except BaseException as exc:  # noqa: BLE001 — handed to the asserting thread
            box["error"] = exc

    worker = threading.Thread(target=distil, daemon=True)
    with caplog.at_level(logging.WARNING):
        worker.start()
        assert body.stalled.wait(5)
        assert gateway.chat(MESSAGES, purpose="agent_step", timeout=2).content == "ok"
        worker.join(5)

    assert isinstance(box["error"], gateway.Preempted) and "value" not in box
    assert validated == []
    assert [seen.purpose for seen in model_server.chats] == ["distill", "agent_step"]
    assert "structured_output attempt" not in caplog.text


def test_structured_output_has_no_window_of_its_own():
    with pytest.raises(TypeError):
        local.structured_output(
            SPARK,
            MESSAGES,
            SCHEMA,
            Demo.model_validate,
            tool_name="report",
            description="d",
            purpose="distill",
            num_ctx=16384,
        )
