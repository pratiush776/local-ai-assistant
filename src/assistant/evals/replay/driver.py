"""The surface boundary: what a surface sends, and what it gets back.

A driver has one job: "send this user message on this thread with this approval policy;
return the timestamped events and the final visible answer". Everything the suite measures
at the surface is computed from a `TurnResult`, so a new backend needs a new driver and
nothing else.

Two drivers fit this shape:
  today.py     — today's backend. The surface holds the history and calls `respond()`;
                 the driver reproduces the GUI's glue exactly.
  contract.py  — the surface contract (agent/engine.py): thread id and message in, typed
                 events out. The backend holds the thread; the driver only forwards and
                 timestamps.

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

# The new loop's thinking is a fixed level for a run; "auto" (a classifier choosing per
# turn) exists only on today's path. Kept here, free of any backend import, because the
# command line refuses the combination before a worker starts (contract.py raises it).
ENGINE_THINKING_LEVELS = ("off", "low", "high")
ENGINE_NO_AUTO_THINKING = (
    "the new turn loop (--driver engine) has no thinking classifier, so thinking "
    "'auto' does not exist for it: pass --thinking off, low or high"
)


def surface_text(text: str) -> str:
    """What the GUI does to the typed text before the turn starts. Every driver applies
    it, so both backends are sent the same message."""
    text = text.strip()
    low = text.lower()
    if low.startswith("/claude"):
        raise ValueError(
            "'/claude' sends the turn to a paid model; the replay suite never does"
        )
    if low.startswith("/local"):
        text = text[6:].strip()
    if not text:
        raise ValueError("an empty message starts no turn")
    return text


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
    # submit -> the end of the turn: the last event, or the `done` event for a backend
    # that keeps working after it (contract.py)
    duration_s: float
    # None when the turn ended naturally; otherwise why the backend stopped it
    # (step limit, time, repeat, model error, a surface-level error).
    stop_state: str | None = None
    # How many messages the surface holds after the turn (None when the backend holds
    # the thread and the surface holds nothing).
    held_messages: int | None = None
    # Seconds the backend went on working after the answer was complete (`done` -> the
    # end of its event stream: the summary written after a turn). None when the driver
    # does not measure it (today's backend, and results stored before it existed).
    busy_after_s: float | None = None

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
