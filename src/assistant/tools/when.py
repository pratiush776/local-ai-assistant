"""Days and times of day, as a tool reads them from a request and writes them in a result.

One reading and one wording for every tool that takes a date or a time, so the model meets
the same form everywhere: a day is 'YYYY-MM-DD'; a time of day is 'HH:MM' on the 24-hour
clock, in the computer's local time.
"""

import re
from datetime import date, datetime

from assistant import clock
from assistant.tools.tool import Failure

_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
_TIME = re.compile(r"(\d{1,2}):(\d{2})")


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


def time_of_day(value: object) -> str:
    """`value` as 'HH:MM'. '9:05' is read as 09:05; anything else is a `Failure` that
    says so."""
    text = str(value).strip()
    read = _TIME.fullmatch(text)
    if read and int(read[1]) < 24 and int(read[2]) < 60:
        return f"{int(read[1]):02d}:{read[2]}"
    raise Failure(
        f"{text!r} is not a time. Give it as HH:MM on the 24-hour clock, for example 17:00."
    )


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
