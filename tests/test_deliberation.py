"""The deliberation layer (Phase B): effort precedence (explicit cue > human toggle >
auto classifier), the classifier's confidence floor, how the handler maps an effort to
each model's think value, and that the agent loop carries the level it is handed.

This module tests the real classifier, so it opts out of the conftest offline-stub and
controls _difficulty / the scripted model server per test.
"""

import httpx
import pytest
from fake_model_server import final, label_logprobs, overflow

from assistant import deliberation
from assistant.agent import loop
from assistant.models import gateway, local


@pytest.fixture(autouse=True)
def _offline_difficulty():
    """Override the conftest autouse stub: these tests drive the classifier directly."""
    deliberation.FORCED = None
    yield
    deliberation.FORCED = None


# --- precedence --------------------------------------------------------------


def test_chat_cue_wins_over_toggle_and_classifier(monkeypatch):
    # An explicit cue in the user's message is the most specific intent, so it wins even
    # against a standing toggle (and never reaches the classifier).
    monkeypatch.setattr(deliberation, "_difficulty", lambda r, **_: "high")
    monkeypatch.setattr(deliberation, "FORCED", "off")
    assert deliberation.effort_for("chat", "think carefully about this") == "high"
    assert deliberation.effort_for("agent", "just a quick answer please") == "off"


def test_toggle_wins_over_classifier(monkeypatch):
    monkeypatch.setattr(deliberation, "_difficulty", lambda r, **_: "low")
    monkeypatch.setattr(deliberation, "FORCED", "high")
    assert deliberation.effort_for("chat", "hello") == "high"  # even a chat turn
    assert deliberation.effort_for("agent", "how many events today") == "high"


def test_classifier_runs_only_for_thinkable_tasks_with_a_request(monkeypatch):
    monkeypatch.setattr(deliberation, "_difficulty", lambda r, **_: "high")
    assert deliberation.effort_for("agent", "a task") == "high"
    assert deliberation.effort_for("reason", "a puzzle") == "high"
    assert deliberation.effort_for("chat", "hi") == "off"  # not thinkable
    assert deliberation.effort_for("clarify", "which one") == "off"
    assert (
        deliberation.effort_for("agent", "") == "off"
    )  # no request -> nothing to judge


# --- the classifier + its confidence floor -----------------------------------


def _difficulty_with(probs, model_server):
    """Run the real classifier against a model that answers with these first-token
    probabilities."""
    model_server.script(label_logprobs(probs))
    return deliberation._difficulty("some request")


def test_difficulty_maps_tokens_and_floors_an_unsure_off(model_server):
    assert (
        _difficulty_with({"none": 0.95, "some": 0.03, "lots": 0.02}, model_server)
        == "off"
    )
    assert (
        _difficulty_with({"some": 0.80, "none": 0.15, "lots": 0.05}, model_server)
        == "low"
    )
    assert (
        _difficulty_with({"lots": 0.85, "some": 0.10, "none": 0.05}, model_server)
        == "high"
    )
    # an UNSURE "none" (below the 0.70 floor) is bumped to low — wrong costs more than slow
    assert (
        _difficulty_with({"none": 0.55, "some": 0.40, "lots": 0.05}, model_server)
        == "low"
    )


def test_the_classifier_call_as_it_goes_on_the_wire(model_server):
    # One token, greedy, with the alternatives — through the gateway like every other
    # call: the shared window, labelled, on the default model.
    model_server.script(label_logprobs({"some": 0.9, "none": 0.1}))
    assert deliberation._difficulty("how long until lunch?", turn_id="turn-5") == "low"

    sent = model_server.chats[-1]
    assert (sent.purpose, sent.lane, sent.turn) == (
        "think_level",
        "foreground",
        "turn-5",
    )
    assert sent.json["model"] == gateway.DEFAULT_MODEL
    assert sent.json["logprobs"] is True and sent.json["top_logprobs"] == 8
    assert sent.json["think"] is False
    assert sent.json["options"] == {
        "temperature": 0,
        "num_predict": 1,
        "num_ctx": gateway.DEFAULT_WINDOW,
    }
    assert "how long until lunch?" in sent.json["messages"][0]["content"]


def test_difficulty_falls_back_to_low_on_failure(model_server):
    # Any hiccup -> a bit of thinking, never a broken turn.
    hiccups = [
        httpx.ConnectError("no server"),  # the model server is not answering
        httpx.ReadTimeout("busy"),
        httpx.Response(500, json={"error": "boom"}),
        final(done_reason="length"),  # no token came back at all
        overflow(20000, 16384),  # the request does not fit the window
        label_logprobs({"maybe": 0.9, "perhaps": 0.1}),  # no known word among them
    ]
    model_server.script(*hiccups)
    for _ in hiccups:
        assert deliberation._difficulty("anything") == "low"
    assert len(model_server.chats) == len(hiccups)


def test_difficulty_with_no_model_server_at_all():
    # The conftest transport refuses every connection, like a stopped model server.
    assert deliberation._difficulty("anything") == "low"


# --- handler mapping + loop propagation --------------------------------------


def test_think_for_maps_effort_to_each_models_think_value(monkeypatch):
    monkeypatch.setattr(deliberation, "_difficulty", lambda r, **_: "high")
    assert (
        local.think_for("maternion/spark-x2.6:4b", task="agent", request="x") == "high"
    )
    assert (
        local.think_for("qwen3.5:9b", task="agent", request="x") is True
    )  # boolean-only
    assert local.think_for("maternion/spark-x2.6:4b", task="chat", request="x") is False


def test_agent_loop_carries_the_effort_it_is_handed(monkeypatch):
    # run_agent is given the effort (the orchestrator decides it once); every step's model
    # call must carry it — the classifier never runs inside the loop.
    captured = {}

    def fake_chat(messages, tool_schemas, think=False, **_):
        yield from ()  # scripted reply streams no deltas
        captured["think"] = think
        return {"role": "assistant", "content": "done", "tool_calls": None}

    monkeypatch.setattr(loop, "_chat", fake_chat)
    list(loop.run_agent("task", [], [], think="low"))
    assert captured["think"] == "low"
