"""`day`: what is on one day, or on several, for a question about the person's time.

In a chat it shows Calendar's list of those days on the screen, the events and the
reminders, as `list_events` does, and gives the model plain lines: the events, the
reminders not done, the plan they accepted in Today and the free time between them;
today also the idea Today suggests for now (`today.chat_context.suggestion`). Each line
carries who is invited and the note (`app_view.under`). Several days have a line per
item and no free time.

An invitation's words are others' text, as in `list_events`, and so may be what comes
from Today: a result with either is marked (`ToolResult.outside_text`).
"""

import datetime as dt
import itertools
import logging
import sqlite3
from dataclasses import dataclass
from datetime import date as Day
from pathlib import Path

from assistant import app_view, calendar_view, clock, reminders_view, volatile
from assistant.tools import calendar, store, when
from assistant.tools.tool import Tool, ToolResult, not_shown, turn

log = logging.getLogger(__name__)

NAME = "day"
SHOWN = 25  # lines of several days, at most
IT_IS = "It is {time} now."  # first of today: nothing else tells the model the time


@dataclass(frozen=True)
class _Entry:
    """One line of a day: the moment it is sorted by, its text, whether it is others'
    text, and, for what takes time, from when to when."""

    at: dt.datetime
    text: str
    others: bool = False
    busy: tuple[dt.datetime, dt.datetime] | None = None


def _now() -> dt.datetime:
    return clock.local_now().replace(tzinfo=None, second=0, microsecond=0)


def _midnight(day: Day) -> dt.datetime:
    return dt.datetime.combine(day, dt.time())


def _asked(date: str | None, until: str | None) -> tuple[Day, Day]:
    """The first and the last day asked for: today when no day is given."""
    today = clock.today()
    first, last = date or today, until or date or today
    return calendar.days(first, last)


def _hours(start: dt.datetime, end: dt.datetime) -> str:
    """'10:00 to 11:00 AM'; an end on a later day is written with its day."""
    if start.date() == end.date():
        return when.clock_span(start, end).replace("–", " to ")
    return f"{when.clock_time(start)} to {when.in_words(end.date(), f'{end:%H:%M}')}"


def _events(first: Day, last: Day) -> list[_Entry]:
    """The events that start on those days, or still run into the first."""
    now = _now()
    start, end = _midnight(first), _midnight(last + dt.timedelta(days=1))
    found = []
    for row in calendar_view.between(start, end):
        begins = dt.datetime.fromisoformat(row["start"])
        ends = dt.datetime.fromisoformat(row["end"])
        what = ", ".join(filter(None, (row["title"], row["location"])))
        if row["organizer"]:
            invited = calendar_view.INVITED_BY.format(organizer=row["organizer"])
            what += f", {invited}"
        what = app_view.one_line(what)
        over = " (over)" if ends <= now and begins < now else ""
        found.append(
            _Entry(
                max(begins, start),
                f"{_hours(begins, ends)}  {what}{over}{calendar_view.under(row)}",
                calendar_view.written_by_others(row),
                (begins, ends),
            )
        )
    return found


def _reminders(first: Day, last: Day) -> list[_Entry]:
    """The reminders not done of those days, and, with today, the overdue ones."""
    now = _now()
    found = []
    for row in reminders_view.due(first, last, overdue=first == now.date()):
        day = Day.fromisoformat(row["date"])
        at = dt.time.fromisoformat(row["time"]) if row["time"] else None
        said = when.clock_time(at) if at else calendar_view.ANY_TIME
        if day < first:
            said = f"Overdue since {when.in_words(day)}"
        note = reminders_view.under(row)
        found.append(
            _Entry(
                dt.datetime.combine(
                    max(day, first), at if at and day >= first else dt.time()
                ),
                f"{said}  {row['text']} (reminder){note}",
            )
        )
    return found


def _today_plan(day: Day) -> list[_Entry]:
    """The blocks of the plan they accepted for `day` (today's or tomorrow's), without
    the calendar's own events; none when it is stale or they finished it."""
    from assistant.today import live, service
    from assistant.today.contract import Problem

    if store.in_memory():
        return []
    offset = (day - _now().date()).days
    if offset not in (0, 1):
        return []
    try:
        view = service.access(Path(store.DB_PATH), offset=offset, existing_only=True)
        if view is None or str(view.date) != day.isoformat():
            return []
        spans = [
            (row["start"], row["end"])
            for row in calendar_view.between(
                _midnight(day), _midnight(day + dt.timedelta(days=1))
            )
        ]
        planned = list(live.planned_entries(view, spans))
    except (Problem, sqlite3.Error) as exc:
        log.warning("the plan of a day could not be read: %s", type(exc).__name__)
        return []
    found = []
    for block in planned:
        start, end = (dt.datetime.fromisoformat(at) for at in (block.start, block.end))
        over = " (over)" if end <= _now() else ""
        step = f"\n   first step: {app_view.short(block.note)}" if block.note else ""
        label = block.title.removeprefix(live.PLAN)
        text = f"{_hours(start, end)}  {label} (their plan){over}{step}"
        found.append(_Entry(start, text, True, (start, end)))
    return found


def _idea(day: Day) -> str | None:
    """The idea Today suggests for now, with its reason, as one line. It is drawn from
    their notes and talks: none in a private chat without their Knowledge."""
    from assistant.today import chat_context

    privacy = volatile.current.get()
    closed = privacy is not None and not privacy.knowledge
    if closed or store.in_memory() or day != _now().date():
        return None
    idea = chat_context.suggestion(Path(store.DB_PATH), day)
    if idea is None:
        return None
    return (
        f"Today suggests for now: {idea['activity']} ({idea['minutes']} minutes). "
        f"Why: {idea['why']}"
    )


def _free(day: Day, busy: list[tuple[dt.datetime, dt.datetime]]) -> str:
    """The free time of `day` between what takes time; of today, from now on."""
    start, end = _midnight(day), _midnight(day + dt.timedelta(days=1))
    now = _now()
    today = day == now.date()
    cursor = max(start, now) if today else start
    first, gaps = cursor, []
    for begins, ends in sorted(busy):
        if begins > cursor:
            gaps.append((cursor, min(begins, end)))
        cursor = max(cursor, ends)
    if cursor < end:
        gaps.append((cursor, end))
    if gaps == [(first, end)]:
        return "Free: the rest of the day." if today else "Free: all day."
    said = []
    for begins, ends in gaps:
        if ends == end:
            said.append(f"after {when.clock_time(begins)}")
        elif begins == first:
            until = when.clock_time(ends)
            said.append(f"now until {until}" if today else f"before {until}")
        else:
            said.append(f"{when.clock_time(begins)} to {when.clock_time(ends)}")
    return f"Free: {', '.join(said)}." if said else "Free: nothing."


def _now_and_next(entries: list[_Entry]) -> list[str]:
    """The lines of today, where what runs now and what comes next say so, and how far
    away the next is: the model is not left to work a time out."""
    now, lines, told = _now(), [], False
    for entry in entries:
        mark = ""
        if entry.busy and entry.busy[0] <= now < entry.busy[1]:
            mark = f" (now, until {when.clock_time(entry.busy[1])})"
        elif not told and entry.at > now:
            mark, told = f" (next, {when.from_now(now, entry.at)})", True
        first, *under = entry.text.split("\n", 1)
        lines.append("\n".join([first + mark, *under]))
    return lines


def _one_day(day: Day) -> tuple[str, bool]:
    """The lines of one day, and whether they hold others' text."""
    entries = [*_events(day, day), *_reminders(day, day), *_today_plan(day)]
    entries.sort(key=lambda entry: entry.at)
    today = day == _now().date()
    said = _now_and_next(entries) if today else [entry.text for entry in entries]
    lines = [f"{when.in_words(day)}:", *said]
    if not entries:
        lines = [f"{when.in_words(day)}: nothing on it."]
    if today:
        lines.insert(0, IT_IS.format(time=when.clock_time(_now())))
    lines.append(_free(day, [entry.busy for entry in entries if entry.busy]))
    idea = _idea(day)
    if idea is not None:
        lines.append(idea)
    return "\n".join(lines), idea is not None or any(e.others for e in entries)


def _several(first: Day, last: Day) -> tuple[str, bool]:
    """The lines of several days in their order, at most `SHOWN` items. Empty days say
    so in their place, those in a row in one line: listed at the end, the model took
    whole stretches with something in them to be free."""
    entries = [*_events(first, last), *_reminders(first, last)]
    entries.sort(key=lambda entry: entry.at)
    shown = entries[:SHOWN]
    days: dict[Day, list[str]] = {}
    for entry in shown:
        days.setdefault(entry.at.date(), []).append(entry.text)
    full = {entry.at.date() for entry in entries}
    every = (first + dt.timedelta(days=n) for n in range((last - first).days + 1))
    parts = []
    for has_some, together in itertools.groupby(every, key=full.__contains__):
        run = list(together)
        if has_some:
            parts += [
                "\n".join([f"{when.in_words(day)}:", *days[day]])
                for day in run
                if day in days
            ]
        else:
            ends = dict.fromkeys(when.in_words(day) for day in (run[0], run[-1]))
            parts.append(f"{' to '.join(ends)}: nothing.")
    if len(entries) > SHOWN:
        parts.append(not_shown(len(entries) - SHOWN, "ask about fewer days"))
    return "\n\n".join(parts), any(entry.others for entry in shown)


def _day(date: str | None = None, until: str | None = None) -> ToolResult:
    """What is on the days asked for; in a chat, Calendar's list of them is shown too."""
    first, last = _asked(date, until)
    text, others = _one_day(first) if first == last else _several(first, last)
    data = None
    if turn() is not None:
        until = None if first == last else last.isoformat()
        data = calendar_view.receipt(first.isoformat(), until, none="").data
    return ToolResult(text, data=data, outside_text=others)


def _check(date: str | None = None, until: str | None = None) -> None:
    _asked(date, until)


day = Tool(
    name=NAME,
    description="What is on the user's day, or on several days: events, reminders, "
    "the plan and the free time.",
    parameters={
        "type": "object",
        "properties": {
            "date": {
                "type": "string",
                "description": "'YYYY-MM-DD'. Today if omitted.",
            },
            "until": {"type": "string", "description": "Last day of a range."},
        },
        "required": [],
    },
    run=_day,
    check=_check,
    asks=False,
)
