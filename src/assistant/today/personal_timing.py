"""Decide how prominently to show one already supported, permitted idea."""

from datetime import datetime, timedelta
from typing import Literal, NamedTuple

from . import brief, placement

BUFFER = 5  # Keep the same transition time as other Today suggestions.


def _fits(at: datetime, duration: int, items: list[dict]) -> bool:
    """Require the whole opening to work under the calendar's own rules."""
    if not isinstance(items, list):
        return False
    for item in items:
        if not isinstance(item, dict) or item.get("kind") not in (
            "event",
            "upcoming",
            "reminder",
        ):
            return False
        if item.get("leave_at") is not None:
            leave, start = (
                brief._local(item["leave_at"]),
                brief._local(item.get("start")),
            )
            if not leave or not start or leave > start or item["kind"] == "reminder":
                return False
    try:
        placement.validate(at.strftime("%H:%M"), duration, at, items)
    except (placement.Conflict, KeyError, OverflowError):
        return False
    return True


def choose(
    *,
    at: datetime,
    until: datetime,
    minutes: int,
    free: int | None,
    items: list[dict],
    fresh: bool,
    allowed: bool,
    quiet: bool,
    handled: bool,
    scheduled: bool,
    deferred: bool,
    nudged: bool,
    opening: bool,
    ready: bool,
    competing: bool,
) -> Literal["hide", "shelf", "suggest", "offer"]:
    """The caller tracks an invitation per goal, even across revised sources.

    A shelf item stays available through Schedule. An opening card is passive.
    Only an offer can interrupt, and only with a separate, affirmative grant.
    """
    if (
        handled
        or type(minutes) is not int
        or not 0 < minutes <= 1440
        or any(not isinstance(t, datetime) or t.tzinfo is not None for t in (at, until))
        or until <= at
    ):
        return "hide"
    if scheduled:
        return "shelf"
    remaining = until - at
    if remaining < timedelta(minutes=minutes):
        return "hide"
    budget = minutes + BUFFER
    if (
        quiet
        or deferred
        or competing
        or nudged
        or not fresh
        or not ready
        or type(free) is not int
        or free < budget
        or remaining < timedelta(minutes=budget)
        or not _fits(at, budget, items)
    ):
        return "shelf"
    return "offer" if allowed is True and opening is False else "suggest"


class Projection(NamedTuple):
    finish_at: datetime
    minutes_left_after: int | None = None
    free_until: datetime | None = None
    limit: str | None = None


def if_started_now(
    *, at: datetime, minutes: int, free: int | None, items: list[dict]
) -> Projection | None:
    """Use Today's opening, including the transition in the time left over."""
    if (
        not isinstance(at, datetime)
        or at.tzinfo is not None
        or type(minutes) is not int
        or minutes <= 0
        or type(free) is not int
        or not minutes + BUFFER <= free <= 1440
        or not _fits(at, free, items)
    ):
        return None
    finish = at + timedelta(minutes=minutes)
    stop = at + timedelta(minutes=free)
    # Midnight caps Today's calculation. It isn't a commitment.
    if stop.date() != at.date():
        return Projection(finish)
    for item in items:
        if item["kind"] == "upcoming":
            continue
        stamp = brief._local(item.get("leave_at") or item["start"])
        if stamp != stop:
            continue
        limit = (
            "you need to leave"
            if item.get("leave_at")
            else "your reminder is due"
            if item["kind"] == "reminder"
            else "your next event starts"
        )
        return Projection(finish, free - minutes, stop, limit)
    return Projection(finish)


def explain(
    *,
    key: str,
    at: datetime,
    until: datetime,
    minutes: int,
    free: int | None,
    items: list[dict],
) -> str:
    """Explain a real opening. Midnight is a computation limit, not a commitment."""

    def clock(t: datetime) -> str:
        return t.strftime("%I:%M %p").lstrip("0")

    for item in items:
        if item.get("idea_id") == key:
            return f"It’s on your calendar for {clock(datetime.fromisoformat(item['start']))}."
    if free is None:
        return "I can’t verify an opening right now."
    if until - at < timedelta(minutes=minutes):
        return "There isn’t time to finish this before the opportunity ends."
    estimate = if_started_now(at=at, minutes=minutes, free=free, items=items)
    if not estimate:
        return f"I’d leave this for later. It needs {minutes} minutes plus {BUFFER} to switch tasks."
    if estimate.finish_at + timedelta(minutes=BUFFER) > until:
        return "That would leave too little margin before the opportunity ends."
    finish = clock(estimate.finish_at)
    if estimate.free_until:
        return (
            f"Starting now, you could finish by {finish}, with "
            f"{estimate.minutes_left_after} minutes before {estimate.limit} "
            f"at {clock(estimate.free_until)}."
        )
    return (
        f"Starting now, you could finish by {finish}. I don’t see a calendar conflict."
    )
