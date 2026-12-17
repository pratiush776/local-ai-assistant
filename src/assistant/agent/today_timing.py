"""Answer current-window questions from the same read that powers Today.

The model can discuss a plan. For a direct question about the opening, the
tool has already done all the work, including the finish and time remaining.
"""

import json
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime

from assistant.conversations.record import Entry
from assistant.tools import when

from . import chat_intent

# Match whole questions. Specific tasks, another date, planning, edits and
# other requests still need the normal tool menu.
_NEXT = r"(?:my |the |our )?next (?:event|commitment|thing|item)"
_NOW = (
    rf"(?:(?:right )?now|before {_NEXT}|(?:in|with) (?:this|the) (?:gap|opening|time))"
)
_WINDOW = re.compile(
    rf"(?:how (?:much (?:free )?time|many minutes|long) (?:do (?:i|we) have|have i got|is (?:there|left))"
    rf"(?: (?:free|available|left))?(?: (?:{_NOW}|(?:until|till) {_NEXT}))?"
    rf"|how long (?:until|till|before) {_NEXT}|how long am i free(?: (?:for|right now))?)"
)
_IDEA = re.compile(
    rf"(?:can|could) i (?:do (?:something|anything)|fit (?:something|anything) in) {_NOW}"
    rf"|(?:what (?:(?:can|could|should) (?:i|we) (?:actually |still )?(?:do|fit in|squeeze in|get done)"
    rf"|(?:still )?fits?)|what's (?:a |one )?(?:good |useful )?(?:thing|activity) (?:i can |to )do) {_NOW}"
    r"|(?:do i have time for|can i fit in) (?:the |your )?(?:suggested activity|suggestion)(?: now)?"
)
_CHANGE = re.compile(
    r"what(?:'s| has)? changed(?: (?:this morning|today|overnight|since yesterday))?"
)
_START = r"if i start(?:ed)?(?: (?:it|that|this))? (?:right )?now"
_FINISH = re.compile(
    rf"(?:{_START},? )?"
    r"(?:(?:when|what time) (?:will|would|could) i (?:finish|be done)"
    r"|how (?:much time|many minutes) (?:will|would|do) i have (?:left|to spare)"
    r"|how (?:much (?:time|breathing room|buffer|margin)|many minutes) (?:would|will|does) (?:that|this|it) (?:give|leave)(?: me)?"
    r"|(?:will|would|does) (?:that|this|it) (?:still )?fit)"
    rf"(?: (?:after(?:ward|wards| that| it)?|{_START}))?"
    r"(?: before (?:my |the )(?P<event>[\w'-]+(?: [\w'-]+){0,3}))?"
)
_UNAVAILABLE = "I couldn’t verify the timing on Today. Please check the schedule."


def _view(raw: str) -> dict:
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _minutes(value: int) -> str:
    return "1 minute" if value == 1 else f"{value} minutes"


def _clock(stamp: str) -> str:
    return when.clock_time(datetime.fromisoformat(stamp))


def _plain(value: str) -> bool:
    # Tool text stays data. Never interpolate markup or a truncated name.
    return bool(re.fullmatch(r"[\w ’'.,:()&-]{1,200}", value))


@dataclass(frozen=True)
class Question:
    suggest: bool
    changes: bool
    previous: str | None = None
    before: str | None = None

    def answer(self, entries: Sequence[Entry], request_id: str) -> str:
        for entry in entries:
            if entry.kind != "tool" or entry.payload["request_id"] != request_id:
                continue
            tool = entry.payload
            if (
                tool["tool_name"] != "read_today"
                or tool["is_error"]
                or tool["ms"] is None
            ):
                break
            try:
                return self._render(_view(tool["result"]))
            except (KeyError, TypeError, ValueError, AttributeError):
                break
        return _UNAVAILABLE

    def _render(self, view: dict) -> str:
        free = view["free_minutes"]
        until = view["free_until"]
        if type(free) is int and free == 0:
            return "You have a commitment right now. I don’t see an opening to start anything."
        if type(free) is not int or free < 0 or not until:
            return "I can’t verify how much time you have before the next commitment."

        stop = _clock(until)
        next_item = next(
            (
                item
                for item in view["schedule"]
                if (item.get("leave_by") or item["start"]) == until
            ),
            None,
        )
        if not next_item:
            return _UNAVAILABLE
        if next_item.get("leave_by"):
            boundary = f"before you need to leave at {stop}"
        elif next_item["kind"] == "reminder":
            boundary = f"until your reminder at {stop}"
        else:
            boundary = f"before your next event at {stop}"
        line = f"You have {_minutes(free)} {boundary}."
        if self.changes:
            updates = [
                f["summary"]
                for f in view["brief"]
                if f.get("kind") == "update" and _plain(f["summary"])
            ]
            if (
                len(updates) == 1
                and next_item["title"] in updates[0]
                and stop in updates[0]
            ):
                line = f"You have {_minutes(free)} until then."
            news = (
                " ".join(updates) or "I don’t see a verified schedule change on Today."
            )
            line = f"{news} {line}"
        if not self.suggest:
            return line

        if self.before and self.before != next_item["title"]:
            return (
                line
                + " Your next commitment changed. Should I check the new opening instead?"
            )
        idea = view.get("suggested_now")
        if self.previous and (not idea or idea["activity"] != self.previous):
            return (
                line
                + " The earlier suggestion is no longer current. Would you like a fresh suggestion?"
            )
        if not idea or not idea.get("fits_now"):
            return line + " I don’t have a suggestion for this opening."
        finish = idea.get("finish_at")
        left = idea.get("minutes_left_after")
        if not finish or type(left) is not int or left < 0:
            return line + " I couldn’t verify a finish time for the suggested activity."
        label = idea["activity"]
        task = f"“{label}”" if _plain(label) else "The activity on Today"
        if self.previous:
            return (
                f"If you start {task} now, you’d finish at {_clock(finish)}. "
                f"That leaves {_minutes(left)} {boundary}."
            )
        return (
            f"{line}\n\n{task} takes {_minutes(idea['minutes'])}. "
            f"If you start now, you’d finish at {_clock(finish)} with {_minutes(left)} to spare."
        )


def question(
    text: str, entries: Callable[[], Sequence[Entry]], current: str
) -> Question | None:
    words = " ".join(text.casefold().replace("’", "'").split())
    if len(words) > 240:
        return None
    words = re.sub(
        r"^(?:ok(?:ay)?|so|hey|please)[, ]+(?:but )?", "", words.rstrip("!?.")
    )
    words = words.removesuffix(" please")
    parts = re.split(r"[,?.!]?\s+and\s+|[?.!]\s+", words)
    if all(
        _CHANGE.fullmatch(p) or _WINDOW.fullmatch(p) or _IDEA.fullmatch(p)
        for p in parts
    ):
        suggest = any(_IDEA.fullmatch(p) for p in parts)
        if suggest or any(_WINDOW.fullmatch(p) for p in parts):
            return Question(suggest, any(_CHANGE.fullmatch(p) for p in parts))
    follow = [_FINISH.fullmatch(p) for p in parts]
    if not all(follow):
        return None
    prior = chat_intent.previous_today(entries, current)
    if not prior:
        return None
    # The old answer can identify a task, never supply its times.
    old = _view(prior[0])
    idea = old.get("suggested_now")
    title = idea.get("activity") if isinstance(idea, dict) else None
    if (
        not isinstance(title, str)
        or not title
        or title.casefold() not in prior[1].casefold()
    ):
        return None
    before = None
    for match in follow:
        if match and (subject := match["event"]):
            schedule = old.get("schedule") or []
            if not schedule or not isinstance(schedule[0], dict):
                return None
            before = schedule[0].get("title")
            if not isinstance(before, str) or not re.search(
                rf"\b{re.escape(subject)}\b", before.casefold()
            ):
                return None
    return Question(True, False, title, before)
