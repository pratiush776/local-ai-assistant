"""Verify a single local availability window using the requested list tools.

The normal read step handles scope, errors and screen snapshots. Only after it
succeeds do we compare full local rows, independent of the visible page size.
Event titles, invitation text and notes are not part of this calculation.
"""

import re
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, time

from assistant.tools import calendar, reminders, when
from assistant.tools.tool import Failure

_EVENTS = "list_events"
_REMINDERS = "list_reminders"
_FAILED = "I couldn't verify that time against the requested lists."


@dataclass(frozen=True)
class Check:
    start: datetime
    end: datetime
    sources: tuple[str, ...]

    @property
    def requests(self) -> list[dict]:
        return [
            {"name": name, "arguments": {"date": self.start.date().isoformat()}}
            for name in self.sources
        ]

    def answer(self, *, failed: bool) -> str:
        """Use complete rows, including carry-over events and excluding overdue tasks."""
        if failed:
            return _FAILED
        window = when.span_in_words(self.start, self.end)
        lines = []
        try:
            if _EVENTS in self.sources:
                events = calendar.overlapping_spans(self.start, self.end)
                spans = [
                    when.clock_span(begin, end)
                    if begin.date() == end.date()
                    else when.span_in_words(begin, end)
                    for begin, end in events[:3]
                ]
                if spans:
                    lines.append(_summary("calendar event", spans, len(events), window))
                else:
                    lines.append(f"No calendar events overlap {window}.")
            if _REMINDERS in self.sources:
                due = reminders.pending_times(
                    self.start.date(), self.start.time(), self.end.time()
                )
                times = [when.clock_time(at) for at in due[:3]]
                scope = "that window" if lines else window
                if len(due) == 1 and lines:
                    lines.append(f"You have a reminder at {times[0]}.")
                elif due:
                    lines.append(_summary("reminder", times, len(due), scope))
                else:
                    lines.append(f"No pending reminders are timed for {scope}.")
        except (sqlite3.Error, ValueError, TypeError):
            return _FAILED
        return " ".join(lines)


def _summary(noun: str, times: list[str], count: int, window: str) -> str:
    shown = ", ".join(times)
    if count > len(times):
        shown += f" and {count - len(times)} more"
    subject = f"a {noun}" if count == 1 else f"{count} {noun}s"
    return f"You have {subject} during {window} ({shown})."


# Remove only recognized parts of a standalone question. Leftover words,
# including other instructions, keep the message in ordinary conversation.
_ASK = re.compile(r"\b(?:am i|are we) (?:free|available|busy)\b")
_SOURCE = r"(?:my )?(?:calendar|reminders)"
_LISTS = re.compile(
    r"\b(?:(?:check|look(?:ing)? at|using|on|in|according to|with) )?(?:both )?"
    rf"{_SOURCE}(?: and {_SOURCE})?(?: in mind)?\b"
)
_DAY = re.compile(
    r"\b(?:(?:for|on) )?(today|tomorrow|\d{4}-\d{2}-\d{2}|"
    r"(?:(?:next|this) )?(?:mon|tues|wednes|thurs|fri|satur|sun)day)\b"
)
_PART = re.compile(r"\b(?:(?:in the|this) )?(morning|afternoon|evening)\b")
_AT = r"[0-9]{1,2}(?::[0-9]{2})?(?: ?[ap]m)?"
_RANGE = re.compile(
    rf"\b(?:(?:from|between) )?({_AT})(?: (?:to|and|until) | *[-–] *)({_AT})\b"
)


def _hours(first: str, last: str, part: str | None) -> tuple[time, time] | None:
    left, right = (value[-2:] if value.endswith("m") else "" for value in (first, last))
    if part:
        suffix = "am" if part == "morning" else "pm"
        if (left and left != suffix) or (right and right != suffix):
            return None
        left = right = suffix
    if left or right:
        if not first.endswith("m"):
            first += right
        if not last.endswith("m"):
            last += left
    elif not (first.startswith("0") or int(last.partition(":")[0]) > 12):
        return None  # 9 to 10 could be morning or evening
    try:
        a = time.fromisoformat(when.time_of_day(first))
        b = time.fromisoformat(when.time_of_day(last))
    except Failure:
        return None
    if (part == "afternoon" and b > time(18)) or (part == "evening" and a < time(17)):
        return None
    return (a, b) if a < b else None


def _date(day: str) -> date | None:
    try:
        return when.spoken_day(day)
    except (Failure, OverflowError):
        return None


def plan(text: str, *, available: set[str]) -> Check | str | None:
    """Plan a precise read, ask for a missing input or leave other tasks alone."""
    if len(text) > 300:
        return None
    words = text.casefold().replace("a.m.", "am").replace("p.m.", "pm")
    words = " ".join(re.sub(r"[.,?!;]", " ", words).split())
    words = words.removeprefix("please ").removesuffix(" please")
    words, asks = _ASK.subn(" ", words)
    if asks != 1:
        return None
    sources = _LISTS.search(words)
    days = _DAY.findall(words)
    parts = _PART.search(words)
    words = _DAY.sub(" ", _LISTS.sub(" ", words, count=1))
    words = _PART.sub(" ", words, count=1)
    window = _RANGE.search(words)
    if not window or _RANGE.sub(" ", words, count=1).strip():
        return None
    day = _date(days[0]) if len(days) == 1 else None
    if parts and parts[0].startswith("this "):
        today = _date("today")
        day = today if not days or day == today else None
    if not day:
        return "Which date should I check?"
    times = _hours(*window.groups(), parts[1] if parts else None)
    if not times:
        return "What start and end times should I check, including AM or PM?"
    wanted = []
    if not sources or "calendar" in sources[0]:
        wanted.append(_EVENTS)
    if not sources or "reminders" in sources[0]:
        wanted.append(_REMINDERS)
    if not available.issuperset(wanted):
        return "I don't have access to all the requested lists in this turn."
    first, last = times
    return Check(
        datetime.combine(day, first), datetime.combine(day, last), tuple(wanted)
    )
