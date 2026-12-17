"""Ground a one-day proposal against the sources the turn actually read.

Only local spans and reminder times enter the calculation. Titles, bodies,
invitation text and generated timings are never inputs to the planner.
"""

import re
import sqlite3
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta

from assistant import clock
from assistant.conversations.record import Entry
from assistant.tools import calendar, reminders, when
from assistant.tools.tool import Failure

from . import chat_intent, day_coach, day_request, day_schedule, minute_budget
from .day_types import Fixed, Plan, Schedule

NOTE = "day_question"

_SOURCES = ("list_events", "list_reminders")
_NO_LOOKUP = re.compile(
    r"\b(?:(?:don't|do not|never|without|no) (?:(?:check|consult|read|use|access|look at)(?:ing)? )?"
    r"(?:the |my |any )?(?:calendar|reminders?|tools?)|(?:use |from )?(?:only|just) (?:this chat|what i (?:said|gave you)))\b"
)
_NO_TIP = re.compile(
    r"\b(?:no (?:more |other )?(?:advice|coaching|suggestions|tips)|"
    r"(?:times|timetable|schedule) only|(?:just|only) (?:the )?(?:times|timetable|schedule))\b"
)
FAILED = "I couldn’t verify the calendar and reminders. Should I plan just from the times you gave me?"


def _recent(entries: Sequence[Entry], current_turn: str) -> tuple[str, ...]:
    """Only this thread's recent, uncompressed user turns from this local day."""
    previous = []
    real_day = date.today()
    for entry in reversed(entries):
        if entry.thread_id != entries[-1].thread_id or entry.turn_id == current_turn:
            continue
        if entry.kind == "note" and entry.payload["what"] == "summary":
            break
        if entry.kind != "user":
            continue
        try:
            stamp = datetime.fromisoformat(entry.created_at)
            if stamp.tzinfo is None or stamp.astimezone().date() != real_day:
                break
        except (ValueError, TypeError, OverflowError, OSError):
            break
        previous.append(entry.payload["text"])
        if len(previous) == 6:
            break
    return tuple(reversed(previous))


def _minute(at: datetime, midnight: datetime, *, up: bool = False) -> int:
    # Round outwards. A busy interval that lasts a fraction of a minute still
    # needs that minute. Clip carry-over events to the day.
    seconds = (at - midnight).total_seconds()
    value = -(-seconds // 60) if up else seconds // 60
    return max(0, min(int(value), 1440))


def _check(plan: Plan) -> tuple[Plan, tuple[time, ...]]:
    midnight = datetime.combine(plan.day, time.min)
    start = midnight + timedelta(minutes=plan.start)
    end = midnight + timedelta(minutes=plan.end)
    events = calendar.overlapping_spans(start, end)
    due = reminders.pending_times(
        plan.day, start.time(), end.time() if plan.end != 1440 else time.max
    )
    fixed = list(plan.fixed)
    given = {(item.start, item.end) for item in fixed}
    for left, right in events:
        if right <= left:
            raise ValueError("Invalid stored event")
        pair = (_minute(left, midnight), _minute(right, midnight, up=True))
        # A commitment in both the question and the calendar consumes its
        # interval once. A second calendar row still raises a conflict.
        if pair in given:
            given.remove(pair)
        else:
            fixed.append(Fixed(*pair, "Calendar commitment"))
    return replace(plan, fixed=tuple(fixed)), tuple(due)


def _span(day: date, start: int, end: int) -> str:
    midnight = datetime.combine(day, time.min)
    return when.clock_span(
        midnight + timedelta(minutes=start), midnight + timedelta(minutes=end)
    )


@dataclass(frozen=True)
class Proposal:
    plan: Plan
    schedule: Schedule
    checked: bool
    due: tuple[time, ...]
    activity: str

    def shorter(self) -> int:
        """Only offer a specific revision when there is one possible target."""
        if len(self.schedule.deferred) != 1 or any(
            b.kind == "work" for b in self.schedule.blocks
        ):
            return 0
        return max(
            (b.end - b.start for b in self.schedule.blocks if b.kind == "slack"),
            default=0,
        )

    def answer(self, candidate: str | None = None) -> str:
        goal = self.plan.goal
        title = "Proposed plan" + (f" · {goal}" if goal else "")
        lines = [title]
        if not self.checked:
            lines.append(
                "Using only the times you gave me. Calendar and reminders unchecked."
            )
        if self.schedule.deferred:
            deferred = ", ".join(
                f"{t.label} ({t.minutes} min)" for t in self.schedule.deferred
            )
            lines.append(f"To stay within the time available, defer {deferred}.")
        if self.due:
            times = ", ".join(when.clock_time(t) for t in self.due)
            lines.append(f"Reminder times · {times}. No duration assumed.")
        lines.append("")
        for block in self.schedule.blocks:
            span = _span(self.plan.day, block.start, block.end)
            label = block.label[:1].upper() + block.label[1:]
            fixed = " · fixed" if block.kind == "fixed" else ""
            lines.append(f"- {span} · {label} ({block.end - block.start} min){fixed}")
        if self.activity:
            action = day_coach.first_step(self.activity, goal, candidate)
            if action:
                lines.extend(["", f"First step · {action}"])
        if self.plan.notes:
            lines.extend(["", " ".join(self.plan.notes)])
        # A non-flexible task is never silently shortened. If all work is
        # deferred, make the actual alternative clear without choosing it.
        if longest := self.shorter():
            lines.extend(
                ["", f"Would a shorter session in the {longest}-minute opening work?"]
            )
        return "\n".join(lines)


@dataclass(frozen=True)
class Check:
    plan: Plan
    read: bool
    coach: bool

    @property
    def requests(self) -> list[dict]:
        if not self.read:
            return []
        return [
            {"name": name, "arguments": {"date": self.plan.day.isoformat()}}
            for name in _SOURCES
        ]

    def resolve(self, *, failed: bool) -> Proposal | str:
        if failed:
            return FAILED
        plan, due = self.plan, ()
        if self.read:
            try:
                plan, due = _check(plan)
            except (Failure, ValueError, TypeError, OverflowError, sqlite3.Error):
                return FAILED
        schedule = day_schedule.schedule(plan)
        if isinstance(schedule, str):
            return schedule
        first = next((b.label for b in schedule.blocks if b.kind == "work"), "")
        return Proposal(plan, schedule, self.read, due, first if self.coach else "")


# Only a private question marker, never an assistant's prose, can turn a
# short reply into another read-only proposal. No prior tool grants carry over.
_YES = re.compile(
    r"(?:yes|sure|ok(?:ay)?|that works)(?:,? (?:please|a shorter (?:block|session) works|that works))?[.!]?"
)
_NO = re.compile(r"(?:no|skip it|never mind|cancel)(?:,? thanks)?[.!]?")
_ACTIVITY = re.compile(
    r"(?:(?:my |the )?[\w-]+(?: [\w-]+){0,2}|(?:i need )?\d{1,3} minutes? (?:for|on|of|to) [\w -]{1,54})[.!]?"
)
_WINDOW = re.compile(
    r"(?:i(?:'m free| have| can work) )?(?:until|from|to) (?:\d|noon)|(?:i have )?\d{1,3} minutes?\b"
)


def _pending(rows: Sequence[Entry], current: str) -> dict | None:
    last = next(
        (
            e.turn_id
            for e in reversed(rows)
            if e.kind == "user"
            and e.turn_id != current
            and e.thread_id == rows[-1].thread_id
        ),
        None,
    )
    if not last:
        return None
    prior = [e for e in rows if e.turn_id == last and e.thread_id == rows[-1].thread_id]
    if not any(e.kind == "assistant" and e.payload.get("text") for e in prior):
        return None
    return next(
        (
            e.payload["data"]
            for e in prior
            if e.kind == "note" and e.payload["what"] == NOTE
        ),
        None,
    )


def _time_reply(words: str, now: datetime) -> str | None:
    if not _WINDOW.match(words):
        return None
    budget = re.match(
        r"(?:i have )?(\d{1,3}) minutes?(?: (?:left|available))?(?=[.,! ]|$)", words
    )
    if budget:
        end = now.hour * 60 + now.minute + int(budget[1])
        if not int(budget[1]) or end >= 1440:
            return None
        h, m = divmod(end, 60)
        words = f"until {h:02d}:{m:02d}" + words[budget.end() :]
    words = re.sub(r"^i(?:'m free| have| can work) ", "", words)
    return "Plan my day " + re.sub(r"^to ", "until ", words)


def prepare(
    text: str,
    *,
    entries: Callable[[], Sequence[Entry]],
    current_turn: str,
    available: set[str],
    note: Callable[[str, dict], Entry],
) -> Check | str | None:
    words = " ".join(text.casefold().replace("’", "'").split())
    direct = day_request.relevant(text)
    if not direct and not (
        _YES.fullmatch(words)
        or day_request.END_REPLY.fullmatch(words)
        or _NO.fullmatch(words)
        or _WINDOW.match(words)
        or _ACTIVITY.fullmatch(words)
        or "hour" in words
        or "minutes" in words
    ):
        return None
    rows = entries()
    previous = _recent(rows, current_turn)
    now = clock.local_now()
    read = set(_SOURCES) <= available and not _NO_LOOKUP.search(words)
    coach = not _NO_TIP.search(words) and not any(
        chat_intent.decline(s) for s in previous
    )
    limit = 0
    if not direct:
        marker = _pending(rows, current_turn)
        if not previous or not marker or marker.get("day") != now.date().isoformat():
            return None
        if _NO.fullmatch(words):
            return "Okay, I’ll leave it there."
        read = read and marker.get("read") is True
        coach = coach and marker.get("coach") is True
        if marker["kind"] == "end":
            text = day_request.add_end(previous[-1], words)
            if not text:
                return None
            previous = previous[:-1]
        elif marker["kind"] == "window":
            text = _time_reply(minute_budget.normalize_durations(words), now)
            if not text:
                return None
        elif marker["kind"] == "activity" and _ACTIVITY.fullmatch(words):
            if _YES.fullmatch(words) or re.match(
                r"(?:what|tell|how|please|open|remind|add|send|show|set|create|delete|move|thanks|thank|stop|hello|hi)\b",
                words,
            ):
                return None
            start, end = marker["window"]

            def hm(at: int) -> str:
                return f"{at // 60:02d}:{at % 60:02d}"

            task = words if "minute" in words else f"Focus on {words}"
            text = f"Plan my day from {hm(start)} to {hm(end)}. {task}"
        elif marker["kind"] == "offline" and _YES.fullmatch(words):
            read = False
            text = previous[-1]
            previous = previous[:-1]
        elif marker["kind"] == "shorter" and _YES.fullmatch(words):
            text = previous[-1]
            limit = marker["minutes"]
            previous = previous[:-1]
        else:
            return None

    plan = day_request.parse(text, now=now, previous=previous)
    if not isinstance(plan, Plan):
        if plan in (day_request.TIME_LEFT, day_request.END_NEEDED):
            note(
                NOTE,
                {
                    "kind": "window" if plan == day_request.TIME_LEFT else "end",
                    "day": now.date().isoformat(),
                    "read": read,
                    "coach": coach,
                },
            )
        if plan == day_request.TASK_QUESTION and (
            window := day_request.reply_window(text, now)
        ):
            note(
                NOTE,
                {
                    "kind": "activity",
                    "window": list(window),
                    "day": now.date().isoformat(),
                    "read": read,
                    "coach": coach,
                },
            )
        if limit and not plan:
            return "Which activity should I fit into the shorter window?"
        return plan
    if limit:
        work = [t for t in plan.tasks if t.kind == "work"]
        if len(work) != 1 or not 0 < limit < work[0].minutes:
            return "Which activity should I shorten?"
        plan = replace(
            plan,
            tasks=tuple(
                replace(t, minutes=limit, minimum=None) if t.kind == "work" else t
                for t in plan.tasks
            ),
        )
    if plan.day != now.date() or not (0 <= plan.start < plan.end <= 1440):
        return "Which start and finish times should I use for today?"
    if isinstance(error := day_schedule.schedule(plan), str):
        return error
    return Check(plan, read, coach)
