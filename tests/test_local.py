"""How the built-in model is asked (`models/local.py`): its sampling, and a reply in a
fixed shape: the server lets the model write nothing else, and a malformed roll is
tried again. The model is a scripted server behind the gateway, so each test reads back
exactly what went on the wire.
"""

import logging
import threading

import pytest
from fake_model_server import Stalled, overflow, piece, reply
from pydantic import BaseModel

from assistant.models import gateway, local, server


class Demo(BaseModel):
    x: int


SCHEMA = Demo.model_json_schema()
MESSAGES = [{"role": "user", "content": "report x"}]


def test_the_models_sampling_is_what_a_caller_may_send():
    # The window and the conversation are the gateway's, never an option.
    assert local.sampling() == dict(server.SAMPLING)
    assert set(local.sampling()) <= gateway._CALLER_OPTIONS
    local.sampling()["temperature"] = 2  # a caller's own copy
    assert server.SAMPLING["temperature"] != 2


def test_a_fixed_shape_is_asked_greedy_and_without_thinking(model_server):
    model_server.script(reply('{"x": 7}'))
    out = local.structured_output(
        MESSAGES,
        SCHEMA,
        Demo.model_validate,
        purpose="memory_decision",
        lane="background",
        num_predict=128,
    )
    assert out.x == 7
    [sent] = model_server.chats
    assert sent.json["think"] is False and sent.json["format"] == SCHEMA
    assert "tools" not in sent.json
    assert sent.json["options"] == {**local.shaped(), "num_predict": 128}
    assert local.shaped()["temperature"] == 0
    # what keeps a reply from repeating a word would bend the shape's own words
    assert "presence_penalty" not in sent.json["options"]
    assert (sent.purpose, sent.lane) == ("memory_decision", "background")


def test_structured_output_retries_then_raises(model_server):
    model_server.script(*[reply("not valid json")] * 3)
    with pytest.raises(ValueError):
        local.structured_output(
            MESSAGES,
            SCHEMA,
            Demo.model_validate,
            purpose="eval",
            attempts=3,
        )
    assert len(model_server.chats) == 3  # all attempts spent before giving up


def test_a_retry_samples_since_a_greedy_roll_repeated_is_the_same_roll(model_server):
    model_server.script(reply(""), reply("not valid json"), reply('{"x": 1}'))

    got = local.structured_output(
        MESSAGES,
        SCHEMA,
        Demo.model_validate,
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
            MESSAGES,
            SCHEMA,
            Demo.model_validate,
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
                MESSAGES,
                SCHEMA,
                validate,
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
