"""Days and times of day, as a tool reads them from a request and writes them in a result.

One reading and one wording for every tool that takes a date or a time, so the model meets
the same form everywhere: a day is 'YYYY-MM-DD'; a time of day is 'HH:MM' on the 24-hour
clock, in the computer's local time. The model reads and types times in that form
(`label`, `span`: '2024-05-16 (Thursday) at 17:00'). It gives the weekday with a day
too: it knows the one the user said and counts the date wrong now and then, and `day`
refuses the two when they do not belong together. A day it asked about it reads by the
name people give it (`named`: 'the day after tomorrow'). The user reads them the way the
Mac's clock writes them (`clock.style`; `in_words`, `span_in_words`: 'Thursday,
December 10 at 4:00 PM'), and hears them the way people say them (`spoken`,
`span_spoken`: 'tomorrow at 4 PM').
"""

import re
from datetime import date, datetime, time, timedelta

from assistant import clock
from assistant.tools.tool import Failure

_WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
_DAY = re.compile(
    rf"(\d{{4}}-\d{{2}}-\d{{2}})(?:,? \(?({'|'.join(_WEEKDAYS)})[a-z]*\.?\)?)?",
    re.IGNORECASE,
)
_TIME = re.compile(r"(\d{1,2}):(\d{2})")
_TWELVE_HOUR = re.compile(r"(\d{1,2})(?::(\d{2}))? ?([ap])\.? ?m\.?", re.IGNORECASE)


def day(value: object) -> date:
    """The day `value` names, 'YYYY-MM-DD', alone or with its weekday: '2024-05-16
    (Thursday)'. Anything but a real day written so is a `Failure` that says so, with
    today as the example. So is a weekday that is not that day's: the `Failure` gives
    the days with that weekday before and after it."""
    text = str(value).strip()
    read = _DAY.fullmatch(text)
    try:
        found = date.fromisoformat(read[1]) if read else None
    except ValueError:
        found = None  # the right form, no such day: 2024-02-30
    if found is None:
        today = date.fromisoformat(clock.today())
        raise Failure(
            f"{text!r} is not a date. Give it as YYYY-MM-DD (Weekday), for example "
            f"{label(today)}."
        )
    if read[2] is None:
        return found
    named = _WEEKDAYS.index(read[2].lower())
    after = found + timedelta(days=(named - found.weekday()) % 7)
    if after == found:
        return found
    # %A is English: nothing in the app sets a locale
    raise Failure(
        f"{found} is a {found:%A}, not a {after:%A}. The {after:%A} before it is "
        f"{after - timedelta(days=7)}, the one after it {after}."
    )


def time_of_day(value: object) -> str:
    """`value` as 'HH:MM' on the 24-hour clock. '9:05' is read as 09:05, '5 PM' and
    '5:00 p.m.' as 17:00, '12:30 AM' as 00:30, 'noon' as 12:00; a bare '5:00' is 05:00.
    Anything else is a `Failure` that says so."""
    text = str(value).strip()
    if text.lower() == "noon":
        return "12:00"
    read = _TIME.fullmatch(text)
    if read and int(read[1]) < 24 and int(read[2]) < 60:
        return f"{int(read[1]):02d}:{read[2]}"
    read = _TWELVE_HOUR.fullmatch(text)
    if read and 1 <= int(read[1]) <= 12 and int(read[2] or 0) < 60:
        hour = int(read[1]) % 12 + (12 if read[3].lower() == "p" else 0)
        return f"{hour:02d}:{read[2] or '00'}"
    raise Failure(f"{text!r} is not a time. Give it like '10 PM' or '17:00'.")


def over(day: date, at: str | None = None) -> str | None:
    """Why nothing ahead can be on `day`, at the time of day `at` (as stored) when there
    is one: that has passed on the app's clock ('Monday, December 21 at 4:00 PM has
    passed: it is Monday, December 21 at 9:05 PM now.'). None when it has not; a day has
    not while it lasts, nor has a minute."""
    now = clock.local_now()
    if (day, at or "24:00") >= (now.date(), f"{now:%H:%M}"):
        return None
    return (
        f"{in_words(day, at)} has passed: "
        f"it is {in_words(now.date(), f'{now:%H:%M}')} now."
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


def from_now(now: datetime, at: datetime) -> str:
    """How far away the later moment `at` is, as one says it: 'in 25 minutes', 'in
    about an hour and a half', 'in about 4 hours'."""
    minutes = round((at - now).total_seconds() / 60)
    if minutes < 53:
        return "in a minute" if minutes <= 1 else f"in {minutes} minutes"
    step = 15 if minutes < 173 else 30
    hours, rest = divmod(round(minutes / step) * step, 60)
    part = {0: "", 15: " and a quarter", 30: " and a half", 45: " and three quarters"}
    if hours == 1:
        return f"in about an hour{part[rest]}"
    return f"in about {hours}{part[rest]} hours"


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


# A day this many days from today, as people name it.
_NEAR = {
    -1: "yesterday",
    0: "today",
    1: "tomorrow",
    2: "the day after tomorrow",
}


def named(day: date) -> str:
    """A day as people name it on the day the app's clock shows, its weekday and its date
    with it: 'the day after tomorrow, Wednesday, December 23', 'Saturday, December 26',
    'Tuesday next week, December 29'. For the model to say on: how far off a day is it
    gets wrong when it has only the two dates."""
    today = date.fromisoformat(clock.today())
    ahead = (day - today).days
    if ahead in _NEAR:
        return f"{_NEAR[ahead]}, {_day_in_words(day)}"
    next_monday = today + timedelta(days=7 - today.weekday())
    if ahead >= 7 and day - next_monday < timedelta(days=7):
        # %A is English: no locale is set
        return f"{day:%A} next week, {month_day(day)}"
    return _day_in_words(day)


_HOUR = timedelta(hours=1)
_DAY_LONG = timedelta(days=1)
_YEAR = timedelta(days=365)


def _spoken_day(day: date) -> str:
    """'today', 'tomorrow', 'Friday' for two to six days ahead (the app's clock), else
    the day as the card has it: 'Friday, January 8'. Its year is said only where the
    weekday and the date leave it open: not for a day of the coming twelve months."""
    ahead = day - date.fromisoformat(clock.today())
    if ahead.days in (0, 1):
        return ("today", "tomorrow")[ahead.days]
    # %A and %B are English: no locale is set
    if 2 <= ahead.days <= 6:
        return f"{day:%A}"
    if timedelta(0) < ahead < _YEAR:
        if clock.style().month_first:
            return f"{day:%A}, {day:%B} {day.day}"
        return f"{day:%A} {day.day} {day:%B}"
    return _day_in_words(day)


def _spoken_time(at: time | datetime) -> str:
    """'9 AM', '9:30 AM', 'noon', 'midnight'; on a 24-hour clock as it writes it."""
    if not clock.style().twelve_hour:
        return clock_time(at)
    if at.minute == 0 and at.hour in (0, 12):
        return "noon" if at.hour else "midnight"
    return clock_time(at).replace(":00", "")


def spoken(day: date, at: str | None = None) -> str:
    """A day as the voice says it: 'tomorrow', with ' at 9 AM' when there is a time of
    day (`at`, as stored)."""
    text = _spoken_day(day)
    return f"{text} at {_spoken_time(time.fromisoformat(at))}" if at else text


def span_spoken(start: datetime, end: datetime) -> str:
    """A start and an end as the voice says them: 'Friday at 1 PM' for exactly an hour,
    else both, with one AM/PM when both share it: 'Friday from 1 to 3 PM'. A whole day
    is the day alone. An end on a later day is said with its own day: 'from today at
    11 PM to tomorrow at 1 AM', but for the midnight the day ends at."""
    midnight = datetime.combine(start.date() + _DAY_LONG, time())
    if end - start == _HOUR:
        return spoken(start.date(), f"{start:%H:%M}")
    if end == midnight and start.time() == time():
        return _spoken_day(start.date())
    if start.date() != end.date() and end != midnight:
        return (
            f"from {spoken(start.date(), f'{start:%H:%M}')} "
            f"to {spoken(end.date(), f'{end:%H:%M}')}"
        )
    first, last = _spoken_time(start), _spoken_time(end)
    if first[-3:] in (" AM", " PM") and first[-3:] == last[-3:]:
        first = first[:-3]
    return f"{_spoken_day(start.date())} from {first} to {last}"
