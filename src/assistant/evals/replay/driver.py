"""The surface boundary: what a surface sends, and what it gets back.

A driver has one job: "send this user message on this thread with this approval policy;
return the timestamped events and the final visible answer". Everything the suite measures
at the surface is computed from a `TurnResult`, so a new backend needs a new driver and
nothing else.

Two drivers fit this shape:
  today.py     — today's backend. The surface holds the history and calls `respond()`;
                 the driver reproduces the GUI's glue exactly.
  (later)      — the surface contract: thread id and message in, typed events out. The
                 backend holds the thread; the driver only forwards and timestamps.

Event kinds the metrics read (a driver maps its backend's events onto these names):
  delta              a piece of the visible answer                      text = the piece
  tool_call          the backend started a tool                         text = tool name
  tool_result        a tool finished                 text = tool name, data.ok says how
  approval_request   the backend asks to run a write                    text = tool name
  approval_decision  the surface's answer to that                       data.approved
  compaction         older history was summarised or trimmed, and the backend said so
  status             canned progress text — NOT model output
Any other kind is carried through for the record and ignored by the metrics.
"""

from dataclasses import asdict, dataclass, field
from typing import Literal, Protocol

ApprovalPolicy = Literal["approve", "deny"]


@dataclass
class SurfaceEvent:
    t: float  # seconds since the message was submitted
    kind: str
    text: str = ""
    data: dict = field(default_factory=dict)


@dataclass
class TurnResult:
    thread_id: str
    text: str  # the user message as submitted
    answer: str  # the final visible answer
    events: list[SurfaceEvent]
    submitted_at: float  # wall clock, epoch seconds
    duration_s: float  # submit -> last event
    # None when the turn ended naturally; otherwise why the backend stopped it
    # (step limit, time, repeat, model error, a surface-level error).
    stop_state: str | None = None
    # How many messages the surface holds after the turn (None when the backend holds
    # the thread and the surface holds nothing).
    held_messages: int | None = None

    def to_json(self) -> dict:
        return asdict(self)

    @classmethod
    def from_json(cls, raw: dict) -> "TurnResult":
        events = [SurfaceEvent(**event) for event in raw["events"]]
        return cls(**{**raw, "events": events})


class Driver(Protocol):
    """How the suite talks to an assistant, whatever is behind it."""

    name: str

    def open(self, thread_id: str, history: list[dict] | None = None) -> None:
        """Start a thread. `history` (a list of {role, content}) seeds it with an
        earlier conversation — used to replay a stored session up to a chosen point."""

    def send(self, thread_id: str, text: str, approval: ApprovalPolicy) -> TurnResult:
        """Submit one user message and run the turn to its end. `approval` answers every
        write the backend asks to run during this turn."""

    def close(self) -> None:
        """Release whatever the driver holds."""
