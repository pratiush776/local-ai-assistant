"""What every turn loop hands its surfaces: the events, and the sentences a turn ends
with when the model could not answer.

Shared by the turn loop (`agent/engine.py`), the paid-model command
(`surface.ask_paid_model`), the surfaces that render the events, and the trace that
folds them (`trace/recorder.py`), so none of them has to import another. Imports nothing
from the package.
"""

from dataclasses import dataclass, field
from typing import Literal

# Shown when a model call — a loop's answering call or the paid model's — times out or
# the network drops instead of answering. The loops already turn every OTHER failure
# (a bad tool, running too long, getting stuck) into a graceful ending; a model-call
# timeout is the one that used to propagate uncaught and crash the turn. These give it the
# same clean ending. MODEL_BUSY_TAIL is the message as a trailing note, emitted as a `delta`
# so it renders on every surface (CLI prints, GUI appends) and marks a partial answer as cut
# off. We report rather than auto-retry: the trigger is the one local model being busy, and
# an immediate retry just re-queues behind the same backlog.
MODEL_BUSY_MESSAGE = (
    "The model didn't respond — the machine may be busy. Please try again in a moment."
)
MODEL_BUSY_TAIL = f"\n\n⚠️ {MODEL_BUSY_MESSAGE}"

# Shown when what the model would have to read no longer fits its window. The model server
# used to drop the oldest turns silently and answer from whatever was left; the gateway now
# refuses instead (ContextOverflow) and the turn ends by saying so, in the same two shapes
# as the busy message. Making a long conversation fit again is the context builder's job.
CONTEXT_OVERFLOW_MESSAGE = (
    "This conversation has grown too long for me to read in one go, so I stopped rather "
    "than answer from only part of it. Please start a new chat and ask again."
)
CONTEXT_OVERFLOW_TAIL = f"\n\n⚠️ {CONTEXT_OVERFLOW_MESSAGE}"


EventKind = Literal[
    "status",
    "compaction",
    "delta",
    # The reply being written asks for a tool: `text` is the name the model wrote, sent
    # while it still writes the arguments. `data["what"]` is the value of its `what`,
    # for a tool whose first argument that is, else None.
    "naming",
    "citations",
    "done",
    "tool_call",
    "tool_result",
    "approval_request",
    # A tool made a list, or opened an item, for the person (`agent.snapshot.show`).
    "show",
    # The assistant changed items: their refs (`agent.snapshot.changed`).
    "changed",
    # A change made earlier in the chat was asked to be taken back: its request, and what
    # its receipt offers now (`agent.changes`).
    "undone",
    # A tool started a background job (a picture): the job as the page reads it.
    "job",
    # One per model call a loop makes: the gateway's record of that call (timings,
    # tokens, stop reason — never text). For the trace; surfaces ignore it.
    "model_call",
]


@dataclass
class Event:
    """One thing that happened this turn. `text` carries human-readable status or
    a streamed token; `data` carries structured detail for a GUI to render."""

    kind: EventKind
    text: str = ""
    data: dict = field(default_factory=dict)
