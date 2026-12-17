"""Experimental wording for direct requests to plan or recover a day.

Only pass the person's current message, after checking their preferences.
This module neither stores consent nor controls actions or tool access.
"""

import re

GUIDE = (
    "Speak plainly, without blame. Start with one small, concrete next step toward "
    "their bigger goal. Propose a few timed blocks around fixed commitments, with "
    "breaks and slack. Use their latest preferences and reported progress. After a "
    "setback, plan only the time left. If it won’t fit, say why, what to defer and "
    "when to stop or reassess. Where useful, set aside time to research a specific "
    "question or practice a skill and apply it. Cite only evidence you have. Never "
    "assume progress, claim monitoring or treat a proposal as permission to act."
)

# Favor missing a request over turning a quotation or a refusal into advice.
_QUOTED = re.compile(
    r"""["“”‘>\x60]|(?<!\w)'|\b(?:verbatim|translate|proofread|repeat|dictate|"""
    r"said|saying|that says|the following)\b"
)
_DECLINED = re.compile(
    r"\b(?:never mind|nevermind|scratch that|skip it|forget it|just listen|"
    r"(?:don't|do not)(?=$|[.!?,;])|"
    r"(?:no|without|skip|stop|(?:don't|do not|never)(?: want| need)?) "
    r"(?:(?:more|any|a) )?(?:advice|advising|advise|coach(?:ing)?|plans?|planning|schedule))\b"
)
_REQUEST = r"(?:^|[.!?,;—] )(?:please )?(?:(?:can|could|would|will) you (?:please )?)?"
_DAY = (
    r"(?:the rest of )?(?:today|tomorrow|(?:my|the) (?:day|morning|afternoon|evening)|"
    r"this (?:morning|afternoon|evening))"
)
_PLAN = re.compile(
    _REQUEST
    + r"(?:(?:help me |how should i )?(?:re-?plan|plan|structure|organize|map out|salvage) "
    + r"|(?:give me|suggest|make|build|propose) (?:me )?a (?:realistic |simple )?"
    + r"(?:plan|schedule) for )"
    + _DAY
    + r"(?=$|[.!?,;—]| (?:around|with|for|from|until|before|after|so|to|given|and|including|please)\b)"
)
_LOST_TIME = re.compile(
    r"\b(?:(?:doom)?scrolling|lost track of time|fell behind|got distracted|drifted off|"
    r"lost (?:the |my )?(?:morning|afternoon|hour|time))\b"
)
_RESTART = re.compile(
    _REQUEST + r"(?:help me |how (?:do|can|should) i )"
    r"(?:get back on track|start again|restart|reset|recover|replan|salvage today)"
    r"(?=$|[.!?,;—]| (?:now|today|please)\b)"
)


def excluded(words: str) -> bool:
    """Exclude quoted or declined coaching on whitespace-normalized input."""
    return bool(_QUOTED.search(words) or _DECLINED.search(words))


def select(text: str) -> str | None:
    """Return fixed guidance, never text from the request, or keep the default."""
    words = " ".join(text.casefold().replace("’", "'").split())
    if excluded(words):
        return None
    if _PLAN.search(words) or (_LOST_TIME.search(words) and _RESTART.search(words)):
        return GUIDE
    return None
