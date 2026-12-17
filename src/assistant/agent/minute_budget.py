"""Check two sequential blocks against an explicit number of free minutes.

No calendar assumptions. A shortfall is certain even if the whole stated
window is free. Don't promise a fit without checking actual commitments.
"""

import re

from assistant.agent.number_words import VALUES


def _minutes(n: int) -> str:
    return f"{n} minute" + ("" if n == 1 else "s")


def shortfall(free: int, first: int, second: int) -> str | None:
    """Keep the first block intact when possible, defer the rest explicitly."""
    total = first + second
    if min(free, first, second) <= 0 or total <= free:
        return None
    explanation = (
        f"Both won’t fit. You need {_minutes(total)} and have {free}, "
        f"so you’re {_minutes(total - free)} short."
    )
    if first > free:
        return explanation + " Which task can you shorten or move?"
    spare = free - first
    which = "first " if first == second else ""
    plan = f" Start with the {which}{first}-minute block."
    if not spare:
        return explanation + plan + " Save the other task for later."
    return (
        explanation
        + plan
        + f" That leaves at most {_minutes(spare)} for the other task."
        " If it needs one uninterrupted block, save it for later."
    )


# Normalize only literal durations. An unrecognized qualifier keeps the
# ordinary conversation. No substitutions for arbitrary words in labels.
_DURATION = re.compile(
    r"\b(?:" + "|".join(VALUES).replace(" ", "[ -]") + r")(?=[ -]min(?:ute)?s?\b| to\b)"
)


def normalize_durations(text: str) -> str:
    """Normalize literal English durations before parsing explicit minute constraints."""
    text = re.sub(r"\bhalf an hour\b", "30 minutes", text)
    text = re.sub(r"\b(?:a quarter of an hour|a quarter hour)\b", "15 minutes", text)
    text = re.sub(r"\ban hour\b", "60 minutes", text)
    text = _DURATION.sub(lambda m: str(VALUES[m[0].replace("-", " ")]), text)
    # Carry minutes through “ten minutes to ... and another ten to ...”.
    return re.sub(
        r"(\b[1-9]\d{0,2} minutes (?:for|of|to) [a-z]+(?: [a-z]+){0,3} and )another ([1-9]\d{0,2}) to\b",
        r"\g<1>\2 minutes to",
        text,
    )


_MIN = r"([1-9][0-9]{0,2})[ -]min(?:ute)?s?"
_LABEL = r"[a-z]+(?: [a-z]+){0,3}"
_BUDGET = re.compile(
    rf"\bi(?: have| have got|'ve got) {_MIN}(?: (?:free|left|available))?"
    r"(?: before (?:my |the )?[a-z]+(?: [a-z]+)?)?\b"
)
# Accept both “20 minutes of reading” and “a 20-minute reading block”.
_TASK = rf"(?:an? )?{_MIN} (?:of |for )?({_LABEL})"
_PAIR = re.compile(rf"\b{_TASK},? (?:and |then |and then ){_TASK}\b")
_PRIORITY = re.compile(
    rf"({_LABEL}) (?:comes first|matters more|is (?:my |the )?priority)"
)
_PLAN = re.compile(
    r"(?:please )?(?:help me )?plan (?:this|it|that|the next hour|my time|"
    r"the time left|what's left|the rest(?: of (?:today|my day))?)"
    r"(?: so i can (?:do|fit in))?"
)
_CHECK = re.compile(
    r"(?:can i (?:fit|do|finish both)|how (?:can|should) i (?:split|use|divide) (?:my|the) time|will (?:it|this|that|both|they) (?:all )?fit|"
    r"(?:it|this|that) should (?:all )?fit,? right|does (?:it|that|this) (?:all )?fit)"
)
# Reject qualifiers, alternatives, repeated/overlapping work, other requests,
# or text that looks like an instruction instead of an activity.
_SKIP = re.compile(
    r"\b(?:or|each|every|per|during|while|simultaneously|together|overlap|including|"
    r"alternatively|about|maybe|roughly|approximately|up to|at least|at most|"
    r"not|except|unless|instead|if|only|less|more than|extra|another|without|"
    r"send|cancel|update|delete|schedule|remind|create|draft|move|book|check|"
    r"must|plus|additional|combined|simultaneous|at once|total|overlapping)\b"
)


def answer(text: str) -> str | None:
    """A standalone fit question or proposal, with no other task or constraint."""
    if len(text) > 400:
        return None
    text = " ".join(text.casefold().replace("’", "'").split())
    if not re.search(r"\b(?:minutes?|mins?|hour)\b", text):
        return None
    text = normalize_durations(text)
    text = re.sub(r"\bno need to (?:schedule|add) anything(?=[.!?;]|$)", "", text)
    # A lost part of the day adds no extra time to the stated budget.
    text = re.sub(
        r"^(?:(?:the|my) (?:morning|afternoon|evening) is (?:gone|over)|i lost (?:the|my) (?:morning|afternoon|evening))[.!] ",
        "",
        text,
    )
    if _SKIP.search(text):
        return None
    budgets = list(_BUDGET.finditer(text))
    if len(budgets) != 1:
        return None
    budget = budgets[0]
    text = text[: budget.start()] + "." + text[budget.end() :]
    priority = pair = None
    asked = False
    for part in re.split(r"[.?!;]+ *", text):
        part = part.strip(" ,")
        if not part:
            continue
        if _CHECK.fullmatch(part) or _PLAN.fullmatch(part):
            asked = True
            continue
        if priority is None and (rank := _PRIORITY.fullmatch(part)):
            priority = rank[1]
            continue
        if prefix := _PLAN.match(part) or _CHECK.match(part):
            asked = True
            part = part[prefix.end() :].strip(" ,")
        part = re.sub(r"^(?:for|i need|i want|i have to do) ", "", part)
        part = re.sub(r" before i (?:go|leave)$", "", part)
        if pair or not (pair := _PAIR.fullmatch(part)):
            return None
    if not asked or not pair or pair[2] == pair[4]:
        return None
    if any(
        re.search(
            r"\b(and|then|but|before|after|in|at|for|during|with|by|because|when)\b",
            label,
        )
        for label in (pair[2], pair[4])
    ):
        return None
    first, second = int(pair[1]), int(pair[3])
    if priority:
        if priority == pair[4] and "then" not in pair[0].split():
            first, second = second, first
        elif priority != pair[2]:
            return None
    return shortfall(int(budget[1]), first, second)
