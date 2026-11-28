"""The deliberation layer (Phase A): the effort policy, how the handler maps an effort to
each model's `think` value, and that the agent loop carries the level into its model call.
"""

from assistant import deliberation
from assistant.agent import loop
from assistant.models import local


def test_effort_policy_deliberates_on_loop_and_reason_only():
    # The agent loop (action + fact turns run through it) and a multi-step reason turn
    # deliberate; chat and a clarifying question stay fast; anything unknown is off.
    assert deliberation.effort_for("agent") == "low"
    assert deliberation.effort_for("reason") == "low"
    assert deliberation.effort_for("chat") == "off"
    assert deliberation.effort_for("clarify") == "off"
    assert deliberation.effort_for("anything-else") == "off"
    assert deliberation.effort_for() == "off"  # default task = chat


def test_think_for_maps_effort_to_each_models_think_value():
    # A graded model (Spark) takes the level string; a boolean-only model (qwen) takes
    # True for any on-effort; off is always False.
    assert local.think_for("maternion/spark-x2.6:4b", task="agent") == "low"
    assert local.think_for("maternion/spark-x2.6:4b", task="reason") == "low"
    assert local.think_for("maternion/spark-x2.6:4b", task="chat") is False
    assert local.think_for("qwen3.5:9b", task="agent") is True  # boolean, not a level
    assert local.think_for("qwen3.5:9b", task="chat") is False


class _Resp:
    def __init__(self, payload):
        self.payload = payload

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


def test_agent_loop_call_carries_the_deliberation_level(monkeypatch):
    # The loop's model call must carry the effort the deliberation layer assigns the agent
    # task (Spark -> "low") — proof the layer reaches the loop, not just the chat stream.
    captured = {}

    def fake_post(url, json, timeout):
        captured["think"] = json["think"]
        return _Resp(json)

    monkeypatch.setattr(loop.httpx, "post", fake_post)
    loop._chat([{"role": "user", "content": "x"}], [])
    assert captured["think"] == "low"
