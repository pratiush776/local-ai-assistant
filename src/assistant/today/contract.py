"""A dated proposal is never permission to change Calendar, mail or reminders.

All times are local HH:MM on one date. A revision belongs to that entire day,
including its evening answer. The server owns all calculations and identities.
"""

from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

Time = Annotated[str, StringConstraints(pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")]
Label = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=1,
        max_length=180,
        pattern=r"^[^\x00-\x1f\x7f]+$",
    ),
]


class Problem(ValueError):
    """One safe question or explanation that the person can act on."""


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class Fixed(Record):
    label: Label
    start: Time
    end: Time


class Intent(Record):
    goal: Label
    outcome: Label
    first_step: Label
    start: Time
    end: Time
    minutes: int = Field(ge=1, le=720)
    minimum: int | None = Field(default=None, ge=1, le=720)
    break_minutes: int = Field(default=10, ge=0, le=120)
    buffer_minutes: int = Field(default=0, ge=0, le=180)
    fixed: list[Fixed] = Field(default_factory=list, max_length=12)

    @model_validator(mode="after")
    def bounds(self) -> Self:
        if self.minimum is not None and self.minimum > self.minutes:
            raise ValueError("Minimum exceeds the requested duration")
        if self.start >= self.end or any(b.start >= b.end for b in self.fixed):
            raise ValueError("Use an end time later than the start")
        return self


class Block(Record):
    start: Time
    end: Time
    kind: Literal["work", "break", "fixed", "buffer", "open"]
    label: str


class Proposal(Record):
    intent: Intent
    blocks: list[Block]
    due: list[Time]
    remaining: int
    reason: str
    backup: str
    source_key: str


class Review(Record):
    status: Literal["done", "partial", "missed", "skip"]
    next_step: Label | None = None


class Day(Record):
    date: str
    today: str
    now: Time
    revision: int
    accepted: Proposal | None = None
    proposal: Proposal | None = None
    # A chat-only calculation has no authority as a saved proposal.
    suggestion: Proposal | None = Field(default=None, exclude=True)
    accepted_stale: bool = False
    proposal_stale: bool = False
    review: Review | None = None
    seed: Intent | None = None


class Change(Record):
    date: str
    revision: int = Field(ge=0)
    action_id: Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9_-]{8,80}$")]
    action: Literal["prepare", "recover", "accept", "dismiss", "review", "clear"]
    intent: Intent | None = None
    from_seed: bool = False
    review: Review | None = None

    @model_validator(mode="after")
    def payload(self) -> Self:
        if self.from_seed and self.action != "prepare":
            raise ValueError("Only a new proposal can use a suggested step")
        if (self.action == "prepare") != (self.intent is not None) or (
            self.action == "review"
        ) != (self.review is not None):
            raise ValueError("Supply just the inputs for the selected action")
        return self
