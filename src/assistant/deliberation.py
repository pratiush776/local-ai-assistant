"""The deliberation layer: how hard should the model think on a turn?

A policy module, parallel to the router. The router decides WHAT handles a turn
(chat, fact, reason, action); this decides HOW HARD the model deliberates while
doing it. One question — `effort_for(task) -> off | low | high` — consulted by
every free-generation path (the chat stream and the agent loop) through the one
`models.local.think_for` seam. Nothing here knows about Ollama or a specific
model: the handler maps an effort to the `think` value a given model accepts.

Phase A (this version) is a deliberately simple, explicit placeholder: the agent
loop (both action and fact turns run through it) and a multi-step reasoning turn
deliberate at a light level; plain chat and a clarifying question stay fast.
Measured on Spark: `low` fixes the known multi-step date-math failure (OWN3) with
no regressions, so it is the default on-level — `high` is reserved for the hard
cases Phase B will single out.

Phase B swaps the body of `effort_for` for a real difficulty signal (a cheap
heuristic or a small classifier, graded off/low/high) — no caller changes, because
the interface is this one function.
"""

from typing import Literal

Effort = Literal["off", "low", "high"]

# Which turn kinds deliberate, and at what level. Keyed on the `task` each free-gen call
# passes to think_for: "agent" (the tool-use loop), "reason" (multi-step plain generation),
# "chat"/"clarify" (fast). Anything not listed stays off.
_EFFORT_BY_TASK: dict[str, Effort] = {
    "agent": "low",
    "reason": "low",
}


def effort_for(task: str = "chat") -> Effort:
    """How hard the model should deliberate on a turn of this kind. The single policy
    point; Phase B replaces this body with a difficulty signal, same signature."""
    return _EFFORT_BY_TASK.get(task, "off")
