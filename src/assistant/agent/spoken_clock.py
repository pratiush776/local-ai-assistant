"""Interpret a spoken clock only inside an explicit, dated reminder.

Speech recognition may write a dot between the hour and minutes. Keep this
rule local to the clock so a quantity, a date or the transcript never changes.
"""

import re

from assistant.agent.number_words import VALUES

_HOURS = "|".join(word for word, n in VALUES.items() if n <= 12)
CLOCK = (
    rf"(?:\d{{1,2}}(?:[.: ]\d{{2}})?|(?:{_HOURS})(?: [a-z-]+){{0,2}})"
    r"(?: ?[ap]\.?m\.?)?"
)
PART = r"morning|afternoon|evening|night"
_NUMERIC = re.compile(r"(\d{1,2})(?:[.: ](\d{2}))?")
_SUFFIX = re.compile(r" ?([ap])\.?m\.?$")


def _digits(text: str) -> tuple[int, int] | None:
    if match := _NUMERIC.fullmatch(text):
        return int(match[1]), int(match[2] or 0)
    first, _, rest = text.partition(" ")
    if first not in VALUES:
        return None
    if not rest:
        return VALUES[first], 0
    rest = re.sub(r"^o ", "oh ", rest)
    minute = VALUES.get(rest.removeprefix("oh ").replace("-", " "))
    if minute is None or rest.startswith("oh ") != (minute < 10):
        return None
    return VALUES[first], minute


def read(clock: str, part: str | None) -> str | None:
    """Return an explicit clock or ask the caller to clarify a doubtful one."""
    text = clock.casefold()
    suffix = _SUFFIX.search(text)
    digits = _digits(_SUFFIX.sub("", text))
    if digits is None:
        return None
    hour, minute = digits
    if minute > 59 or hour > 23:
        return None
    period = suffix[1] + "m" if suffix else None
    if period and not 1 <= hour <= 12:
        return None
    if part:
        part = part.casefold()
        if part == "night" or (part == "morning" and hour == 12 and not period):
            return None
        implied = "am" if part == "morning" else "pm"
        if period and period != implied:
            return None
        if not period and 1 <= hour <= 12:
            period = implied
        local = hour % 12 + (12 if period == "pm" else 0) if period else hour
        if not {
            "morning": 0 <= local < 12,
            "afternoon": 12 <= local <= 18,
            "evening": 16 <= local <= 23,
        }[part]:
            return None
    if period:
        return f"{hour}:{minute:02} {period}"
    if hour == 0 or hour >= 13:
        return f"{hour:02}:{minute:02}"
    return None
