"""The days a phrase names, counted from the day it was written.

An email says "Saturday 18th", "tomorrow" or "by the 30th"; a reminder needs a calendar
day. A small model gets that sum wrong (a Thursday that is a Tuesday, a day a month
late), and a date-parsing library guesses when it is unsure (dateparser 1.5 read "the
2nd" as a day in 2028 and "Saturday 17th" as a Friday). So the sum is done here, by rule,
on the calendar, and a phrase names a day only when every part of it agrees with that
day. A phrase these rules can not read names no day: the caller stays quiet.

What is read (English):

- a date: "2024-06-04", "6/14", "June 10th 2024", "21 June", "the third of June";
- a day of the month: "the 2nd", "Saturday 18th", "the 12th of next month";
- a count from the day of writing: "today", "tonight", "tomorrow", "in three days",
  "two weeks from today", "this weekend", "next weekend";
- a weekday: "Thursday", "this Friday", "next Friday", "Wednesday next week",
  "a week from Friday".

The most exact kind present decides, in that order. A weekday named beside a more exact
kind has to agree with it: "Saturday 17th", in a month whose 17th is a Friday, is a slip
of the writer's, and no day can be right for it.

Where the words allow more than one day ("next Friday", "this weekend", a weekday written
on that weekday), every such day is returned, the nearest first. A reminder that comes
early gets noticed; one that comes late is a missed appointment.
"""

import re
from datetime import date, timedelta

_WEEKDAYS = (
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
    "sunday",
)
_MONTHS = (
    "january",
    "february",
    "march",
    "april",
    "may",
    "june",
    "july",
    "august",
    "september",
    "october",
    "november",
    "december",
)
# A short form counts only when capitalised: "Sat" and "Mar", not "sat" and "mar".
_SHORT_WEEKDAYS = {
    "Mon": 0,
    "Tue": 1,
    "Tues": 1,
    "Wed": 2,
    "Thu": 3,
    "Thur": 3,
    "Thurs": 3,
    "Fri": 4,
    "Sat": 5,
    "Sun": 6,
}
_SHORT_MONTHS = {
    "Jan": 1,
    "Feb": 2,
    "Mar": 3,
    "Apr": 4,
    "Jun": 6,
    "Jul": 7,
    "Aug": 8,
    "Sep": 9,
    "Sept": 9,
    "Oct": 10,
    "Nov": 11,
    "Dec": 12,
}
_COUNTS = {
    "a": 1,
    "an": 1,
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
}
_ORDINALS = (
    "first",
    "second",
    "third",
    "fourth",
    "fifth",
    "sixth",
    "seventh",
    "eighth",
    "ninth",
    "tenth",
    "eleventh",
    "twelfth",
    "thirteenth",
    "fourteenth",
    "fifteenth",
    "sixteenth",
    "seventeenth",
    "eighteenth",
    "nineteenth",
    "twentieth",
    "twenty-first",
    "twenty-second",
    "twenty-third",
    "twenty-fourth",
    "twenty-fifth",
    "twenty-sixth",
    "twenty-seventh",
    "twenty-eighth",
    "twenty-ninth",
    "thirtieth",
    "thirty-first",
)


def _longest_first(words) -> str:
    return "|".join(sorted(words, key=len, reverse=True))


# "may" and "march" are also plain words, so those two months need their capital.
_MONTH = (
    rf"\b(?P<month>(?i:{_longest_first(m for m in _MONTHS if m not in ('may', 'march'))})"
    rf"|May|March|MAY|MARCH|{_longest_first(_SHORT_MONTHS)})\b\.?"
)
_WEEKDAY = (
    rf"\b(?P<weekday>(?i:{_longest_first(_WEEKDAYS)})"
    rf"|{_longest_first(_SHORT_WEEKDAYS)})\b"
)
_ORDINAL_WORD = rf"(?P<word>(?i:{_longest_first(_ORDINALS)}))"
_NUMBER = rf"(?P<count>\d{{1,3}}|(?i:{_longest_first(_COUNTS)}))"
_YEAR = r"(?:,?\s+(?P<year>20\d\d)\b)?"
# After "June", a number that goes on as a time of day is not the day: "7 June 9:30".
_NOT_A_TIME = r"(?![:.]\d|\s*(?i:am|pm|a\.m|p\.m)\b)"

_ISO = re.compile(r"\b(20\d\d)-(\d\d)-(\d\d)\b")
_SLASH = re.compile(r"(?<![\d/.])(\d{1,2})/(\d{1,2})(?:/(\d{4}|\d{2}))?(?![\d/])")
_MONTH_DAY = re.compile(
    rf"{_MONTH}\s+(?:(?i:the)\s+)?"
    rf"(?:(?P<day>\d{{1,2}})(?:st|nd|rd|th)?\b{_NOT_A_TIME}|{_ORDINAL_WORD}\b){_YEAR}"
)
_DAY_MONTH = re.compile(
    rf"(?:\b(?P<day>\d{{1,2}})(?:st|nd|rd|th)?|\b{_ORDINAL_WORD})"
    rf"\s+(?:(?i:of)\s+)?{_MONTH}{_YEAR}"
)
# "the 2nd", "18th". Not "her 30th birthday" or "the 2nd floor".
_DAY_OF_MONTH = re.compile(
    r"\b(\d{1,2})(?:st|nd|rd|th)\b(?!\s+(?i:birthday|anniversary|floor|time|year|grade"
    r"|century|edition|place|prize|quarter|half|annual|day|week|month|street|avenue)\b)"
)
_NEXT_MONTH = re.compile(r"\b(?i:next\s+month)\b")

_AFTER_TOMORROW = re.compile(r"\b(?i:day\s+after\s+tomorrow)\b")
_TOMORROW = re.compile(r"\b(?i:tomorrow)\b")
_TODAY = re.compile(r"\b(?i:today|tonight|this\s+(?:morning|afternoon|evening))\b")
_IN_COUNT = re.compile(rf"\b(?i:in)\s+{_NUMBER}\s+(?P<unit>(?i:day|week))(?i:s?)\b")
_COUNT_FROM_TODAY = re.compile(
    rf"\b{_NUMBER}\s+(?P<unit>(?i:day|week))(?i:s?)\s+(?i:from\s+(?:today|now))\b"
)
_WEEKEND = re.compile(r"\b(?:(?P<next>(?i:next))\s+)?(?i:weekend)\b")

_NOT_WEEKDAY = re.compile(rf"\b(?i:not)\s+(?:(?i:this|next|on)\s+)?{_WEEKDAY}")
_WEEKS_FROM_WEEKDAY = re.compile(
    rf"\b{_NUMBER}\s+(?i:weeks?\s+from)\s+(?:(?i:this|next)\s+)?{_WEEKDAY}"
)
_NAMED_WEEKDAY = re.compile(
    rf"(?:\b(?P<which>(?i:last|next|this))\s+(?:(?i:coming)\s+)?)?{_WEEKDAY}"
)
_NEXT_WEEK = re.compile(r"\b(?i:next\s+week)\b")


def days_named(phrase: str, written: date) -> list[date]:
    """Every day `phrase` can mean in a text written on `written`, nearest first.

    Empty when the phrase names no day these rules read, or names one the calendar
    contradicts. A full date can lie before `written`: the phrase still means it, and
    it is the caller's to decide what a past day is worth."""
    if _NOT_WEEKDAY.search(phrase):
        return []  # a day ruled out ("not this Saturday") does not say which one it is
    dates, rest = _dates(phrase, written)
    counted, rest = _counted(rest, written)
    from_weekdays, weekdays = _weekdays(rest, written)
    if dates is not None:
        days = dates
    elif counted is not None:
        days = counted
    else:
        days = from_weekdays
    if weekdays:
        days = [day for day in days if day.weekday() in weekdays]
    return sorted(set(days))


def _read(text: str, steps) -> tuple[list | None, str]:
    """Run each (pattern, read) over the text in turn. What a pattern matches is read
    once and blanked out, so a later, shorter pattern does not read it again ("two weeks
    from today" is not also "today"). Returns what was read, None when no pattern
    matched at all, and the text that is left."""
    found: list = []
    seen = False
    for pattern, read in steps:
        for match in pattern.finditer(text):
            seen = True
            found.extend(read(match))
        text = pattern.sub(lambda m: " " * len(m.group()), text)
    return (found if seen else None), text


def _dates(text: str, written: date) -> tuple[list[date] | None, str]:
    """The days written as a date or a day of the month, and the text without them.
    None when there is no such part; a part that is no real day (30 February) gives []."""
    next_month = bool(_NEXT_MONTH.search(text))

    def month_and_day(m: re.Match) -> list[date | None]:
        return [_month_day(_month(m["month"]), _day(m), m["year"], written)]

    found, text = _read(
        text,
        [
            (_ISO, lambda m: [_valid(int(m[1]), int(m[2]), int(m[3]))]),
            (_SLASH, lambda m: _slash(m, written)),
            (_MONTH_DAY, month_and_day),
            (_DAY_MONTH, month_and_day),
            (
                _DAY_OF_MONTH,
                lambda m: [_day_of_month(int(m[1]), written, next_month=next_month)],
            ),
        ],
    )
    if found is None:
        return None, text
    return [day for day in found if day is not None], text


def _counted(text: str, written: date) -> tuple[list[date] | None, str]:
    """The days counted from the day of writing, and the text without those words.
    None when nothing is counted."""

    def after(m: re.Match) -> list[date]:
        days = _count(m["count"]) * (7 if m["unit"].lower() == "week" else 1)
        return [written + timedelta(days=days)]

    # Longer wordings first: "the day after tomorrow" is not "tomorrow".
    return _read(
        text,
        [
            (_COUNT_FROM_TODAY, after),
            (_IN_COUNT, after),
            (_AFTER_TOMORROW, lambda m: [written + timedelta(days=2)]),
            (_TOMORROW, lambda m: [written + timedelta(days=1)]),
            (_TODAY, lambda m: [written]),
            (_WEEKEND, lambda m: _weekend(written, following=bool(m["next"]))),
        ],
    )


def _weekdays(text: str, written: date) -> tuple[list[date], set[int]]:
    """The days the weekday words alone would mean, and the weekdays named (0 Monday).
    "Last Tuesday" is a day gone by: it names nothing ahead and checks nothing."""
    days: list[date] = []
    named: set[int] = set()

    for match in _WEEKS_FROM_WEEKDAY.finditer(text):
        weekday = _weekday(match["weekday"])
        named.add(weekday)
        first = _on_or_after(written, weekday)
        days.append(first + timedelta(weeks=_count(match["count"])))
    text = _WEEKS_FROM_WEEKDAY.sub(lambda m: " " * len(m.group()), text)

    next_week = bool(_NEXT_WEEK.search(text))
    for match in _NAMED_WEEKDAY.finditer(text):
        which = (match["which"] or "").lower()
        if which == "last":
            continue
        weekday = _weekday(match["weekday"])
        named.add(weekday)
        if next_week:  # "Wednesday next week": that day of the week after this one
            monday = written - timedelta(days=written.weekday()) + timedelta(weeks=1)
            days.append(monday + timedelta(days=weekday))
        elif which == "next":
            # The coming one, or the one after it: people mean either.
            first = _on_or_after(written + timedelta(days=1), weekday)
            days.append(first)
            if first - written < timedelta(weeks=1):
                days.append(first + timedelta(weeks=1))
        else:
            first = _on_or_after(written, weekday)
            days.append(first)
            if first == written and which != "this":
                # "Thursday", written on a Thursday: today, or a week from now.
                days.append(first + timedelta(weeks=1))
    return days, named


def _valid(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _weekday(word: str) -> int:
    lowered = word.lower()
    if lowered in _WEEKDAYS:
        return _WEEKDAYS.index(lowered)
    return _SHORT_WEEKDAYS[word]


def _month(word: str) -> int:
    lowered = word.lower()
    return _MONTHS.index(lowered) + 1 if lowered in _MONTHS else _SHORT_MONTHS[word]


def _day(match: re.Match) -> int:
    if match["day"]:
        return int(match["day"])
    return _ORDINALS.index(match["word"].lower()) + 1


def _count(word: str) -> int:
    return int(word) if word.isdigit() else _COUNTS[word.lower()]


def _on_or_after(day: date, weekday: int) -> date:
    return day + timedelta(days=(weekday - day.weekday()) % 7)


def _month_day(month: int, day: int, year: str | None, written: date) -> date | None:
    """A month and a day. With no year it is the one nearest the day of writing, before
    or after: "January 3rd" written in late December is next week, and "May 6" written
    on 13 May was a week ago, not next year."""
    if year:
        return _valid(int(year), month, day)
    around = [_valid(written.year + n, month, day) for n in (-1, 0, 1)]
    real = [d for d in around if d is not None]
    if not real:
        return None
    return min(real, key=lambda d: (abs((d - written).days), d < written))


def _day_of_month(day: int, written: date, *, next_month: bool) -> date | None:
    """A day number alone: the next such day on or after the day of writing ("the 2nd",
    written on the 29th, is in the month after), or that day of next month when the
    phrase says so."""
    year, month = written.year, written.month
    if next_month:
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
        return _valid(year, month, day)
    for _ in range(12):  # a 31st can be two months off
        found = _valid(year, month, day)
        if found is not None and found >= written:
            return found
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return None


def _slash(match: re.Match, written: date) -> list[date | None]:
    """ "6/14" or "14/6": month first and day first are both tried, and every reading
    that is a real date is kept."""
    first, second = int(match[1]), int(match[2])
    if (first, second, match[3]) == (24, 7, None):
        return []  # "24/7" is "all day, every day" far more often than 24 July
    year = match[3] and (match[3] if len(match[3]) == 4 else f"20{match[3]}")
    return [
        _month_day(month, day, year, written)
        for month, day in {(first, second), (second, first)}
        if 1 <= month <= 12
    ]


def _weekend(written: date, *, following: bool) -> list[date]:
    """The Saturday and Sunday of the weekend that is coming or going on; with "next",
    also those of the weekend after, because people mean either."""
    saturday = written + timedelta(days=5 - written.weekday())  # Sunday: yesterday
    days = [d for d in (saturday, saturday + timedelta(days=1)) if d >= written]
    if following:
        days += [saturday + timedelta(days=7), saturday + timedelta(days=8)]
    return days
