"""The deliberation layer (Phase B): effort precedence (explicit cue > human toggle >
auto classifier), the classifier's confidence floor, how the handler maps an effort to
each model's think value, and that the agent loop carries the level it is handed.

This module tests the real classifier, so it opts out of the conftest offline-stub and
controls _difficulty / httpx per test.
"""

import math

import pytest

from assistant import deliberation
from assistant.agent import loop
from assistant.models import local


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
    monkeypatch.setattr(deliberation, "_difficulty", lambda r: "high")
    monkeypatch.setattr(deliberation, "FORCED", "off")
    assert deliberation.effort_for("chat", "think carefully about this") == "high"
    assert deliberation.effort_for("agent", "just a quick answer please") == "off"


def test_toggle_wins_over_classifier(monkeypatch):
    monkeypatch.setattr(deliberation, "_difficulty", lambda r: "low")
    monkeypatch.setattr(deliberation, "FORCED", "high")
    assert deliberation.effort_for("chat", "hello") == "high"  # even a chat turn
    assert deliberation.effort_for("agent", "how many events today") == "high"


def test_classifier_runs_only_for_thinkable_tasks_with_a_request(monkeypatch):
    monkeypatch.setattr(deliberation, "_difficulty", lambda r: "high")
    assert deliberation.effort_for("agent", "a task") == "high"
    assert deliberation.effort_for("reason", "a puzzle") == "high"
    assert deliberation.effort_for("chat", "hi") == "off"  # not thinkable
    assert deliberation.effort_for("clarify", "which one") == "off"
    assert (
        deliberation.effort_for("agent", "") == "off"
    )  # no request -> nothing to judge


# --- the classifier + its confidence floor -----------------------------------


class _Logprobs:
    def __init__(self, probs: dict[str, float]):
        self._probs = probs

    def raise_for_status(self):
        pass

    def json(self):
        return {
            "logprobs": [
                {
                    "top_logprobs": [
                        {"token": tok, "logprob": math.log(p)}
                        for tok, p in self._probs.items()
                    ]
                }
            ]
        }


def _difficulty_with(probs, monkeypatch):
    monkeypatch.setattr(
        deliberation.httpx, "post", lambda url, json, timeout: _Logprobs(probs)
    )
    return deliberation._difficulty("some request")


def test_difficulty_maps_tokens_and_floors_an_unsure_off(monkeypatch):
    assert (
        _difficulty_with({"none": 0.95, "some": 0.03, "lots": 0.02}, monkeypatch)
        == "off"
    )
    assert (
        _difficulty_with({"some": 0.80, "none": 0.15, "lots": 0.05}, monkeypatch)
        == "low"
    )
    assert (
        _difficulty_with({"lots": 0.85, "some": 0.10, "none": 0.05}, monkeypatch)
        == "high"
    )
    # an UNSURE "none" (below the 0.70 floor) is bumped to low — wrong costs more than slow
    assert (
        _difficulty_with({"none": 0.55, "some": 0.40, "lots": 0.05}, monkeypatch)
        == "low"
    )


def test_difficulty_falls_back_to_low_on_failure(monkeypatch):
    import httpx

    def boom(url, json, timeout):
        raise httpx.ConnectError("no server")

    monkeypatch.setattr(deliberation.httpx, "post", boom)
    assert deliberation._difficulty("anything") == "low"


# --- handler mapping + loop propagation --------------------------------------


def test_think_for_maps_effort_to_each_models_think_value(monkeypatch):
    monkeypatch.setattr(deliberation, "_difficulty", lambda r: "high")
    assert (
        local.think_for("maternion/spark-x2.6:4b", task="agent", request="x") == "high"
    )
    assert (
        local.think_for("qwen3.5:9b", task="agent", request="x") is True
    )  # boolean-only
    assert local.think_for("maternion/spark-x2.6:4b", task="chat", request="x") is False


class _ChatResp:
    def raise_for_status(self):
        pass

    def json(self):
        return {
            "message": {
                "role": "assistant",
                "content": "done",
            },  # no tool_calls -> ends
            "prompt_eval_count": 1,
            "eval_count": 1,
        }


def test_agent_loop_carries_the_effort_it_is_handed(monkeypatch):
    # run_agent is given the effort (the orchestrator decides it once); every step's model
    # call must carry it — the classifier never runs inside the loop.
    captured = {}

    def fake_post(url, json, timeout):
        captured["think"] = json["think"]
        return _ChatResp()

    monkeypatch.setattr(loop.httpx, "post", fake_post)
    list(loop.run_agent("task", [], [], think="low"))
    assert captured["think"] == "low"
