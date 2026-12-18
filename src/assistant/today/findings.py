"""Shared evidence contract for the stepped local trial."""

import hashlib
import json
from typing import Literal

from pydantic import Field

from .contract import Record


class Practice(Record):
    start: str
    check: str
    adjust: str
    # A short test for interpreting a report, separate from the instructions.
    # Derived from trusted practice routines. Never model-generated or stored.
    criteria: str = Field(default="", exclude=True)
    success: str = Field(
        "Sounds like that worked for this attempt. You can stop here.", exclude=True
    )
    blocked: str = Field(
        "Let’s pause there. What’s available to try instead?", exclude=True
    )
    clarify: str = Field("", exclude=True)
    check_set: bool = Field(False, exclude=True)
    diagnose: str = Field("", exclude=True)
    # Each case maps an observed symptom to one reversible adjustment.
    retries: dict[str, tuple[str, str]] = Field(default_factory=dict, exclude=True)


class WebNote(Record):
    insight: str
    next_step: str
    limit: str
    checked_on: str


class Source(Record):
    url: str | None = None
    title: str
    text: str
    published: str | None = None


class Research(Record):
    starts_at: str | None = None
    decision: Literal["confirmed", "uncertain", "blocked"]
    why: str
    check: str
    next_step: str | None
    checked_on: str


class Observation(Record):
    option: str
    condition: str
    score: int
    total: int
    comparable: bool


class Comparison(Record):
    question: str
    motivation: Source | None = None
    as_of: str
    condition: str
    state: Literal["gap", "limited", "mixed", "tied"]
    rows: list[Observation]
    explanation: str
    steps: list[str]


class Initiative(Record):
    surface: Literal["brief", "context"]
    reason: str
    question: str | None = None


class Logistics(Record):
    state: Literal["fallback", "question", "warning"]
    last_start: str | None = None
    reason: str
    next_step: str | None
    question: str | None
    subject: str
    event_title: str
    primary: str
    providers: list[str]


class Personal(Record):
    # Short calendar context for the activity card, derived alongside timing.
    occasion: str = Field(default="", exclude=True)
    rationale: str = ""
    timing: str = ""
    title: str
    minutes: int
    material: str
    steps: list[str]


class Correction(Record):
    text: str
    at: str


class ScheduleChange(Record):
    """Compared local times. Only a verified reschedule notice has a receipt time."""

    title: str
    previous_start: str
    start: str
    end: str
    received: str | None


class Pickup(Record):
    revision: int
    detail: str


class Finding(Record):
    pickup: Pickup | None = Field(default=None, exclude_if=lambda v: v is None)
    schedule_change: ScheduleChange | None = Field(
        default=None, exclude_if=lambda v: v is None
    )
    progress_question: bool = Field(default=False, exclude=True)
    linked_key: str | None = Field(default=None, exclude=True)
    correction: Correction | None = Field(default=None, exclude_if=lambda v: v is None)
    linked_idea: str | None = Field(default=None, exclude_if=lambda v: v is None)
    record: Literal["answer", "question"] | None = None
    practice: Practice | None = None
    web: WebNote | None = None
    id: str
    kind: Literal[
        "pickup",
        "reminder",
        "study",
        "discovery",
        "update",
        "comparison",
        "logistics",
        "personal",
        "investigation",
    ]
    version: str
    summary: str
    expires_at: str
    sources: list[Source]
    idea_id: str | None = None
    carried: bool = False
    research: Research | None = None
    comparison: Comparison | None = None
    initiative: Initiative | None = None
    logistics: Logistics | None = None
    personal: Personal | None = None


def fingerprint(data: object) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
