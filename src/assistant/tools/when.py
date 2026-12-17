"""Days and times of day, as a tool reads them from a request and writes them in a result.

One reading and one wording for every tool that takes a date or a time, so the model meets
the same form everywhere: a day is 'YYYY-MM-DD'; a time of day is 'HH:MM' on the 24-hour
clock, in the computer's local time. The model reads and types times in that form
(`label`, `span`: '2024-05-16 (Thursday) at 17:00'). The user reads them the way the
Mac's clock writes them (`clock.style`; `in_words`, `span_in_words`: 'Thursday,
December 10 at 4:00 PM').
"""

import re
from datetime import date, datetime, time, timedelta

from assistant import clock
from assistant.tools.tool import Failure

_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
_TIME = re.compile(r"(\d{1,2}):(\d{2})")
_TWELVE_HOUR = re.compile(r"(\d{1,2})(?::(\d{2}))? ?([ap])\.? ?m\.?", re.IGNORECASE)


def day(value: object) -> date:
    """The day `value` names. Anything but a real day written 'YYYY-MM-DD' is a
    `Failure` that says so, with today as the example."""
    text = str(value).strip()
    if _DAY.fullmatch(text):
        try:
            return date.fromisoformat(text)
        except ValueError:
            pass  # the right form, no such day: 2024-02-30
    raise Failure(
        f"{text!r} is not a date. Give it as YYYY-MM-DD, for example {clock.today()}."
    )


WEEKDAYS = (
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
    "sunday",
)


def spoken_day(word: str) -> date:
    """Resolve one explicit day for a local read or a dated preview only.

    An unqualified weekday means its nearest occurrence in the next six days.
    A repeat of today's name or a qualifier like "next" needs a date. Keep
    tool arguments strict ISO, including those produced by a model.
    """
    today = day(clock.today())
    word = word.casefold()
    if word in ("today", "tomorrow"):
        return today + timedelta(days=word == "tomorrow")
    if word in WEEKDAYS:
        ahead = (WEEKDAYS.index(word) - today.weekday()) % 7
        if ahead:
            return today + timedelta(days=ahead)
    return day(word)


def time_of_day(value: object) -> str:
    """`value` as 'HH:MM' on the 24-hour clock. '9:05' is read as 09:05, '5 PM' and
    '5:00 p.m.' as 17:00, '12:30 AM' as 00:30; a bare '5:00' is 05:00. Anything else is
    a `Failure` that says so."""
    text = str(value).strip()
    read = _TIME.fullmatch(text)
    if read and int(read[1]) < 24 and int(read[2]) < 60:
        return f"{int(read[1]):02d}:{read[2]}"
    read = _TWELVE_HOUR.fullmatch(text)
    if read and 1 <= int(read[1]) <= 12 and int(read[2] or 0) < 60:
        hour = int(read[1]) % 12 + (12 if read[3].lower() == "p" else 0)
        return f"{hour:02d}:{read[2] or '00'}"
    raise Failure(
        f"{text!r} is not a time. Give it as HH:MM on the 24-hour clock, for example 17:00."
    )


def clock_time(at: time | datetime) -> str:
    """A time of day as the clock writes it: '4:00 PM' (noon is 12:00 PM, midnight
    12:00 AM), or '16:00' on a 24-hour clock."""
    if not clock.style().twelve_hour:
        return f"{at:%H:%M}"
    return f"{at.hour % 12 or 12}:{at:%M} {'PM' if at.hour >= 12 else 'AM'}"


def clock_span(start: time | datetime, end: time | datetime) -> str:
    """Two times of day as the clock writes them: '12:30–1:30 PM' with one AM/PM when
    both share it, '11:30 AM–12:30 PM' when not; '12:30–13:30' on a 24-hour clock."""
    first, last = clock_time(start), clock_time(end)
    if clock.style().twelve_hour and first[-2:] == last[-2:]:
        first = first[:-3]
    return f"{first}–{last}"


def _stored(at: str) -> str:
    """A time as stored ('HH:MM') as the clock writes it."""
    return clock_time(time.fromisoformat(at))


def label(day: date, at: str | None = None) -> str:
    """'2024-05-16 (Thursday)', with ' at 17:00' when there is a time of day."""
    # %A is English: nothing in the app sets a locale
    text = f"{day.isoformat()} ({day:%A})"
    return f"{text} at {at}" if at else text


def span(start: datetime, end: datetime) -> str:
    """'2024-05-18 (Saturday) 09:00–10:00'. An end on a later day is written out with
    its own day."""
    if start.date() == end.date():
        return f"{label(start.date())} {start:%H:%M}–{end:%H:%M}"
    return (
        f"{label(start.date(), f'{start:%H:%M}')} – {label(end.date(), f'{end:%H:%M}')}"
    )


def month_day(day: date) -> str:
    """'December 10', with the year after it when it is not this year (the app's
    clock): 'December 10, 2027'. Day first on a clock that writes it so: '10 December
    2027'."""
    other_year = day.year != date.fromisoformat(clock.today()).year
    # %B is English: no locale is set
    if clock.style().month_first:
        text = f"{day:%B} {day.day}"
        return f"{text}, {day.year}" if other_year else text
    text = f"{day.day} {day:%B}"
    return f"{text} {day.year}" if other_year else text


def _day_in_words(day: date) -> str:
    """'Thursday, December 10', with the year after it when it is not this year (the
    app's clock): 'Thursday, December 10, 2027'. Day first on a clock that writes it
    so: 'Thursday 10 December 2027'."""
    # %A is English: no locale is set
    if clock.style().month_first:
        return f"{day:%A}, {month_day(day)}"
    return f"{day:%A} {month_day(day)}"


def in_words(day: date, at: str | None = None) -> str:
    """A day as the user reads it: 'Monday, December 7', with ' at 4:00 PM' when there
    is a time of day (`at`, as stored)."""
    text = _day_in_words(day)
    return f"{text} at {_stored(at)}" if at else text


def span_in_words(start: datetime, end: datetime) -> str:
    """'Tuesday, December 8, 12:30–1:30 PM'. An end on a later day is written out with
    its own day: 'Tuesday, December 8 at 11:00 PM – Wednesday, December 9 at 1:00 AM'."""
    if start.date() == end.date():
        return f"{_day_in_words(start.date())}, {clock_span(start, end)}"
    return (
        f"{in_words(start.date(), f'{start:%H:%M}')} – "
        f"{in_words(end.date(), f'{end:%H:%M}')}"
    )
