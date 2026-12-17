"""Distinguish ambiguous reports from work on a different active project."""

import re

from . import investigate, update_review, week_reply
from .findings import Finding

_INDIVIDUAL = re.compile(r"\b(?:i|me|my|myself)\b", re.IGNORECASE)
_GROUP = re.compile(
    r"\b(?:we|one of us|between us|either of us|one of them)\b", re.IGNORECASE
)
# A joint subject and a single result don't identify the performer. Keep
# "Pat and I" together, but don't treat "Pat helped and I finished" as joint.
_JOINT = re.compile(
    r"(?:^|[.!?,;]\s*|\bbetween\s+)"
    r"(?:(?:[\w’'-]+|my \w+) and (?:I|me)|(?:I|me) and [\w’'-]+)\b",
    re.IGNORECASE,
)
_ONE_RESULT = re.compile(
    r"\b(?:(?:only|just) one|a single|one (?:of|between|for) (?:us|both))\b",
    re.IGNORECASE,
)
_ALTERNATIVE = re.compile(
    r"\b(?:one|either) of (?:the |my |our |those |these )?(?:two |both )?\w+\b"
    r"|\bone \w+.{0,70}\b(?:other|second|another)\b",
    re.IGNORECASE,
)
_PARTIAL = re.compile(
    r"\b(?:not done|not finished|only started|halfway|left to|still (?:missing|pending|unfinished)|"
    r"(?:i|we) (?:did not|have not|didn['’]t|haven['’]t)|"
    r"\w+ (?:more )?to go|still have .{1,45} to \w+)\b",
    re.IGNORECASE,
)


def assess(item: Finding, message: str, others: list[str], *, model: str | None) -> str:
    if not others:
        return "keep" if update_review.eligible(item, message, model=model) else "open"
    if not (
        item.record
        and item.kind == "investigation"
        and item.sources
        and not item.web
        and not any(s.url for s in item.sources)
        and update_review.valid_text(message)
    ) or _PARTIAL.search(message):
        return "open"
    if issue := _scope_issue(item, message, others):
        return issue
    return (
        "keep"
        if update_review.eligible(item, message, model=model, completion_only=True)
        else "open"
    )


def _scope_issue(item, message, others):
    goal = item.sources[0].text
    words = investigate._terms(message)
    # Match past-tense verbs from project titles (packed, tuned).
    for term in list(words):
        if term.endswith("ed"):
            words.update((term[:-1], term[:-2]))
    selected = investigate._terms(item.summary.partition(" · ")[0])
    subject = selected | investigate._terms(goal)
    if not words & subject:
        # A short answer can name the other card without repeating the
        # shared noun. Never let the model attach that answer to this card.
        if any(words & investigate._terms(title) for title in others):
            return "open"
        return None
    # "X and I" does not identify the performer if the report ultimately
    # credits only an unnamed member of the group.
    individual_goal = _INDIVIDUAL.search(goal)
    if individual_goal and (
        (
            re.search(r"\b(?:one|either) of (?:us|them)\b", message, re.IGNORECASE)
            and not re.search(
                r"[.!]\s+i (?:did|was|finished|completed|led)\b", message, re.IGNORECASE
            )
        )
        or (_GROUP.search(message) and not _INDIVIDUAL.search(message))
        or (
            _ONE_RESULT.search(message)
            and _JOINT.search(message)
            and not _INDIVIDUAL.search(_JOINT.sub("", message))
        )
    ):
        return "who"
    # In “one parcel ... the other”, parcel describes a category. A shared
    # verb in the original question cannot identify a particular project.
    named = investigate._terms(
        re.sub(r"\b(?:one|the other|another) (\w+)\b", "", message, flags=re.IGNORECASE)
    )
    for title in others:
        rival = investigate._terms(title)
        if _ALTERNATIVE.search(message) and not named & (selected ^ rival):
            return "which"
        if words & (selected - rival):
            continue
        if words & (rival - subject):
            # A helper can be doing the other job in a separate clause.
            # A bare reference to the rival, or naming it in my own
            # action, cannot confirm the selected project.
            clauses = re.split(r"[,!.]\s+|\s+and\s+", message, flags=re.IGNORECASE)
            if any(
                investigate._terms(c) & (rival - subject)
                and (_INDIVIDUAL.search(c) or len(c.split()) <= 3)
                for c in clauses
            ):
                return "open"
        if words & selected & rival and not words & (selected ^ rival):
            return "which"
    return None


def clarified_text(item, others, prior, reply):
    """Rebuild one clarification from both visible turns. Never save a bare yes."""
    if (
        not prior
        or not item.record
        or not item.sources
        or not others
        or not update_review.valid_text(prior)
    ):
        return reply
    issue = _scope_issue(item, prior, others)
    if issue not in ("who", "which") or _PARTIAL.search(prior):
        return reply
    if "?" in reply or not week_reply._comparison_question(reply):
        return reply
    if issue == "who" and not _INDIVIDUAL.search(reply):
        return reply
    if issue == "which":
        selected = investigate._terms(item.summary.partition(" · ")[0])
        alternatives = set().union(*(investigate._terms(name) for name in others))
        if not (investigate._terms(reply) & (selected - alternatives)):
            return reply
    combined = prior + (" " if prior.endswith((".", "!")) else ". ") + reply
    return combined if update_review.valid_text(combined) else reply


def clarification(item: Finding, others: list[str], result: str) -> str:
    name = item.summary.partition(" · ")[0]
    if result == "who":
        return f"For “{name}”, did you do the main part yourself or did someone else?"
    if result == "which":
        if len(others) == 1:
            return f"Which project do you mean, “{name}” or “{others[0]}”?"
        return "Which project do you mean?"
    return ""
