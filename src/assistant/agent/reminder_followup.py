"""Carry one explicit reminder request through a clarification or correction.

A mention of an event is not a number of minutes from now. Use only a start
supplied by the person here or in their immediate answer. A proposed addition
is never an ID or a position in an existing list.
"""

import re
from datetime import datetime, time, timedelta

from assistant.agent import number_words, spoken_clock
from assistant.conversations.record import Entry
from assistant.tools import when
from assistant.tools.tool import Failure

NOTE = "reminder_anchor"
PLANNED = "reminder_calculated"
ASK = "What date and time does the event start?"
CHECK = "What exact date and time should I use for the new reminder?"
TARGET = "What should the new reminder say, and when should it be due?"
_ADD = "add_reminder"
_FROM_NOW = re.compile(
    r"(?:(?:can|could|would) you )?(?:please )?remind me to (?P<task>.+?) "
    r"in (?P<count>[a-z0-9]+(?:[ -][a-z0-9]+){0,3}) (?P<unit>min(?:ute)?s?|hours?)"
    r"(?: from now)?",
    re.IGNORECASE,
)
_DAY = (
    r"today|tomorrow|\d{4}-\d{2}-\d{2}|(?:(?:this|next) )?(?:"
    + "|".join(when.WEEKDAYS)
    + ")"
)
_AT = r"\d{1,2}(?::\d{2})? ?[ap]m|(?:0\d|1[3-9]|2[0-3]):\d{2}"
_STAMP = (
    rf"(?:(?P<day>{_DAY}) (?:at )?(?P<at>{_AT})|"
    rf"(?:at )?(?P<time_first>{_AT}) (?:on )?(?P<day_last>{_DAY}))"
)
_OFFSET = re.compile(
    r"(?:please )?remind me to (?P<task>.+?) (?P<count>\d{1,4}|a|an|one|two|half an) "
    r"(?P<unit>min(?:ute)?s?|hours?) (?P<direction>before|after) (?P<event>.+)",
    re.IGNORECASE,
)
_RELATIVE = re.compile(
    r"^(?:(?:can|could|would) you )?(?:please )?"
    r"(?:remind me|(?:add|set|create) (?:me )?a reminder)\b.*\b"
    r"(?:mins?|minutes?|hours?) (?:before|after)\b",
    re.IGNORECASE,
)
_ANSWER = re.compile(
    r"(?:(?:it|the event) (?:starts|begins|is) (?:on )?)?" + _STAMP, re.IGNORECASE
)
_CORRECTION = re.compile(
    r"(?:please )?(?:make|set|move|change) (?:that reminder|this reminder|it)"
    r"(?: (?:for|to) (?P<title>.+?))? (?:for |to )?" + _STAMP + r"(?: instead)?",
    re.IGNORECASE,
)
_POINTS_BACK = re.compile(
    r"^(?:please )?(?:make|set|move|change|reschedule) (?:that reminder|this reminder|it)\b",
    re.IGNORECASE,
)


_RESTATE = re.compile(
    r"(?:actually,? )?(?:please )?remind me to (?P<title>.+?) "
    + _STAMP
    + r"(?: instead)?",
    re.IGNORECASE,
)


# Accept only a trailing, explicit time on a single reminder, or a full
# timestamp in answer to a clarification. Keep ordinary typed stamps on
# their existing path so other requests retain their usual tool routing.
_SPOKEN = re.compile(
    r"(?:(?:please )?remind me to (?P<title>.+?) )?"
    rf"(?:(?:on )?(?P<day>{_DAY})(?: (?P<part>{spoken_clock.PART}))? at (?P<at>{spoken_clock.CLOCK})"
    rf"|at (?P<clock>{spoken_clock.CLOCK}) (?:on )?(?P<last>{_DAY})(?: (?P<end>{spoken_clock.PART}))?)",
    re.IGNORECASE,
)
_CONFLICT = re.compile(
    rf"\b(?:{_DAY}|or|instead|not|except|also|then|every|repeat|before|after|at|if|remind)\b|[;?!\x22“”]|[.] ",
    re.IGNORECASE,
)


def _spoken(text: str) -> re.Match | None:
    match = _SPOKEN.fullmatch(text)
    if match and not (match["part"] or match["end"]):
        clock = match["at"] or match["clock"]
        if re.fullmatch(_AT, clock, re.IGNORECASE):
            return None
    return match


def _stamp(match: re.Match) -> re.Match | None:
    day = match["day"] or match["last"]
    at = spoken_clock.read(match["at"] or match["clock"], match["part"] or match["end"])
    return _ANSWER.fullmatch(f"{day} at {at}") if at else None


def _instant(match: re.Match) -> datetime:
    d = when.spoken_day(match["day"] or match["day_last"])
    at = when.time_of_day(match["at"] or match["time_first"])
    return datetime.combine(d, time.fromisoformat(at))


def _request(title: str, start: re.Match, minutes: int = 0) -> dict | str:
    try:
        at = _instant(start) + timedelta(minutes=minutes)
    except (Failure, ValueError, OverflowError):
        return CHECK
    args = {"text": title, "date": at.date().isoformat(), "time": at.strftime("%H:%M")}
    return {"name": _ADD, "arguments": args}


_SHORT_CLOCK = re.compile(rf"(?:at )?({spoken_clock.CLOCK})", re.IGNORECASE)


def _time_question(anchor: dict) -> dict:
    if anchor.get("day"):
        label = when.in_words(when.day(anchor["day"]))
        return {
            **anchor,
            "question": f"What time on {label} should I use, including AM or PM?",
        }
    return {**anchor, "question": ASK if anchor["minutes"] else CHECK}


def _spoken_request(title: str, match: re.Match) -> dict:
    """Resolve the day once. A time-only answer after midnight must keep it."""
    if stamp := _stamp(match):
        request = _request(title, stamp)
        if isinstance(request, dict):
            return request
    anchor = {"title": title, "minutes": 0}
    try:
        anchor["day"] = when.spoken_day(match["day"] or match["last"]).isoformat()
    except (Failure, ValueError, OverflowError):
        pass  # Both the day and the clock need clarification.
    return _time_question(anchor)


def _previous(entries: list[Entry], current: str) -> list[Entry]:
    last = next(
        (
            e.turn_id
            for e in reversed(entries)
            if e.kind == "user" and e.turn_id != current
        ),
        None,
    )
    return [e for e in entries if last and e.turn_id == last]


def _unsaved(previous: list[Entry]) -> dict | None:
    notes = [e.payload for e in previous if e.kind == "note"]
    asked = [
        n["data"]["request_id"] for n in notes if n["what"] == "approval_requested"
    ]
    if len(asked) != 1 or any(n["what"] == "approval_granted" for n in notes):
        return None
    return next(
        (
            r["arguments"]
            for e in previous
            if e.kind == "assistant"
            for r in e.payload["requests"]
            if r["id"] == asked[0] and r["name"] == _ADD
        ),
        None,
    )


def _same_task(title: str, old: str) -> bool:
    # A gerund after "for" may name the same action. Require the entire task.
    verb, _, tail = old.casefold().partition(" ")
    candidates = {old.casefold(), (verb + "ing " + tail).strip()}
    return title.casefold() in candidates


def relevant(message: str) -> bool:
    text = " ".join(message.split()).rstrip(".?!")
    return bool(
        _FROM_NOW.fullmatch(text)
        or _RELATIVE.search(text)
        or _POINTS_BACK.match(text)
        or _ANSWER.fullmatch(text)
        or _RESTATE.fullmatch(text)
        or _spoken(text)
        or _SHORT_CLOCK.fullmatch(text)
        or re.fullmatch(
            rf"(?:(?:it|the event) (?:starts|begins|is) (?:on )?)?(?:{_DAY})(?: (?:at )?\d[\d:]*)?",
            text,
            re.IGNORECASE,
        )
        or re.match(
            r"(?:it|the event) (?:starts|begins|is) (?:at |on )?\d|"
            r"(?:at )?\d{1,2}(?::\d{2})? ?[ap]m$|"
            r"(?:(?:it|the event) (?:starts|begins|is) )?(today|tomorrow|\d{4}-\d{2}-\d{2}) (?:at )?\d",
            text,
            re.IGNORECASE,
        )
    )


def plan(
    message: str, entries: list[Entry], current: str, available: set[str]
) -> dict | str | None:
    """A question, a normal approval-bound tool request or ordinary conversation."""
    text = " ".join(message.split()).rstrip(".?!")
    prior = _previous(entries, current)
    # A literal delay is relative to the user's clock, even if the last
    # exchange mentioned a nearby event. Freeze the time before approval.
    if delay := _FROM_NOW.fullmatch(text):
        from assistant.tools import registry

        if not {_ADD, "add_reminder_from_now"} <= available:
            return "I can't add reminders in this turn."
        title = delay["task"]
        if re.search(
            rf"\b(?:{_DAY}|or|instead|then|also|before|after|remind me|(?:mins?|minutes?|hours?))\b|"
            r"\bat \d|[;?!]",
            title,
            re.IGNORECASE,
        ):
            return CHECK
        count = delay["count"].lower().replace("-", " ")
        amount = (
            int(count)
            if count.isdigit() and len(count) <= 5
            else number_words.VALUES.get(count)
        )
        hours = delay["unit"].lower().startswith("hour")
        if count in ("a", "an"):
            amount = 1
        minutes = (
            30 if hours and count == "half an" else (amount or 0) * (60 if hours else 1)
        )
        name, args = registry.settle(
            "add_reminder_from_now",
            {"text": title[:1].upper() + title[1:], "minutes": minutes},
            waiting=None,
        )
        return {"name": name, "arguments": args} if name == _ADD else CHECK
    if _RELATIVE.search(text):
        match = _OFFSET.fullmatch(text)
        if not match or re.search(
            r"\b(?:or|instead|then|also|minus|plus)\b|[;?!]|\d$|\b(?:and|twenty|thirty|forty|fifty|sixty)$",
            match["task"],
            re.IGNORECASE,
        ):
            return CHECK
        title = match["task"]
        title = title[:1].upper() + title[1:]
        count = match["count"].lower()
        n = (
            int(count)
            if count.isdigit()
            else {"half an": 0.5, "one": 1, "two": 2, "a": 1, "an": 1}[count]
        )
        hours = match["unit"].lower().startswith("hour")
        if n <= 0 or (count == "half an" and not hours) or _ADD not in available:
            return CHECK if _ADD in available else "I can't add reminders in this turn."
        minutes = int(n * (60 if hours else 1)) * (
            -1 if match["direction"].lower() == "before" else 1
        )
        if stamp := _ANSWER.fullmatch(match["event"]):
            return _request(title, stamp, minutes)
        return {"question": ASK, "title": title, "minutes": minutes}
    anchor = next(
        (
            e.payload["data"]
            for e in prior
            if e.kind == "note" and e.payload["what"] == NOTE
        ),
        None,
    )
    spoken = _spoken(text)
    if anchor:
        if _ADD not in available:
            return "I can't add reminders in this turn."
        if spoken and not spoken["title"] and not anchor["minutes"]:
            return _spoken_request(anchor["title"], spoken)
        stamp = (
            _stamp(spoken)
            if spoken and not spoken["title"]
            else _ANSWER.fullmatch(text)
        )
        if (
            anchor.get("day")
            and (short := _SHORT_CLOCK.fullmatch(text))
            and (at := spoken_clock.read(short[1], None))
        ):
            stamp = _ANSWER.fullmatch(f"{anchor['day']} at {at}")
        if stamp:
            return _request(anchor["title"], stamp, anchor["minutes"])
        return _time_question(anchor)
    if spoken and spoken["title"]:
        if _ADD not in available:
            return "I can't add reminders in this turn."
        title = spoken["title"]
        if _CONFLICT.search(title):
            return TARGET
        if old := _unsaved(prior):
            if old.get("note") or not _same_task(title, old["text"]):
                return TARGET
            title = old["text"]
        else:
            title = title[:1].upper() + title[1:]
        return _spoken_request(title, spoken)
    restated = _RESTATE.fullmatch(text)
    if (_POINTS_BACK.match(text) or restated) and (old := _unsaved(prior)):
        if _ADD not in available:
            return "I can't add reminders in this turn."
        correction = restated or _CORRECTION.fullmatch(text)
        if not correction:
            # A time-only change can still settle against a waiting add. Guard
            # attempts to redirect it to a stored item after schema validation.
            return None
        if old.get("note") or (
            correction["title"] and not _same_task(correction["title"], old["text"])
        ):
            return TARGET
        return _request(old["text"], correction)
    return None


def misdirected(message: str, args: dict, entries: list[Entry], current: str) -> bool:
    """A stored edit after an unsaved addition needs its own target.

    Registry validation has already run against the snapshot that the model
    was given. Match a list position named by the person, or words from the
    stored reminder that distinguish it from the proposed new one.
    """
    prior = _unsaved(_previous(entries, current))
    if not prior:
        return False
    text = " ".join(message.casefold().split())
    if _POINTS_BACK.match(text):
        return True
    number = str(args.get("number") or "")
    if number.isdecimal():
        ordinal = {
            "first": "1",
            "second": "2",
            "third": "3",
            "fourth": "4",
            "fifth": "5",
        }
        if re.search(rf"(?:#|(?:number|reminder|item|row) ){number}\b", text):
            return False
        if any(
            pos == number and re.search(rf"\b{word} (?:one|reminder|item|row)\b", text)
            for word, pos in ordinal.items()
        ):
            return False
    from assistant.tools import reminders

    try:
        row = reminders._named(args.get("reminder_id"), args.get("number"))
    except Failure:
        return True

    def terms(value: str) -> set[str]:
        return set(re.findall(r"[a-z]{3,}", value.casefold())) - {
            "the",
            "and",
            "for",
            "with",
            "this",
            "that",
            "one",
            "reminder",
            "from",
            "tomorrow",
            "today",
            "later",
            "instead",
            "now",
        }

    different = terms(row["text"]) - terms(prior["text"])
    return not bool(terms(text) & different)
