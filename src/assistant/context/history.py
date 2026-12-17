"""Local calendar context for earlier user messages in one thread."""

import re
from collections.abc import Callable, Sequence
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING

from assistant import clock

from .builder import DayHints

if TYPE_CHECKING:
    from assistant.conversations.record import Entry

# Longest expressions first. Give a calendar key for the words, without
# deciding what the person intended to schedule or changing what they said.
_OFFSETS = {
    "day after tomorrow": 2,
    "day before yesterday": -2,
    "tomorrow": 1,
    "yesterday": -1,
    "today": 0,
    "tonight": 0,
}
_RELATIVE = re.compile(r"\b(?:" + "|".join(_OFFSETS) + r")\b")


def day_hints(
    entries: Sequence["Entry"], *, current_turn: str | None = None
) -> DayHints | None:
    """Date older messages. For repeated words distinguish today's meaning too.
    Skip a resumed turn from a prior day even across midnight.

    The record always stores real UTC instants. Convert each using the local
    offset *then*, including across daylight saving changes. Slide the calendar
    dates together for a pinned demo, keeping gaps in days, not elapsed hours.
    """
    real_day = date.today()
    today = date.fromisoformat(clock.today())
    lines = {}
    current = {}
    previous_words: set[str] = set()
    first_today = None
    covered = 0
    for entry in reversed(entries):
        if entry.id <= covered:
            break
        if entry.thread_id != entries[-1].thread_id:
            continue
        if entry.kind == "note" and entry.payload["what"] == "summary" and not covered:
            covered = entry.payload["data"]["through"]
        if entry.kind != "user":
            continue
        try:
            instant = datetime.fromisoformat(entry.created_at)
            if instant.tzinfo is None:
                continue
            local = instant.astimezone().date()
            if local == real_day:
                first_today = entry.id
            if local > real_day or (local < real_day and entry.turn_id == current_turn):
                continue
            words = dict.fromkeys(_RELATIVE.findall(entry.payload["text"].lower()))
            if not words:
                continue
            sent = today - (real_day - local)
            key = ", ".join(
                f'"{word}" = {sent + timedelta(days=_OFFSETS[word])}' for word in words
            )
        except (OSError, OverflowError, TypeError, ValueError):
            # Older records may have no usable instant. Never guess a date.
            continue
        if local == real_day:
            current[entry.id] = (words, key)
        else:
            previous_words.update(words)
            lines[entry.id] = f"[Sent {sent}. Relative to that date, {key}.]"
    # If a phrase appears on two different days the old and new meanings
    # must both be clear. Keep the prefix stable across later turns today.
    for entry_id, (words, key) in current.items():
        if previous_words.intersection(words):
            lines[entry_id] = f"[Today is {today}. Relative to today, {key}.]"
    return DayHints(lines, first_today) if lines else None


# A comparison of the same word at two instants can be answered from the
# record. It says nothing about whether an appointment was actually made.
_WORD = "(?:" + "|".join(_OFFSETS) + ")"
_COMPARE = re.compile(
    rf"(?:when )?i (?:said|wrote|mentioned|used) ['\"]?(?P<word>{_WORD})['\"]?"
    r"(?: about (?:my |the )?(?P<topic>[a-z]+(?: [a-z]+){0,3}?))?"
    r"(?: earlier| before| in this chat)?[.,]? "
    r"(?:which|what) (?:calendar )?(?:day|date) (?:did i mean|was that|did that mean)(?: then)?"
    r"[,?]? (?:and )?(?:which |what )?(?:day |date )?(?:does |is )?"
    r"['\"]?(?P=word)['\"]? (?:mean )?(?:now|today)\??"
)


def date_comparison(
    text: str, entries: Callable[[], Sequence["Entry"]], current_turn: str
) -> str | None:
    """Resolve one unambiguous calendar comparison without looking up the subject."""
    if len(text) > 300:
        return None
    words = " ".join(
        text.casefold()
        .replace("’", "'")
        .replace("‘", "'")
        .replace("“", '"')
        .replace("”", '"')
        .split()
    )
    match = _COMPARE.fullmatch(words)
    if not match:
        return None
    word, topic = match["word"], match["topic"]
    rows = entries()
    days = set()
    real_day = date.today()
    today = date.fromisoformat(clock.today())
    for entry in reversed(rows):
        if entry.thread_id != rows[-1].thread_id or entry.turn_id == current_turn:
            continue
        if entry.kind == "note" and entry.payload["what"] == "summary":
            break
        if entry.kind != "user":
            continue
        said = " ".join(entry.payload["text"].casefold().split())
        if word not in _RELATIVE.findall(said):
            continue
        if topic and not re.search(rf"\b{re.escape(topic)}\b", said):
            continue
        try:
            instant = datetime.fromisoformat(entry.created_at)
            if instant.tzinfo is None:
                return None
            local = instant.astimezone().date()
            if local > real_day:
                return None
            sent = today - (real_day - local)
            delta = timedelta(days=_OFFSETS[word])
            days.add((sent, sent + delta, today + delta))
        except (OSError, OverflowError, TypeError, ValueError):
            return None
    if len(days) > 1:
        return f"Which earlier message with “{word}” do you mean?"
    if not days:
        return None
    [(sent, then, now)] = days
    return f"In your message from {sent}, “{word}” meant {then}. Today it means {now}."
