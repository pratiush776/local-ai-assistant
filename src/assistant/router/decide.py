"""The router: decide how to handle a request.

One local model (Spark-X2.6-4B) reads the label distribution from a single-token
logprobs call, then choose_label() picks the highest-scoring label and the turn is
handled locally. There is no "ask" (clarify) route: the ask-route investigation showed
label-uncertainty fires on CLEAR requests ("what reminders do I have" — is that fact,
action or chat?) and misses genuinely vague ones ("book it" routes to action at 0.97),
so clarifying on it was friction, not help. A categorically ambiguous request is still
clear to the agent loop, which answers it or asks for clarification itself on real need.

Escalation to Claude stays user-authorized (force_escalate in respond); there is no
automatic ambiguity-escalation (a headless cost-gated path can be added when headless
use is actually built, on a real signal rather than this label-uncertainty one).
"""

import math
from collections import defaultdict
from typing import Literal, cast

import httpx
from pydantic import BaseModel

from ..models.local import DEFAULT_LOCAL_MODEL
from ..models.ollama import LOCAL_CONTEXT_WINDOW

OLLAMA_URL = "http://localhost:11434/api/chat"
MODEL = DEFAULT_LOCAL_MODEL  # routes 6/6, supports single-token logprobs
# The classify call predicts a single token; it should fail fast rather than make the user
# wait on a dead or overloaded Ollama. A breach ends the turn cleanly (respond() catches it
# and shows the busy message) instead of stalling the whole turn behind the router.
CLASSIFY_TIMEOUT = 30

Label = Literal["action", "fact", "reason", "chat"]
Route = Literal[
    "local", "escalate"
]  # decide() always picks local; escalate is force-only
LABELS: set[Label] = {"action", "fact", "reason", "chat"}

LABEL_RULES = """- action: needs a tool and your approval to change something in the world (send, book, set, buy, schedule, delete).
- fact: the user is asking for a specific real-world fact, name, date, number, or current/personal info they do not provide — choose fact EVEN IF you think you know it. (Asking you to create, write, suggest, or brainstorm something is NOT fact.)
- reason: answering needs calculation or multi-step deduction — choose reason even if it looks simple.
- chat: needs nothing external and no calculation — writing, rewriting, summarising, translating, giving an opinion, or creating/brainstorming/suggesting open-ended content (ideas, plans, lists), even if it draws on general knowledge.
Treat a personal update or preference shared without a request as chat. An update about what the user is doing is not a request for you to take an action. A fact the user supplies is not a fact lookup.
If several fit, pick the first in this order: action, fact, reason, chat."""

LABEL_EXAMPLES = """Request: Write a short poem about autumn.
Answer: chat
Request: Create a workout plan to strengthen my upper body.
Answer: chat
Request: Give me some ideas for a 5-year-old's birthday party.
Answer: chat
Request: I've switched to tea in the mornings.
Answer: chat
Request: I'm going back to a one-book limit at the library.
Answer: chat
Request: Who won the Nobel Prize in Physics in 2019?
Answer: fact
Request: What is the current population of Tokyo?
Answer: fact
Request: A shirt costs $40 after a 20% discount. What was the original price?
Answer: reason
Request: I have meetings at 2pm, 3pm and 4pm, each 45 minutes. Do any overlap?
Answer: reason
Request: Send an email to Sam asking to reschedule Friday.
Answer: action
Request: Set a reminder for my dentist appointment tomorrow at 9am.
Answer: action"""


class Decision(BaseModel):
    route: Route = "local"  # decide() always picks local; force_escalate sets escalate
    label: Label | None = None  # the chosen label
    confidence: float = 0.0  # the top label's probability


def label_scores(request: str, context: str = "") -> dict[str, float]:
    """One forward pass: read the first-token logprobs, return raw
    distribution over the 4 labels."""
    prompt = f"""Classify what the user's NEXT step needs. Reply with ONE word: action, fact, reason, or chat.
{LABEL_RULES}

Examples:
{LABEL_EXAMPLES}

Conversation so far:
{context or "(none)"}

Request: {request}
Answer:"""
    payload = {
        "model": MODEL,
        "messages": [{"role": "user", "content": prompt}],
        "think": False,
        "stream": False,
        "logprobs": True,
        "top_logprobs": 8,
        "options": {
            "num_ctx": LOCAL_CONTEXT_WINDOW,
            "temperature": 0,
            "num_predict": 1,
        },
    }
    r = httpx.post(OLLAMA_URL, json=payload, timeout=CLASSIFY_TIMEOUT)
    r.raise_for_status()
    first = r.json()["logprobs"][0]

    probs: dict[str, float] = defaultdict(float)
    for cand in first["top_logprobs"]:
        tok = cand["token"].strip().lower()
        if tok in LABELS:
            probs[tok] += math.exp(cand["logprob"])
    return probs


def choose_label(scores: dict[str, float]) -> Label:
    """The router's pick: the highest-scoring label. No winner threshold, no "ask" — a
    categorically ambiguous request (the model spreading mass across labels) is still clear
    to the agent loop, which answers it or asks for clarification itself on real need. An
    empty distribution (the model named no known label) defaults to chat."""
    if not scores:
        return "chat"
    return cast(Label, max(scores, key=scores.get))


def choose_strategy() -> str:
    """Memory-aware hook. Single model on this machine; two-model path is for
    the cloud box (#10) where memory isn't the constraint. Kept trivial for now."""
    return "single"


def decide(request: str, context: str = "") -> Decision:
    scores = label_scores(request, context)
    return Decision(
        route="local",
        label=choose_label(scores),
        confidence=max(scores.values(), default=0.0),
    )
