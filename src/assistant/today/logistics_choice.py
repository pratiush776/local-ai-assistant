"""Recheck a time-sensitive decision against the live clock and calendar.

Only the evidence reader interprets notices. This layer never books a slot,
contacts a provider, assumes the owner acted, or asks a model to do arithmetic.
"""

from datetime import datetime, timedelta
from typing import NamedTuple

from .brief import _local

_SUBMIT = timedelta(minutes=10)


class _Offer(NamedTuple):
    provider: str
    cutoff: datetime | None
    completion: datetime | None
    ids: tuple[str, ...]
    previous: datetime | None = None
    withdrawn: bool = False
    pickup_required: bool = False
    pickup_minutes: int | None = None
    delivery: bool = False
    terms_unchanged: bool = False


class _Window(NamedTuple):
    first: datetime
    last: datetime  # Latest possible start. The time in between can be busy.
    slack: timedelta  # Extra time in the widest single opening.


class _Route(NamedTuple):
    submit: _Window
    pickup: _Window | None
    margin: timedelta


class _Problem(NamedTuple):
    issue: str
    detail: str
    confirm_pickup: bool = False


def _text(value: str) -> str:
    if not isinstance(value, str) or not value.strip() or not value.isprintable():
        raise ValueError
    return value.strip()


def _stamp(value: str) -> datetime:
    stamp = _local(value)
    if stamp is None:
        raise ValueError
    return stamp


def _inactive(row: dict) -> bool:
    statuses = (
        "cancelled",
        "canceled",
        "completed",
        "done",
        "resolved",
        "declined",
        "handled",
    )
    return str(row.get("status", "")).strip().casefold() in statuses or any(
        row.get(key) is True for key in statuses
    )


def _blocked(event: dict) -> tuple[datetime, datetime]:
    start, end = _stamp(event["start"]), _stamp(event["end"])
    leave = _stamp(event["leave_at"]) if event.get("leave_at") is not None else start
    # As in placement.validate, ending at the due point is valid, starting
    # there isn't. The next selectable start is the following minute.
    if (
        leave > start
        or end < start
        or (end == start and event.get("kind") != "reminder")
    ):
        raise ValueError
    if event.get("kind") == "reminder" and end == start:
        return start, start + timedelta(minutes=1)
    travel = event.get("travel_minutes")
    if travel is not None:
        if type(travel) is not int or travel < 0:
            raise ValueError
        # Travel can explain a recorded departure. Never subtract it twice.
        leave = min(leave, start - timedelta(minutes=travel))
    return leave, end


def _with_trip(offer, earlier, revisions):
    """Honor a prior pickup condition when only the clocks change."""
    if offer.delivery or offer.pickup_required:
        return offer
    for date in earlier:
        terms = revisions[date]
        trips = [t for t in terms if t.pickup_required]
        if trips:
            duration = trips[0].pickup_minutes
            known = (
                offer.terms_unchanged
                and date == earlier[0]
                and all(
                    t.pickup_required and t.pickup_minutes == duration for t in terms
                )
            )
            return offer._replace(
                pickup_required=True,
                pickup_minutes=duration if known else None,
                ids=tuple(dict.fromkeys([*(t.ids[0] for t in trips), *offer.ids])),
            )
        if any(t.delivery or t.withdrawn for t in terms):
            break
    return offer


def _offers(rows: list[dict], at: datetime) -> dict[str, _Offer]:
    """Resolve by publication first. Missing hours cannot revive old advice."""
    by_provider = {}
    seen = set()
    for row in rows:
        if (
            row.get("official", True) is not True
            or row.get("approved", True) is not True
        ):
            continue
        published = _stamp(row["published"])
        if published > at:
            continue
        key, name = _text(row["id"]), _text(row["provider"])
        if key in seen:
            raise ValueError
        seen.add(key)
        withdrawn = row.get("withdrawn", False)
        cutoff, completion = _local(row.get("cutoff")), _local(row.get("ready_by"))
        if (
            withdrawn is not False
            or not cutoff
            or not completion
            or cutoff > completion
        ):
            cutoff = completion = None
        required, minutes = row.get("pickup_required", False), row.get("pickup_minutes")
        pickup = required is not False or minutes is not None
        if required is not True or type(minutes) is not int or minutes <= 0:
            minutes = None
        offer = _Offer(
            name,
            cutoff,
            completion,
            (key,),
            withdrawn=withdrawn is True,
            pickup_required=pickup,
            pickup_minutes=minutes,
            delivery=not pickup and row.get("delivery") is True,
            terms_unchanged=row.get("terms_unchanged") is True,
        )
        revisions = by_provider.setdefault(name.casefold(), {})
        revisions.setdefault(published, []).append(offer)

    offers = {}
    for provider, revisions in by_provider.items():
        newest, *earlier = sorted(revisions, reverse=True)
        current = sorted(revisions[newest], key=lambda r: r.ids)
        offer = current[0]
        # Simultaneous notices must agree on pickup and withdrawal too.
        if any(
            r._replace(provider=offer.provider, ids=offer.ids) != offer for r in current
        ):
            offers[provider] = _Offer(
                offer.provider, None, None, tuple(r.ids[0] for r in current)
            )
            continue
        if earlier and offer.cutoff:
            old = sorted(revisions[earlier[0]], key=lambda r: r.ids)
            prior = old[0].cutoff
            if prior and prior > offer.cutoff and all(r.cutoff == prior for r in old):
                offer = offer._replace(ids=old[0].ids + offer.ids, previous=prior)
            offer = _with_trip(offer, earlier, revisions)
        offers[provider] = offer
    return offers


def _window(
    available: datetime, deadline: datetime, duration: timedelta, busy
) -> _Window | None:
    """Use half-open calendar intervals, including known travel. Never join small gaps."""
    first = last = None
    slack = timedelta()
    cursor = available
    for start, end in [*busy, (deadline, deadline)]:
        stop = min(start, deadline)
        if stop - cursor >= duration:
            first = first or cursor
            last = stop - duration
            slack = max(slack, last - cursor)
        if start >= deadline:
            break
        cursor = max(cursor, end)
    return _Window(first, last, slack) if first and last else None


def decide(
    evidence: dict, events: list[dict], at: datetime, *, handled: bool = False
) -> dict | None:
    """Choose one verified route, one useful question, a warning or silence."""
    if handled or not evidence or not isinstance(at, datetime) or at.tzinfo:
        return None
    try:
        if _inactive(evidence) or evidence.get("approved", True) is not True:
            return None
        event_id = _text(evidence["event_id"])
        (event,) = (e for e in events if e["id"] == event_id)
        if (
            _inactive(event)
            or event.get("approved", True) is not True
            or event.get("kind") == "reminder"
        ):
            return None
        title, start = _text(event["title"]), _stamp(event["start"])
        need, _ = _blocked(event)
        target = f"departure for {title}" if need < start else title
        if need <= at:
            return None
        busy = sorted(_blocked(e) for e in events if not _inactive(e))
        subject = _text(evidence["subject"])
        if not subject.casefold().startswith(("the ", "your ", "a ", "an ")):
            subject = f"the {subject}"
        ready = (
            _stamp(evidence["ready_at"]) if evidence["ready_at"] is not None else None
        )
        offers = _offers(evidence["offers"], at)
        usual = offers.pop(_text(evidence["primary"]).casefold())
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        return None

    def when(time: datetime) -> str:
        days = (time.date() - at.date()).days
        day = {0: "today", 1: "tomorrow", -1: "yesterday"}.get(
            days, time.strftime("%A")
        )
        fmt = "%I:%M:%S %p" if time.second else "%I:%M %p"
        clock = time.strftime(fmt).lstrip("0").replace(":00 ", " ")
        return f"{clock} {day}"

    def report(
        state, summary, reason, *, step=None, question=None, ids=(), window=None
    ):
        return {
            "state": state,
            "summary": summary,
            "reason": reason,
            "next_step": step,
            "question": question,
            "source_ids": [*usual.ids, *ids],
            "last_start": window.last.isoformat() if window else None,
            # The last start itself is still valid on the trial's seconds clock.
            "until": (
                window.last + timedelta(seconds=1) if window else need
            ).isoformat(),
        }

    name, cutoff = usual.provider, usual.cutoff
    if not usual.withdrawn and (not cutoff or not usual.completion):
        reason = (
            "The latest notices disagree. Check the timing and any pickup requirements."
            if len(usual.ids) > 1
            else "The latest notice doesn’t confirm both submission and completion times."
        )
        return report(
            "warning",
            f"Check {name}’s timing for {subject} before relying on it.",
            reason,
            step=f"Confirm the details with {name} before {target} at {when(need)}.",
        )

    available = max(at, ready or at)

    def assess(offer: _Offer) -> _Route | _Problem:
        provider, due = offer.provider, offer.cutoff
        if offer.withdrawn:
            return _Problem(
                f"{provider} withdrew its offer.",
                "The earlier terms no longer apply.",
            )
        if not due:
            detail = (
                "The latest notices disagree."
                if len(offer.ids) > 1
                else "The latest hours are unclear."
            )
            return _Problem(f"{provider}’s timing is unconfirmed.", detail)
        if due <= at:
            return _Problem(
                f"{provider}’s cutoff has passed.", f"The deadline was {when(due)}."
            )
        if offer.completion >= need and not offer.pickup_required:
            return _Problem(
                f"{provider} can’t guarantee completion in time.",
                f"The listed completion time is {when(offer.completion)}. You need {subject} by {when(need)}.",
            )
        submit = _window(available, due, _SUBMIT, busy)
        if not submit:
            issue = (
                f"{provider} moved its cutoff to {when(due)}."
                if offer.previous
                else f"{provider}’s cutoff at {when(due)} is too early."
            )
            if ready and ready > due:
                detail = f"You expect to be ready at {when(ready)}, after the cutoff."
            elif due - available < _SUBMIT:
                detail = f"A ten-minute submission would have to start by {when(due - _SUBMIT)}."
            else:
                detail = "Your calendar leaves less than ten minutes in a row to submit before the cutoff."
            return _Problem(issue, detail)

        margin = need - offer.completion
        if not offer.pickup_required:
            return _Route(submit, None, min(submit.slack, margin))
        minutes = offer.pickup_minutes
        if offer.completion >= need:
            return _Problem(
                f"{provider}’s pickup is too late.",
                f"Pickup starts at {when(offer.completion)}. You need {subject} by {when(need)}.",
            )
        if not minutes:
            return _Problem(
                f"{provider} requires pickup.",
                "The notice doesn’t say how long the round trip takes.",
                confirm_pickup=True,
            )
        opening = f"Pickup starts at {when(offer.completion)}."
        if minutes > margin // timedelta(minutes=1):
            return _Problem(
                f"{provider}’s pickup is too late.",
                f"{opening} The {minutes}-minute round trip would run past {target} at {when(need)}.",
            )
        pickup = _window(offer.completion, need, timedelta(minutes=minutes), busy)
        if pickup:
            return _Route(submit, pickup, min(submit.slack, pickup.slack))
        return _Problem(
            f"{provider}’s pickup won’t fit.",
            f"{opening} Your calendar leaves no {minutes}-minute opening before {target} at {when(need)}.",
        )

    choice = usual
    primary = assess(usual)
    current = isinstance(primary, _Route)
    if current:
        route = primary
        if usual.previous:
            issue = f"{name} moved its cutoff to {when(cutoff)}."
            reason = f"The previous cutoff was {when(usual.previous)}."
        elif ready is None and evidence.get("readiness_uncertain") is True:
            issue = f"{name}’s cutoff is {when(cutoff)}."
            reason = "It’s unclear when you’ll be ready."
        else:
            return None
    else:
        issue, reason = primary.issue, primary.detail
        alternatives = []
        uncertain = name if primary.confirm_pickup else None
        for option in sorted(offers.values(), key=lambda o: o.provider):
            fit = assess(option)
            if isinstance(fit, _Problem):
                if not uncertain and fit.confirm_pickup:
                    uncertain = option.provider
                if len(offers) == 1:
                    reason += f" {fit.issue} {fit.detail}"
                continue
            # Prefer slack on both sides. A late cutoff alone is not enough.
            alternatives.append(
                (fit.margin, fit.submit.last, option.provider, option, fit)
            )
        if not alternatives:
            step = f"Check directly whether you can get {subject} before {target}."
            if uncertain:
                step = f"Confirm how long the pickup round trip to {uncertain} takes. You need {subject} by {when(need)}."
            return report(
                "warning",
                f"{issue} I couldn’t verify a backup for {subject}.",
                reason,
                step=step,
                ids=sorted(key for offer in offers.values() for key in offer.ids),
            )
        _, _, _, choice, route = max(alternatives)

    slot = route.submit
    urgent = slot.last - at <= _SUBMIT
    ids = () if current else choice.ids
    starts_at_readiness = bool(
        ready
        and ready == slot.first
        and cutoff
        and ready > cutoff > at
        and usual.completion < need
    )
    if starts_at_readiness:
        reason = f"You expect to be ready after {name} stops taking submissions."
    if not current and choice.previous:
        reason += f" {choice.provider}’s previous cutoff was {when(choice.previous)}."
        if urgent or slot.last < choice.cutoff - _SUBMIT:
            reason += f" It now closes at {when(choice.cutoff)}."
    if route.pickup:
        trip = route.pickup.first
        back = trip + timedelta(minutes=choice.pickup_minutes)
        end = when(back)
        if back.date() == trip.date():
            end = end.rsplit(" ", 1)[0]
        reason += f" {choice.provider} lists pickup from {when(choice.completion)}."
        pickup_step = f" You’re free for the {choice.pickup_minutes}-minute round trip from {when(trip)} to {end}."
        if back == need:
            pickup_step += " That leaves no buffer."
    if ready is None:
        summary = f"{issue} You need {subject} by {when(need)}."
        if urgent:
            summary = (
                f"{issue} For {subject}, you’d need to start by {when(slot.last)}."
            )
        return report(
            "question",
            summary,
            f"{reason} The last open start for a ten-minute submission to {choice.provider} is {when(slot.last)}.",
            question="When will you be ready to submit?",
            ids=ids,
            window=slot,
        )

    opening = "now" if slot.first == at else "at " + when(slot.first)
    step = f"You have ten minutes free {opening} to submit to {choice.provider}."
    if starts_at_readiness:
        step = f"You’re free when you expect to be ready at {when(ready)}."
    if slot.last > slot.first:
        last = when(slot.last)
        if slot.last.date() == slot.first.date():
            last = last.rsplit(" ", 1)[0]
        step += (
            f" Start by {last} to leave ten minutes for submission."
            if starts_at_readiness
            else f" Your last open start is {last}."
        )
    elif starts_at_readiness:
        step += " That’s the last ten-minute opening before the cutoff."
    if route.pickup:
        step += pickup_step
    if current:
        summary = f"{issue} There’s still time for {subject}."
        if urgent:
            summary = f"{issue} Start by {when(slot.last)} for {subject}."
        return report(
            "warning",
            summary,
            f"{reason} You need {subject} before {target} at {when(need)}.",
            step=step,
            window=slot,
        )
    deadline = when(choice.cutoff)
    if cutoff and choice.cutoff.date() == cutoff.date() and when(cutoff) in issue:
        deadline = deadline.rsplit(" ", 1)[0]
    suggestion = f"Try {choice.provider} by {deadline} for {subject}."
    if urgent or slot.last < choice.cutoff - _SUBMIT:
        suggestion = f"For {subject}, start your request with {choice.provider} by {when(slot.last)}."
    if not route.pickup:
        suffix = f", before {target}" if target not in reason else ""
        method = "delivery" if choice.delivery else "completion"
        reason += (
            f" {choice.provider} lists {method} by {when(choice.completion)}{suffix}."
        )
    return report(
        "fallback",
        f"{issue} {suggestion}",
        reason,
        step=step,
        ids=ids,
        window=slot,
    )
