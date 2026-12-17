"""Build a local preview from the caller's transaction, without changing anything.

Each plan rechecks just the local time range shown, including the end buffer.
Only timings enter the planner. Calendar and reminder text stays in its app.
"""

import hashlib
import json
import sqlite3
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta

from assistant.agent import day_schedule
from assistant.agent.day_types import Block as Slot
from assistant.agent.day_types import Fixed, Plan, Schedule, Task

from .contract import Block, Intent, Problem, Proposal

_MINUTE = timedelta(minutes=1)


def _at(hm: str) -> int:
    return 60 * int(hm[:2]) + int(hm[3:])


def _hm(at: int) -> str:
    return f"{at // 60:02d}:{at % 60:02d}"


def _local_stamp(text: str) -> datetime:
    stamp = datetime.fromisoformat(text)
    if (
        stamp.tzinfo is not None
        or len(text) < 16
        or text[10] not in " T"
        or text[13] != ":"
    ):
        raise ValueError
    return stamp


@dataclass(frozen=True)
class _Sources:
    spans: list[tuple[int, int]]
    due: list[str]
    key: str


def _sources(
    conn: sqlite3.Connection, day: date, lower: int = 0, upper: int = 1440
) -> _Sources:
    """Read local ISO times, including cross-midnight spans and duplicate rows."""
    midnight = datetime.combine(day, time.min)
    tomorrow = midnight + timedelta(days=1)
    # Select by date before parsing the times. SQLite datetime() would silently
    # omit malformed values and truncate fractional seconds at midnight.
    events = []
    try:
        for left, right in conn.execute(
            """SELECT start, end FROM events
               WHERE (start < :tomorrow AND end >= :day)
                  OR (end < :tomorrow AND start >= :day)
                  OR date(substr(start, 1, 10)) IS NULL
                  OR date(substr(end, 1, 10)) IS NULL""",
            {"day": day.isoformat(), "tomorrow": tomorrow.date().isoformat()},
        ):
            start, end = _local_stamp(left), _local_stamp(right)
            if end <= start:
                raise ValueError
            if start < tomorrow and end > midnight:
                events.append((max(start, midnight), min(end, tomorrow)))
    except (sqlite3.Error, ValueError, TypeError, OverflowError):
        raise Problem(
            "I couldn’t verify the local calendar. Check its event times and try again."
        ) from None

    due = []
    try:
        for (at,) in conn.execute(
            "SELECT time FROM reminders WHERE date = ? AND done = 0 "
            "AND time IS NOT NULL ORDER BY time",
            (day.isoformat(),),
        ):
            if time.fromisoformat(at).strftime("%H:%M") != at:
                raise ValueError
            due.append(at)
    except (sqlite3.Error, ValueError, TypeError):
        raise Problem(
            "I couldn’t verify the local reminders. Check their due times and try again."
        ) from None

    # Keep exact times for freshness, then round busy minutes outwards.
    events.sort()
    left, right = midnight + lower * _MINUTE, midnight + upper * _MINUTE
    events = [(a, b) for a, b in events if a < right and b > left]
    due = [t for t in due if lower <= _at(t) < upper]
    raw = json.dumps([day, events, due], default=str)
    spans = [
        ((a - midnight) // _MINUTE, -((midnight - b) // _MINUTE)) for a, b in events
    ]
    return _Sources(spans, due, hashlib.sha256(raw.encode()).hexdigest())


def source_key(
    conn: sqlite3.Connection, day: date, plan: Proposal | None = None
) -> str:
    """Compare each revision with its own window. Keep exact event times."""
    if plan:
        return _sources(conn, day, _at(plan.blocks[0].start), _at(plan.intent.end)).key
    return _sources(conn, day).key


def _fixed(intent: Intent, sources: _Sources) -> tuple[Fixed, ...]:
    fixed = [Fixed(_at(b.start), _at(b.end), b.label) for b in intent.fixed]
    # As in chat, match one exact calendar copy of a supplied commitment.
    # Two calendar entries or two supplied blocks still need clarification.
    given = {(b.start, b.end) for b in fixed}
    for span in sources.spans:
        if span in given:
            given.remove(span)
        else:
            fixed.append(Fixed(*span, "Calendar commitment"))
    return tuple(fixed)


def _work(result: Schedule) -> Slot | None:
    return next((b for b in result.blocks if b.kind == "work"), None)


def _reason(intent: Intent, work: Slot, remaining: int) -> str:
    reserves = []
    if intent.break_minutes:
        reserves.append(f"a {intent.break_minutes}-minute break")
    if intent.buffer_minutes:
        reserves.append(f"a {intent.buffer_minutes}-minute end buffer")
    protection = " with " + " and ".join(reserves) if reserves else ""
    if remaining:
        return (
            f"The longest opening fits {work.end - work.start} of {intent.minutes} minutes"
            f"{protection}. That leaves {remaining} min for later."
        )
    return (
        f"{_hm(work.start)} is the earliest start for {intent.minutes} min{protection}."
    )


def _backup(plan: Plan, work: Slot, intent: Intent) -> str:
    """Check a different slot, then a delayed start. Keep the same constraints."""
    for start in (work.end, work.start + 5):
        if start >= plan.end:
            continue
        alternative = day_schedule.schedule(replace(plan, start=start))
        if isinstance(alternative, Schedule) and (later := _work(alternative)):
            length = later.end - later.start
            text = f"If you miss the start, try {length} min at {_hm(later.start)}–{_hm(later.end)}."
            pause = next((b for b in alternative.blocks if b.kind == "break"), None)
            if pause:
                text += f" Take your break at {_hm(pause.start)}."
            if length < intent.minutes:
                text += f" Leave {intent.minutes - length} min for later."
            return text
    needed = intent.minutes + intent.break_minutes + intent.buffer_minutes
    return (
        f"If you miss this block, choose another window of at least {needed} min "
        f"for the full {intent.minutes}-minute session."
    )


def compose(
    conn: sqlite3.Connection, day: date, intent: Intent, *, now: int
) -> Proposal:
    """Prepare or recover one day. The original intent never implies progress."""
    start, end = max(now, _at(intent.start)), _at(intent.end)
    if start >= end:
        raise Problem("This window has ended. What later window should I use?")
    cutoff = end - intent.buffer_minutes
    if cutoff <= start:
        raise Problem(
            "The end buffer takes up the remaining time. What later end time could work?"
        )

    sources = _sources(conn, day, start, end)
    fixed = _fixed(intent, sources)
    if intent.buffer_minutes and any(b.end > cutoff and b.start < end for b in fixed):
        raise Problem(
            f"A fixed commitment overlaps the end buffer at {_hm(cutoff)}–{intent.end}. "
            "What end time would leave room for both?"
        )
    tasks = [Task(intent.outcome, intent.minutes, intent.minimum)]
    if intent.break_minutes:
        tasks.append(Task("Break", intent.break_minutes, kind="break"))
    plan = Plan(day, start, cutoff, tuple(tasks), fixed)
    result = day_schedule.schedule(plan)
    if isinstance(result, str):
        raise Problem(result)

    work = _work(result)
    if work is None:
        # Find a possible shorter option for the question only. Never return
        # it as a preview unless the person has approved that minimum.
        shorter = (replace(tasks[0], minimum=1), *tasks[1:])
        option = day_schedule.schedule(replace(plan, tasks=shorter))
        if isinstance(option, Schedule) and (slot := _work(option)):
            limit = slot.end - slot.start
            raise Problem(
                f"The longest opening is {limit} min at {_hm(slot.start)}–{_hm(slot.end)}. "
                f"Would a minimum of {limit} min work?"
            )
        raise Problem("There’s no room for a work block. What other window could work?")

    blocks = [
        Block(
            start=_hm(b.start),
            end=_hm(b.end),
            kind="open" if b.kind == "slack" else b.kind,
            label=b.label,
        )
        for b in result.blocks
    ]
    if intent.buffer_minutes:
        blocks.append(
            Block(start=_hm(cutoff), end=intent.end, kind="buffer", label="End buffer")
        )
    remaining = intent.minutes - (work.end - work.start)
    return Proposal(
        intent=intent,
        blocks=blocks,
        due=sources.due,
        remaining=remaining,
        reason=_reason(intent, work, remaining),
        backup=_backup(plan, work, intent),
        source_key=sources.key,
    )
