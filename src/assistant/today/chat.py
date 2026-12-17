"""Read a shared plan for standalone day questions. No writes in chat."""

import re
from dataclasses import dataclass
from datetime import time
from pathlib import Path

from assistant.agent import day_coach
from assistant.tools import when

from .contract import Problem
from .service import access

_READ = re.compile(
    r"(?:(?:what(?:'s| is| was)|show(?: me)?|tell me|read(?: me)?|recap|summarize|walk me through) "
    r"(?:(?:my|our|the) )?(?:(?:saved|accepted|current|agreed|approved|daily) )?"
    r"(?:(?:today|tomorrow)'s )?(?:day plan|plan|goal|priority|focus|first step|next step|main task)"
    r"(?: (?:for )?(?:today|tomorrow|the day|right now))?"
    r"|what (?:did (?:i|we) (?:agree|commit|decide|plan|choose) (?:to|on)(?: (?:do|work on|finish|focus on))?"
    r"|did (?:i|we) (?:agree|decide) i(?:'d| would| should) (?:do|work on|finish|focus on)"
    r"|am i (?:working|focusing) on|should i (?:do|work on|focus on) (?:first|next))"
    r"(?: (?:for )?(?:today|tomorrow))?"
    r"|what should i (?:do|work on|focus on) (?:today|tomorrow)"
    r"|what(?:'s| is) (?:next|left) (?:in|on|for) (?:my |the )?(?:(?:today|tomorrow)'s )?(?:plan|day)"
    r"|why (?:did (?:i|we|you) (?:choose|pick|schedule|plan) (?:this|that) (?:time slot|day plan|goal|plan)|(?:this|that) (?:plan|goal)))"
)
_HELP = re.compile(
    r"(?:(?:can|could|would) you )?(?:help me (?:get started (?:on|with)|start|break down)|"
    r"how (?:do|can|should) i (?:start|get started (?:on|with)|break down)|give me (?:a|one) (?:tiny |smaller |small )?(?:first )?step for) "
    r"(?:my |the )?(?:today's |accepted |saved )?(?:goal|day plan|plan|task|focus|first step|priority)(?: (?:for )?today)?"
)
_RECOVER = re.compile(
    r"(?:i (?:lost|missed) (?:the |my )?morning[,!. ]+i haven't started|"
    r"(?:(?:i (?:lost|missed) (?:the |my )?morning|i(?:'m| am) behind|i haven't started)"
    r"[,!. ]+)?(?:what (?:can (?:i|we) still (?:do|fit)|still fits)(?: (?:today|before i leave))?"
    r"|(?:help me )?(?:replan|salvage|recover|reset) (?:the rest of )?(?:today|my day|my plan)|help me get back on track))"
)


def _label(text: str) -> str:
    return re.sub(r"([\\\x60*_\[\]<>~|])", r"\\\1", text)


def _at(t: str) -> str:
    return when.clock_time(time.fromisoformat(t))


@dataclass(frozen=True)
class Start:
    revision: int
    day: str
    step: str
    activity: str
    goal: str

    @property
    def prompt(self) -> str:
        return day_coach.prompt(self.activity, self.goal)

    def answer(self, candidate: str | None) -> str:
        line = day_coach.first_step(self.activity, self.goal, candidate)
        return f"Your first step is “{_label(self.step)}”." + (
            f" {line}" if line else ""
        )


def lookup(text: str, path: Path) -> str | Start | None:
    words = (
        " ".join(text.lower().replace("’", "'").split())
        .rstrip(".?!")
        .removeprefix("please ")
    )
    with_reason = words.endswith(" and why")
    if with_reason:
        words = words.removesuffix(" and why").rstrip(",?")
        if not _READ.fullmatch(words):
            return None
    if "today" in words and "tomorrow" in words:
        return None
    help_start = bool(_HELP.fullmatch(words))
    recover = bool(_RECOVER.fullmatch(words))
    if not (help_start or recover or _READ.fullmatch(words)):
        return None
    tomorrow = "tomorrow" in words
    try:
        day = access(path, offset=int(tomorrow), existing_only=True, suggest=recover)
    except Problem as exc:
        return str(exc)
    if not day:
        return None
    which = "tomorrow" if tomorrow else "today"
    if not day.accepted:
        if day.proposal:
            return f"Your plan for {which} is still a preview. Open Today to review it before accepting."
        if day.seed:
            return f"Your check-in suggested “{_label(day.seed.outcome)}” for {which}. You haven’t accepted a plan yet."
        return f"There’s no accepted plan for {which}. You can make one in Today."
    saved = day.accepted
    intent = saved.intent
    task = _label(intent.outcome)
    goal = _label(intent.goal)
    review = day.review
    if review and review.status in ("done", "partial"):
        status = "finished" if review.status == "done" else "partly finished"
        next_step = (
            f" Your suggested next step for tomorrow is “{_label(review.next_step)}”."
            if review.next_step
            else ""
        )
        return f"You marked “{task}” {status}.{next_step}"
    if not recover and day.accepted_stale:
        return f"Your goal is “{goal}”. The saved times need checking. Open Today to refresh the plan."
    if help_start:
        activity = (
            intent.first_step
            if day_coach.prompt(intent.first_step, intent.goal)
            else intent.outcome
        )
        start = Start(day.revision, day.date, intent.first_step, activity, intent.goal)
        return start if start.prompt else start.answer(None)
    if recover:
        assert day.suggestion
        saved = day.suggestion
    work = next(b for b in saved.blocks if b.kind == "work")
    window = f"{_at(work.start)} to {_at(work.end)}"
    reason = saved.reason.replace(work.start, _at(work.start))
    if words.startswith("why ") or with_reason:
        return f"“{task}” supports “{goal}”. {reason}"
    if recover:
        remaining = (
            f" That leaves {saved.remaining} minutes for later."
            if saved.remaining
            else ""
        )
        action = (
            "Review the open preview in Today before changing the plan."
            if day.proposal
            else "Open Today and choose Replan from now to review the change."
        )
        return f"You could work on “{task}” from {window}.{remaining} {action}"
    if review and review.status == "missed":
        return f"You marked “{task}” as missed. Open Today to check what can still fit."
    if not tomorrow and day.now >= work.end:
        action = (
            "check in or edit the plan"
            if day.now >= intent.end
            else "check in or replan"
        )
        return f"You planned “{task}” from {window} toward “{goal}”. I don’t know how far you got. Open Today to {action}."
    return f"Your focus for {which} is “{task}” from {window}. It supports “{goal}”. First step — {_label(intent.first_step)}"
