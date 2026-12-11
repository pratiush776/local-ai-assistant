"""The surface boundary: what a surface sends, and what it gets back.

A driver has one job: "send this user message on this thread with this approval policy;
return the timestamped events and the final visible answer". Everything the suite measures
at the surface is computed from a `TurnResult`, so a new backend needs a new driver and
nothing else.

The one driver is contract.py: the surface contract of the turn loop (agent/engine.py) —
thread id and message in, typed events out. The backend holds the thread; the driver only
forwards, timestamps and maps the events. It runs inside the worker process (worker.py);
the parent talks to it through hermetic.WorkerDriver, which has this same shape.

Event kinds the metrics read (the driver maps the loop's events onto these names):
  delta              a piece of the visible answer                      text = the piece
  tool_call          the backend started a tool                         text = tool name
  tool_result        a tool finished                 text = tool name, data.ok says how
  approval_request   the backend asks to run a write                    text = tool name
  approval_decision  the surface's answer to that                       data.approved
  compaction         older history was summarised or trimmed, and the backend said so
  status             canned progress text — NOT model output
  done               the turn ended         data.spoken = the fact lines of the changes
                                            it ended on after a yes, when it said nothing
Any other kind is carried through for the record and ignored by the metrics.

Runs stored by the driver that came before it (`today`, the old answer path behind the
window's old glue) say so in their metadata; the metrics read them by their own rule.
"""

from dataclasses import asdict, dataclass, field
from typing import Literal, Protocol

ApprovalPolicy = Literal["approve", "deny"]

# The driver's name, as a run's metadata records it. Kept here, free of any backend
# import, because the parent process (the suite, the command line) names it too.
DRIVER = "engine"
# The loop's thinking is a fixed level for a run: one of these, "off" being the app's
# default. Kept here for the same reason: the command line checks it before a worker
# starts.
THINKING_SETTINGS = ("off", "low", "high")


def surface_text(text: str) -> str:
    """What the window does to the typed text before the turn starts: the driver
    applies it, so the loop is sent the message a person's turn would send."""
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
    # submit -> the end of the turn: the `done` event (the loop keeps working after it),
    # or the last event when there was no `done`
    duration_s: float
    # None when the turn ended naturally; otherwise why the backend stopped it
    # (step limit, time, repeat, model error, a surface-level error).
    stop_state: str | None = None
    # How many messages the surface holds after the turn (None when the backend holds
    # the thread and the surface holds nothing, as the loop does; runs of the removed
    # driver stored a count).
    held_messages: int | None = None
    # Seconds the backend went on working after the answer was complete (`done` -> the
    # end of its event stream: the summary written after a turn). None when it was not
    # measured (no `done`, and results stored by the removed driver or before it existed).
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
