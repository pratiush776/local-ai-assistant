"""The router's model call, and a whole turn's calls, as they go on the wire.

`test_choose_label.py` covers the pure pick. This file runs the real one-token
classifier call against a scripted model server (through the gateway), and then a whole
turn — route, then answer — to check the two calls are labelled as one turn.
"""

import importlib

import httpx
import pytest
from fake_model_server import label_logprobs, overflow, reply

from assistant.models import gateway
from assistant.router import decide as decide_fn
from assistant.trace import recorder

decide = importlib.import_module("assistant.router.decide")
deliberation = importlib.import_module("assistant.deliberation")
respond = importlib.import_module("assistant.respond")

# Taken at import, before conftest's autouse fixture swaps the classifier for a stub.
REAL_DIFFICULTY = deliberation._difficulty


def test_label_scores_reads_the_first_token_distribution(model_server):
    model_server.script(
        label_logprobs({"fact": 0.6, " Fact": 0.1, "chat": 0.2, "banana": 0.1})
    )
    scores = decide.label_scores("Who won the 2019 physics Nobel?", "user: hi")

    # case and spacing variants of a label pool together; unknown words are dropped
    assert scores == pytest.approx({"fact": 0.7, "chat": 0.2})

    sent = model_server.chats[-1]
    assert (sent.purpose, sent.lane) == ("route", "foreground")
    assert sent.json["model"] == decide.MODEL
    assert sent.json["logprobs"] is True and sent.json["top_logprobs"] == 8
    assert sent.json["think"] is False
    # one greedy token — and the same window as every other caller, so the router no
    # longer forces a different allocation on the model than the call that follows it
    assert sent.json["options"] == {
        "temperature": 0,
        "num_predict": 1,
        "num_ctx": gateway.DEFAULT_WINDOW,
    }
    prompt = sent.json["messages"][0]["content"]
    assert "Who won the 2019 physics Nobel?" in prompt and "user: hi" in prompt


def test_decide_picks_the_top_label_and_follows_the_router_model_setting(
    model_server, monkeypatch
):
    monkeypatch.setattr(decide, "MODEL", "router-model:1b")  # the Settings selector
    model_server.script(label_logprobs({"action": 0.9, "chat": 0.1}))

    decision = decide_fn("Send Sam a note about Friday.", turn_id="turn-3")

    assert (decision.route, decision.label) == ("local", "action")
    assert decision.confidence == pytest.approx(0.9)
    sent = model_server.chats[-1]
    assert sent.json["model"] == "router-model:1b" and sent.turn == "turn-3"


def test_a_router_timeout_is_still_an_httpx_error(model_server):
    model_server.script(httpx.ReadTimeout("no token in 30 s"))
    with pytest.raises(httpx.HTTPError):
        decide_fn("hello")


def test_one_turn_is_one_turn_id_on_every_model_call(model_server):
    # route (the classifier) -> answer (the agent loop): both calls carry the same turn
    # header, and the trace record takes the same id.
    model_server.script(label_logprobs({"chat": 0.9, "fact": 0.1}), reply("Hello!"))

    events = list(respond.respond("hello there", []))

    route, answer = model_server.chats
    assert (route.purpose, answer.purpose) == ("route", "agent_step")
    assert route.turn and route.turn == answer.turn
    record = recorder.record_turn("hello there", events)
    assert record["turn_id"] == route.turn
    assert record["label"] == "chat" and record["answer"] == "Hello!"
    assert [call["purpose"] for call in record["model_calls"]] == ["agent_step"]


def test_the_effort_classifier_call_belongs_to_the_turn_too(model_server, monkeypatch):
    monkeypatch.setattr(deliberation, "_difficulty", REAL_DIFFICULTY)  # the real one
    model_server.script(
        label_logprobs({"reason": 0.9, "chat": 0.1}),  # route
        label_logprobs({"some": 0.9, "none": 0.1}),  # think level
        reply("Forty-three."),
    )

    list(respond.respond("what is 17 + 26?", []))

    purposes = [sent.purpose for sent in model_server.chats]
    assert purposes == ["route", "think_level", "agent_step"]
    assert len({sent.turn for sent in model_server.chats}) == 1
    assert model_server.chats[-1].json["think"] == "low"  # the classifier's verdict


def test_a_conversation_too_long_even_to_route_ends_with_the_overflow_message(
    model_server,
):
    model_server.script(overflow(18000, 16384))

    events = list(respond.respond("and another thing", []))

    assert events[-1].kind == "done"
    assert events[-1].text == respond.CONTEXT_OVERFLOW_MESSAGE
    assert events[-1].data == {"label": "error", "model": None}
    assert any(
        e.kind == "delta" and respond.CONTEXT_OVERFLOW_MESSAGE in e.text for e in events
    )
    timing = next(e for e in events if e.kind == "timing")
    assert timing.data["stopped"] == "context_overflow" and "route_ms" in timing.data
    assert len(model_server.chats) == 1  # the agent loop was never started
