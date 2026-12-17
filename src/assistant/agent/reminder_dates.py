"""Resolve a single explicit day offset in the person's reminder request.

This checks a proposed date. It never decides to create a reminder. An unknown
form returns None. A recognized but ambiguous schedule needs clarification.
"""

import re
from calendar import day_name, month_name
from datetime import date, timedelta


class UnclearDate(ValueError):
    """The request needs a specific reminder date from the person."""


_COUNTS = {
    "a": 1,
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
_HOLIDAYS = {
    "new year's day": (1, 1),
    "valentine's day": (2, 14),
    "halloween": (10, 31),
    "christmas eve": (12, 24),
    "christmas day": (12, 25),
    "christmas": (12, 25),
    "new year's eve": (12, 31),
}
_MONTHS = {name.lower(): i for i, name in enumerate(month_name) if i}
_MONTH = "|".join(_MONTHS)
_WEEKDAY = "|".join(day_name).lower()
_DAY = r"[0-9]{1,2}"
_OFFSET = re.compile(
    rf"(?<![\w.,+/-])(?P<count>[0-9]{{1,6}}|{'|'.join(_COUNTS)}) days? "
    r"(?P<direction>before|after) (?:"
    r"(?P<iso>[0-9]{4}-[0-9]{2}-[0-9]{2})|"
    rf"(?P<anchor>{'|'.join(_HOLIDAYS)}|(?:{_MONTH}) {_DAY}|{_DAY} (?:{_MONTH}))"
    r"(?:,? (?P<year>[0-9]{4}|this year|next year))?)\b"
)
_COMMAND = re.compile(
    r"(?:(?:can|could|would) you )?(?:please )?"
    r"(?:remind me|(?:add|set|create) (?:me )?a reminder)\b"
)
# A second date or an alternative leaves the intended date uncertain.
_CONFLICT = re.compile(
    rf"\b(?:today|tomorrow|yesterday|{_WEEKDAY}|days? (?:before|after)|"
    rf"(?:{_MONTH}) {_DAY}|{_DAY} (?:{_MONTH})|"
    r"or|instead|not|except|[0-9]{4}-[0-9]{2}-[0-9]{2})\b"
)
_TIME = re.compile(r"at (?:noon|midnight|[0-9]{1,2}(?::[0-9]{2})?(?: ?[ap]m)?)")


def _scheduled(before: str, after: str) -> bool:
    """Accept a leading date or a date attached to a direct reminder request."""
    if not before or _TIME.fullmatch(before):
        return bool(_COMMAND.match(after))
    command = _COMMAND.match(before)
    if not command:
        return False
    rest = before[command.end() :].strip().removeprefix("not ")
    if rest in ("", "for") or _TIME.fullmatch(rest):
        return True
    if _CONFLICT.search(rest):
        raise UnclearDate
    # Don't interpret the last word of "twenty two days" as just two days.
    if re.search(
        r"\b(?:twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|"
        r"thousand|minus|plus|half|to|and|[0-9]+)$",
        rest,
    ):
        raise UnclearDate
    return rest.startswith("to ") and (not after or bool(_TIME.fullmatch(after)))


def _anchor(match: re.Match[str], today: str) -> date:
    if match["iso"]:
        return date.fromisoformat(match["iso"])
    year = match["year"]
    if year is None:
        raise ValueError("Missing year")
    if year.isdigit():
        year = int(year)
    else:
        year = date.fromisoformat(today).year + (year == "next year")
    anchor = match["anchor"]
    if anchor in _HOLIDAYS:
        return date(year, *_HOLIDAYS[anchor])
    month, day = anchor.split()
    if month.isdigit():
        month, day = day, month
    return date(year, _MONTHS[month], int(day))


def direct_request(text: str) -> bool:
    """Whether a normalized message asks to create a reminder, possibly date first."""
    if _COMMAND.match(text):
        return True
    offset = _OFFSET.match(text)
    return bool(offset and _COMMAND.match(text[offset.end() :].lstrip(", ")))


def offset_request(message: str, *, standalone: bool = False) -> bool:
    """Keep a guessed date out of tool narration. For the receipt alone,
    exclude possible follow-ups so the assistant can finish other work.
    Never recompute a date at approval time.
    """
    text = " ".join(message.lower().replace("’", "'").split())
    if standalone and re.search(
        r"\b(?:and|then|also|afterwards|after that)\b|[;?&]|[.!]\s|, (?:please |next|can |could |show |tell |check |open )",
        text,
    ):
        return False
    return direct_request(text) and bool(_OFFSET.search(text))


def resolve(message: str, *, today: str) -> str | None:
    """Return the exact ISO date, with 'this year' relative to this turn only."""
    text = " ".join(message.lower().replace("’", "'").split())
    match = _OFFSET.search(text)
    if not match:
        return None
    if _COMMAND.match(text) and _OFFSET.search(text, match.end()):
        raise UnclearDate
    before = text[: match.start()].strip(" ,")
    after = text[match.end() :].strip(" ,.?!")
    if not _scheduled(before, after):
        return None
    rest = f"{before} {after}"
    if (
        _CONFLICT.search(after.replace("not to ", "to "))
        or len(_COMMAND.findall(rest)) != 1
    ):
        raise UnclearDate
    count = match["count"]
    days = int(count) if count.isdigit() else _COUNTS[count]
    try:
        base = _anchor(match, today)
        delta = timedelta(days=days if match["direction"] == "after" else -days)
        return (base + delta).isoformat()
    except (ValueError, OverflowError):
        raise UnclearDate from None
