"""Interpret a direct request to propose the remaining local day.

No tools or model calls. A clock value must have a unique reading within
its bounds. Only explicitly requested activities are eligible for estimates.
"""

import re
from datetime import datetime

from . import chat_intent, day_guidance, minute_budget
from .day_types import Fixed, Plan, Task

_CLOCK = r"(?:noon|[0-9]{1,2}(?::[0-9]{2})?(?: ?[ap]m)?)"
_RANGE = re.compile(rf"\b({_CLOCK}) *(?:–|—|-| to | until ) *({_CLOCK})\b")
_DEADLINE = re.compile(
    rf"\b(?P<role>until(?: i (?:leave|go)(?: at)?)?|(?:leave|depart|stop|finish|done|arrive|be there) (?:at|by)|starts? at) (?P<end>{_CLOCK})\b"
)
_CURRENT = re.compile(rf"\b(?:it's|it is|now it's|the time is) ({_CLOCK})\b")
_DURATION = re.compile(r"\b(\d{1,3})[ -]?(min(?:ute)?s?|m|h(?:ou)?rs?|hours?|h)\b")
_GOAL = re.compile(
    r"\b(?:goal is (?:to )?|to get closer to |working toward )([^.,;!?]+)"
)
_PRIORITY = re.compile(
    r"(?:\b(?:priority is|care most about|prioritize|focus on) (?:the |my )?([^.,;!?]+)"
    r"|(?:^|[.,;!?] )([\w-]+(?: [\w-]+){0,3}?) (?:comes first|first(?=[.,;!?]|$)|matters more|is (?:my |the )?priority)\b)"
)
# Never intercept other operations that accompany a plan, including steps
# phrased as direct requests in a different sentence.
_OPERATION = re.compile(
    r"(?:^|[.,;!?] |(?:and|then|you) )(?:please )?(?:book|schedule|put|add|set|send|change my|cancel|move|update|delete|save|create|remind|draft|email|search|research|open|look up|find|read|show)\b"
)
_TRIP = re.compile(r"\b(?:trip|travel|commute|drive|bus ride|journey|get there)\b")
_BREAK = re.compile(r"\b(?:lunch|break|rest|buffer|slack)\b")

_OMIT = re.compile(
    r"\b(?:no|skip|without|drop|forget|avoid|exclude|leave out|"
    r"(?:don't|do not|never) (?:include|add|schedule|plan|do|want)) "
    r"(?:a |the |my )?([^.,;!?]+)"
)

END_NEEDED = "What time does that commitment end?"
_AT = re.compile(rf"\bat ({_CLOCK})\b")
END_REPLY = re.compile(rf"(?:(?:it )?ends? (?:at )?|until |at )?({_CLOCK})[.!]?")
TIME_LEFT = "How much time do you have left today?"
_TIME_QUESTION = "What start and end times should I use, including AM or PM?"
_FIXED_QUESTION = "What exact time should I keep free for your fixed commitment?"
TASK_QUESTION = "Which activity should I put first in that time?"


class _Unclear(Exception):
    """One specific question for a request that falls inside this grammar."""


def _times(raw: str) -> list[int]:
    if raw == "noon":
        return [720]
    value = raw.replace(" ", "")
    suffix = value.endswith(("am", "pm"))
    hour, _, minute = (value[:-2] if suffix else value).partition(":")
    h, m = int(hour), int(minute or 0)
    if m >= 60 or h > 23 or (suffix and not 1 <= h <= 12):
        raise _Unclear(_TIME_QUESTION)
    if suffix:
        return [(h % 12 + (12 if value.endswith("pm") else 0)) * 60 + m]
    if h > 12 or hour.startswith("0"):
        return [h * 60 + m]
    return [h % 12 * 60 + m, h % 12 * 60 + m + 720]


def _span(match: re.Match, lower: int, upper: int) -> tuple[int, int]:
    pairs = [
        (a, b)
        for a in _times(match[1])
        for b in _times(match[2])
        if lower <= a < b <= upper
    ]
    # Infer a missing meridiem only for a single short interval.
    if len(pairs) > 1:
        pairs = [(a, b) for a, b in pairs if b - a <= 720]
    if len(pairs) != 1:
        raise _Unclear(_TIME_QUESTION)
    return pairs[0]


def _clean(label: str) -> str:
    label = re.sub(r"^(?:an? |my |the |full |work on )+", "", label.strip())
    return re.sub(r" (?:block|session)$", "", label)


def _before(text: str, index: int) -> str:
    return re.split(
        r"[.,!?;] | (?:and|then|except|around|with|including|have|need|want|for) ",
        text[:index].strip().rstrip(",.;!?:"),
    )[-1]


def _window(text: str, now: int) -> tuple[int, int, list[Fixed], bool]:
    """Separate the work window from commitments nested inside it."""
    current = _CURRENT.search(text)
    if current and not any(abs(now - t) <= 2 for t in _times(current[1])):
        raise _Unclear("Which current time should I use for the rest of your day?")
    spans = list(_RANGE.finditer(text))
    window = None
    fixed = []
    for match in spans:
        prefix = _before(text, match.start())
        if (
            not prefix
            or re.search(
                r"\b(?:day|today|morning|afternoon|evening|time|free|plan|available|track|start|now|plan me)(?: from)?$",
                prefix,
            )
            or prefix == "from"
        ):
            if window:
                raise _Unclear(_TIME_QUESTION)
            window = match
        else:
            fixed.append((match, prefix))

    deadlines = [
        m
        for m in _DEADLINE.finditer(text)
        if not any(r.start() <= m.start() < r.end() for r in spans)
    ]
    if len(deadlines) > 1 or (deadlines and window):
        raise _Unclear(_TIME_QUESTION)
    arrive = False
    if window:
        part = text[: window.start()]
        morning = re.search(r"\b(?:my|this) morning\b", part)
        pm = re.search(r"\b(?:my|this) (?:afternoon|evening)\b", part)
        begin, end = _span(window, 720 if pm else 0, 720 if morning else 1440)
    elif deadlines:
        limit = deadlines[0]
        options = [x for x in _times(limit["end"]) if now < x <= now + 720]
        if len(options) != 1:
            raise _Unclear(_TIME_QUESTION)
        begin, end = now, options[0]
        arrive = limit["role"].startswith(("arrive", "start", "be there"))
    else:
        raise _Unclear(_TIME_QUESTION)
    if now >= end:
        raise _Unclear("That window has passed. Until what time are you free now?")
    blocks = []
    for match, prefix in fixed:
        a, b = _span(match, begin, end)
        label = _clean(re.sub(r" (?:is|(?:is )?(?:fixed )?(?:at|from))$", "", prefix))
        blocks.append(Fixed(a, b, label or "Commitment"))
    remaining = _RANGE.sub("", _DEADLINE.sub("", _CURRENT.sub("", text)))
    if len(_AT.findall(remaining)) == 1 and len(_AT.findall(text)) == 1:
        raise _Unclear(END_NEEDED)
    if re.search(r"\b(?:at|by|from|until) \d|\b\d+:\d+|\b\d+ ?[ap]m\b", remaining):
        raise _Unclear(_FIXED_QUESTION)
    return max(begin, now), end, blocks, arrive


def _priority(text: str) -> str:
    found = _PRIORITY.search(text)
    return _clean(found[1] or found[2]) if found else ""


def _activity(text: str, duration: re.Match, focus: str) -> str:
    before = _before(text, duration.start())
    if not before.endswith("i need") and re.search(
        r"\b(?:takes?|needs?|lasts?|requires?|is)$", before
    ):
        label = before.rsplit(" ", 1)[0]
    else:
        label = re.split(
            r"[,.!?;:]| (?:then|and|before|after|from|at|until|with)\b",
            text[duration.end() :].strip(),
        )[0]
        label = re.sub(r"^(?:of|for|on|to) ", "", label)
        if not label:
            label = re.sub(r" (?:for|needs|takes)$", "", before)
    label = _clean(label)
    if label in {"i", "it", "that", "this", "i need", "i want", "i have", ""}:
        label = focus
    if (
        not label
        or re.match(r"^(?:and|or|but|before|then|after|by|until)\b", label)
        or not re.fullmatch(r"[\w '-]{1,65}", label)
    ):
        raise _Unclear(TASK_QUESTION)
    return label


def _work(
    text: str,
    previous: tuple[str, ...],
    start: int,
    end: int,
    blocks: list[Fixed],
    arrive: bool,
) -> tuple[list[Task], str, list[str]]:
    focus = _priority(text)
    goal = _GOAL.search(text)
    if not focus and re.search(
        r"\b(?:follow|use|keep|stick to) (?:the |our )?(?:latest |new |updated |revised )?(?:change|plan|correction)\b",
        text,
    ):
        # Use a recent explicit priority, never a past time, instruction or
        # unconfirmed suggestion. A newer correction must not revive an old one.
        for last in reversed(previous[-4:]):
            last = last.casefold()
            if day_guidance._QUOTED.search(last) or _OPERATION.search(last):
                break
            if re.search(
                r"\b(?:finished|done|completed|skip|dropped|changed|correction|change of plan)\b",
                last,
            ) or _priority(last):
                focus = _priority(last)
                break
        if focus and not goal:
            goal = next(
                (
                    m
                    for row in reversed(previous[-4:])
                    if not day_guidance._QUOTED.search(row)
                    and (m := _GOAL.search(row.casefold()))
                ),
                None,
            )

    tasks = []
    notes = []
    trip = 0
    early = 0
    for m in _DURATION.finditer(text):
        length = int(m[1]) * (60 if m[2].startswith("h") else 1)
        if not 0 < length <= 1440:
            raise _Unclear("How many minutes should each activity take?")
        label = _activity(text, m, focus)
        if _TRIP.search(label):
            if trip or not arrive:
                raise _Unclear("When do you need to arrive after the trip?")
            trip = length
        elif label == "early":
            early = length
        else:
            pause = bool(_BREAK.search(label))
            tasks.append(Task(label, length, kind="break" if pause else "work"))
    if early and not arrive:
        raise _Unclear("What time should I plan for your arrival?")
    if arrive and not early and re.search(r"\b(?:be|get there|arrive) early\b", text):
        early = 10
        notes.append("I’ve allowed 10 minutes for an early arrival.")
    if trip + early:
        if end - early - trip < start:
            raise _Unclear(
                "There’s too little time for that trip. Is the arrival time flexible?"
            )
        if early:
            blocks.append(Fixed(end - early, end, "Early arrival"))
        if trip:
            blocks.append(Fixed(end - early - trip, end - early, "Travel"))
            # A shorter version is a suggestion only when someone mentions
            # a full version and a departure would otherwise rule it out.
            if (
                len(tasks) == 1
                and "full " in text
                and tasks[0].minutes > end - start - trip - early
            ):
                t = tasks[0]
                tasks[0] = Task(t.label, t.minutes, minimum=min(10, t.minutes))
                notes.append("Only a shorter session fits before leaving.")

    if not any(t.kind == "work" for t in tasks):
        intention = re.search(r"\bi (?:want|need|plan) to ([^.,;!?]+)", text)
        labels = (
            [focus]
            if focus
            else (re.split(r" (?:and )?then ", intention[1]) if intention else [])
        )
        if not labels or any(not re.fullmatch(r"[\w '-]{1,55}", s) for s in labels):
            raise _Unclear(TASK_QUESTION)
        tasks[:0] = [
            Task(label, 30 if i == 0 and len(labels) > 1 else 45, minimum=10)
            for i, label in enumerate(labels)
        ]
        notes.append("The work lengths are suggestions.")
    if focus:
        named = [t for t in tasks if re.search(rf"\b{re.escape(focus)}\b", t.label)]
        if len(named) != 1:
            raise _Unclear("Which activity should take priority?")
        tasks.insert(0, tasks.pop(tasks.index(named[0])))
    # Declined items cannot turn into tasks just because they mention a
    # duration. Resolve an explicit contradiction with the user.
    omitted = [m[1] for m in _OMIT.finditer(text)]
    if any(
        _DURATION.match(skip)
        or any(re.search(rf"\b{re.escape(t.label)}\b", skip) for t in tasks)
        for skip in omitted
    ):
        raise _Unclear("Which activities should I keep in the plan?")
    for label, length in (("lunch", 30), ("break", 10), ("buffer", 10), ("slack", 10)):
        if any(re.search(rf"\b{label}s?\b", skip) for skip in omitted):
            continue
        if re.search(rf"\b{label}\b", text) and not any(
            label in x.label for x in (*tasks, *blocks)
        ):
            tasks.append(Task(label, length, kind="break"))
            notes.append(
                f"I’ve suggested {length} minutes of {label}."
                if label == "slack"
                else f"I’ve suggested a {length}-minute {label}."
            )
    return tasks, goal[1] if goal else "", notes


def add_end(original: str, reply: str) -> str | None:
    """Fill the missing end in one start-only commitment and reparse the whole request."""
    words = " ".join(original.casefold().split())
    match = END_REPLY.fullmatch(reply)
    if not match or len(_AT.findall(words)) != 1:
        return None
    return _AT.sub(lambda m: f"from {m[1]} to {match[1]}", words)


def reply_window(text: str, now: datetime) -> tuple[int, int] | None:
    """Carry only a simple time window through a request for a missing activity."""
    if not re.fullmatch(
        rf"plan my day (?:until {_CLOCK}|from {_CLOCK} (?:to|until) {_CLOCK})[.!]?",
        text.casefold(),
    ):
        return None
    try:
        start, end, _, _ = _window(text.casefold(), now.hour * 60 + now.minute)
    except _Unclear:
        return None
    return start, end


def relevant(text: str) -> bool:
    """Cheap check before asking the caller for recent user context."""
    if len(text) > 1500:
        return False
    text = " ".join(text.casefold().replace("’", "'").split())
    if _OPERATION.search(text) or re.search(
        r"\b(?:tomorrow|yesterday|next week|next month|tonight at midnight|(?:mon|tues|wednes|thurs|fri|satur|sun)day|\d{4}-\d{2}-\d{2})\b",
        text,
    ):
        return False
    # Test intent independently of the time phrase. Keep the full text
    # for validation so a refusal later in the request still counts.
    intent = re.sub(
        r"\b(get back on track|restart|reset|start again|recover) until ",
        r"\1. until ",
        text,
    )
    if day_guidance.excluded(text):
        return False
    return bool(day_guidance.select(intent) or chat_intent.proposal_scope(intent, None))


def parse(
    text: str, *, now: datetime, previous: tuple[str, ...] = ()
) -> Plan | str | None:
    """An explicit proposal, one clarifying question, or ordinary conversation."""
    if not relevant(text):
        return None
    text = " ".join(text.casefold().replace("’", "'").split())
    text = minute_budget.normalize_durations(
        re.sub(r"\b(?:a )?half (?:an )?hour\b", "30 minutes", text)
    )
    if not (
        _RANGE.search(text)
        or _DEADLINE.search(text)
        or _DURATION.search(text)
        or _CURRENT.search(text)
    ):
        if re.search(
            r"\b(?:restart|reset|get back on track|start again|recover)\b", text
        ):
            return TIME_LEFT
        return None
    if re.search(
        r"\b(?:or|maybe|roughly|about \d+|approximately|at least|at most|between \d+|overlap|simultaneously|instead of)\b",
        text,
    ):
        return "Which exact times and durations should I plan around?"
    if re.search(
        r"\b(?:\d+[ -]?(?:hours?|hrs?|h)(?: and)? ?(?:a half|\d+)|\d+[ -]?minutes? (?:\d+|and (?:a half|a quarter|\d+ minutes?)))",
        text,
    ):
        return "How many minutes should I use for each activity?"
    if re.search(
        r"\d[.,]\d|(?:before|after) (?:the |my )?(?:call|meeting|class|lunch)\b", text
    ):
        return "What exact times should I use for those blocks?"
    try:
        begin, finish, fixed, arrival = _window(text, now.hour * 60 + now.minute)
        tasks, goal, notes = _work(text, previous, begin, finish, fixed, arrival)
    except _Unclear as e:
        return str(e)
    return Plan(
        now.date(),
        begin,
        finish,
        tuple(tasks),
        tuple(sorted(fixed, key=lambda f: f.start)),
        goal,
        tuple(notes),
    )
