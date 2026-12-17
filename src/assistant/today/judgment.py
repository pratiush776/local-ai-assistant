"""Decide which already authorized findings merit space in the fictional brief.

A direct change to a commitment stays visible. For the one optional place,
correct earlier advice first, then prefer a decision over background reading.
No model here, no write, and no permission to interrupt or schedule anything.
"""

import re
from datetime import datetime
from enum import IntEnum
from typing import NamedTuple

from . import investigate
from .findings import Finding, Initiative


class _Priority(IntEnum):
    REPLY = 0
    CORRECTION = 1
    DECISION = 2
    REVIEW = 3


class _Case(NamedTuple):
    priority: _Priority
    by: datetime
    reason: str
    question: str | None = None


def _local(value: str | None) -> datetime | None:
    """Ignore unusable timestamps rather than guessing a time or zone."""
    try:
        stamp = datetime.fromisoformat(value or "")
    except (TypeError, ValueError):
        return None
    return stamp if stamp.tzinfo is None else None


def _nearby(at: datetime, commitments: list[dict]) -> list[tuple[datetime, str]]:
    """The trial considers today and the next two local calendar days."""
    nearby = []
    for event in commitments:
        title = event.get("title")
        if not investigate._short(title, 180):
            continue
        start, end = _local(event.get("start")), _local(event.get("end"))
        if start and end and at < start < end and (start.date() - at.date()).days <= 2:
            nearby.append((start, title.strip()))
    return nearby


def _when(at: datetime, start: datetime) -> str:
    days = (start.date() - at.date()).days
    return "today" if not days else "tomorrow" if days == 1 else f"on {start:%A}"


def _case(
    item: Finding, at: datetime, nearby: list[tuple[datetime, str]]
) -> _Case | None:
    if item.carried or len(item.sources) < 2:
        return None

    if logistics := item.logistics:
        deadline = _local(item.expires_at)
        if deadline and at < deadline and (deadline.date() - at.date()).days <= 2:
            return _Case(
                _Priority.CORRECTION, deadline, logistics.reason, logistics.question
            )
        return None

    if research := item.research:
        # A publisher's validity cutoff is not the start of the event.
        start = _local(research.starts_at)
        if research.checked_on != at.date().isoformat() or not start or start <= at:
            return None
        if research.decision != "confirmed":
            # Only previously supported leads reach this branch (research.project).
            return _Case(
                _Priority.CORRECTION,
                start,
                "The earlier details are no longer reliable for making plans.",
            )
        if (start.date() - at.date()).days <= 1:
            return _Case(
                _Priority.DECISION,
                start,
                f"It’s {_when(at, start)}. {research.why}",
            )

    if item.kind == "study":
        # The approved study guide expires exactly at its linked commitment.
        deadline = datetime.fromisoformat(item.expires_at)
        for start, title in nearby:
            if start == deadline and investigate._terms(title) & investigate._terms(
                item.sources[0].title
            ):
                return _Case(
                    _Priority.REVIEW,
                    start,
                    f"{title} is {_when(at, start)}. These notes can guide your review.",
                )

    if trial := item.comparison:
        if not trial.motivation or trial.as_of != at.date().isoformat():
            return None
        # A shared word like "exam" is insufficient. Require a single named
        # commitment in the person's own words, never just in a source note.
        matches = [
            (start, title)
            for start, title in nearby
            if len(investigate._terms(title)) >= 2
            and re.search(
                rf"(?<!\w){re.escape(title)}(?!\w)",
                trial.motivation.text,
                re.IGNORECASE,
            )
        ]
        if len(matches) != 1:
            return None
        start, title = matches[0]
        why = f"{title} is {_when(at, start)}."
        methods = {r.option for r in trial.rows}
        comparable = {r.option for r in trial.rows if r.comparable}
        if len(methods) != 2:
            return None
        if trial.state == "gap" and len(comparable) == 1:
            (missing,) = methods - comparable
            return _Case(
                _Priority.DECISION,
                start,
                why
                + " One more score would let us compare both methods at the same delay.",
                f"Do you have a score for {missing.lower()} after {trial.condition}?",
            )
        if trial.state != "gap" and comparable == methods:
            return _Case(
                _Priority.REVIEW,
                start,
                why + " Both methods have scores at the same delay.",
            )
    return None


def choose(
    findings: list[Finding],
    at: datetime,
    commitments: list[dict],
    *,
    quiet: bool = False,
    answered: str | None = None,
) -> list[Finding]:
    """Preserve evidence and identity even for results available only on request."""
    nearby = _nearby(at, commitments)
    updates, optional = [], []
    for item in findings:
        expiry = _local(item.expires_at)
        if not expiry or expiry <= at:
            continue
        if item.kind == "update":
            placement = Initiative(
                surface="brief", reason="This changes a commitment today."
            )
            updates.append(item.model_copy(update={"initiative": placement}))
        else:
            case = None if quiet else _case(item, at, nearby)
            if case and item.id == answered and item.comparison and not case.question:
                case = _Case(_Priority.REPLY, case.by, case.reason)
            optional.append((item, case))

    winner = min(
        (
            (case.priority, case.by, item.id, i)
            for i, (item, case) in enumerate(optional)
            if case
        ),
        default=None,
    )
    context = []
    for i, (item, case) in enumerate(optional):
        if case and winner and i == winner[-1]:
            placement = Initiative(
                surface="brief", reason=case.reason, question=case.question
            )
            updates.append(item.model_copy(update={"initiative": placement}))
        else:
            reason = case.reason if case else "Available if you want to ask about it."
            placement = Initiative(surface="context", reason=reason)
            context.append(item.model_copy(update={"initiative": placement}))
    return updates + context
