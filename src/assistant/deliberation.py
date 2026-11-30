"""The deliberation layer: how hard should the model think on a turn?

A policy module, parallel to the router. The router decides WHAT handles a turn;
this decides HOW HARD the model deliberates while doing it. One question —
`effort_for(task, request) -> off | low | high` — consulted by every free-generation
path (the chat stream and the agent loop) through the one `models.local.think_for`
seam. Nothing here knows about a specific model: the handler maps an effort to the
`think` value a given model accepts.

The effort is decided in order of authority:
  1. an explicit CUE in the user's own message ("think carefully" / "quick answer") —
     the most specific per-turn intent, so it wins;
  2. a standing human TOGGLE (`FORCED`, set by the GUI/CLI) — Auto by default;
  3. the automatic DIFFICULTY classifier — a single-token logprobs read (the router's
     mechanism) over none/some/lots, run once per turn, and only for the thinkable
     tasks (the agent loop and reasoning). A confidence floor keeps a borderline turn
     from being starved: we skip thinking only when the classifier is SURE it is
     trivial — otherwise a bit of thinking, because a wrong answer costs more than a
     slow one.

The classifier call is made once per turn by the caller (the orchestrator / the eval),
never inside the agent loop, so the loop's model calls stay a pure function of the
effort handed to them.
"""

import math
from collections import defaultdict
from typing import Literal

import httpx

from .models import gateway

Effort = Literal["off", "low", "high"]

# A standing human override. None = Auto (let the layer decide). The GUI/CLI sets this.
FORCED: Effort | None = None

_THINKABLE = {"agent", "reason"}  # tasks that may auto-deliberate; others stay off

# --- 1. explicit cues in the user's own message ------------------------------
_CUE_HIGH = (
    "think hard", "think carefully", "think step by step", "think it through",
    "take your time", "reason carefully", "be thorough", "work through this carefully",
)  # fmt: skip
_CUE_OFF = (
    "don't overthink", "do not overthink", "quick answer", "just a quick",
    "don't think too hard", "no deep thinking", "off the top of your head",
)  # fmt: skip


def _cue(request: str) -> Effort | None:
    low = (request or "").lower()
    if any(p in low for p in _CUE_HIGH):
        return "high"
    if any(p in low for p in _CUE_OFF):
        return "off"
    return None


# --- 3. the automatic difficulty classifier ----------------------------------
_TOKENS = {"none": "off", "some": "low", "lots": "high"}
_OFF_FLOOR = 0.70  # trust an "off" only when this confident; else floor to low

_PROMPT = """Estimate the step-by-step reasoning needed to answer correctly, AFTER any \
information is looked up. Reply with ONE word: none, some, or lots.
- none: a plain lookup, recall, count, or display. Finding and reporting facts — even on a \
given date or for several named people — is none; the work is retrieval, not reasoning.
- some: ONE calculation or offset on top of the lookup — a percentage, a date shifted by \
a day, a duration or time-gap, or picking the max/earliest from a few values.
- lots: several constraints combined — availability/scheduling, overlap checks, or a chain \
of calculations where a single slip gives the wrong answer.

Examples:
Request: How many appointments do I have today?
Answer: none
Request: Please show me my unread emails.
Answer: none
Request: What scores did Olivia, Mia and Mason get?
Answer: none
Request: What was the original price if $40 is after a 20% discount?
Answer: some
Request: What date is the day before my dentist appointment?
Answer: some
Request: How much time do I have before my lunch on Wednesday?
Answer: some
Request: On 2024-05-15 I have a meeting before lunch — how much free time before it?
Answer: lots
Request: Am I free the day before my dentist appointment for a 1-hour lunch at noon?
Answer: lots
Request: Meetings at 2:00, 2:40 and 3:30, each 45 min — which overlap, and am I free at 3:15?
Answer: lots

Request: {req}
Answer:"""


def _difficulty(request: str, turn_id: str | None = None) -> Effort:
    """One single-token forward pass over none/some/lots -> off/low/high, with a floor
    so an unsure 'off' becomes 'low'. Any hiccup falls back to 'low' (a bit of thinking
    never breaks a turn) — the model not answering, no token coming back, or a request too
    long for the window (the turn's own model call will report that properly). The
    classifier runs on the default local model. `turn_id` only labels the call."""
    try:
        result = gateway.chat(
            [{"role": "user", "content": _PROMPT.format(req=request)}],
            model=gateway.DEFAULT_MODEL,
            purpose="think_level",
            turn_id=turn_id,
            think=False,
            logprobs=True,
            top_logprobs=8,
            options={"temperature": 0, "num_predict": 1},
            timeout=30,
        )
        first = result.logprobs[0]
    except (httpx.HTTPError, gateway.ContextOverflow, IndexError):
        return "low"
    probs: dict[str, float] = defaultdict(float)
    for cand in first["top_logprobs"]:
        tok = cand["token"].strip().lower()
        if tok in _TOKENS:
            probs[tok] += math.exp(cand["logprob"])
    if not probs:
        return "low"
    win = max(probs, key=probs.get)
    effort = _TOKENS[win]
    if effort == "off" and probs[win] < _OFF_FLOOR:
        return "low"  # not sure it's trivial -> don't starve it
    return effort


def effort_for(
    task: str = "chat", request: str = "", *, turn_id: str | None = None
) -> Effort:
    """How hard the model should deliberate on this turn. Precedence: an explicit cue in
    the user's message, then a standing human toggle, then the automatic classifier
    (thinkable tasks only). The single policy point; callers pass the task and request
    (and, when they have one, the turn's id to label the classifier's model call)."""
    cue = _cue(request)
    if cue is not None:
        return cue
    if FORCED is not None:
        return FORCED
    if task in _THINKABLE and (request or "").strip():
        return _difficulty(request, turn_id=turn_id)
    return "off"
