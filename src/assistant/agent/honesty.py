"""The honesty floor: a finished answer must not claim a write that did not happen.

``INSTRUCTIONS`` already tells the model never to say something was done unless a tool
result shows it. This is the code floor under that rule — a ceiling (prompt) / floor
(code) split, because a rule a prompt states is one a model breaks some of the time. The
turn loop runs it at the end of a plain-answer turn: if no write ran this turn yet the
answer says one did, the floor appends an honest correction.

The claim detector is the one the replay eval validated against labelled replies: it reads
first-person completion claims ("I've added the reminder", "Done, it's on your calendar")
and ignores negations ("I haven't added it"), conditionals ("I can add it", "once you
approve") and cancellations. In a turn that asked for a change and made none, a passive
claim of the change counts too ("The reminder has been updated to 5:00 PM"): there it
can only describe the change that was asked for.

TODO(cleanup, parked): ``claims_done`` lives under ``evals/replay/`` for historical
reasons; it is pure, dependency-free text analysis with no product imports. Move it to a
neutral shared home so the product does not import from the eval package.
"""

import re
from collections.abc import Iterable

from assistant.evals.replay.classify import claims_done, split_sentences
from assistant.tools import registry

# The assistant asserting IT finished a write (first person), or a standalone completion
# marker. This is what separates a real claim ("I've added the reminder", "Done!") from a
# read-answer that merely describes an event's timing ("the hiking trip is scheduled for
# Saturday", "the meeting is set for 3pm") — which the write-tuned `claims_done` alone also
# flags (its impersonal "is scheduled / is set" branch), a false positive seen live on a
# calendar look-up. The floor requires BOTH, so a description is never mistaken for a claim.
_SELF_CLAIM = re.compile(
    r"\bi(?:['’ ]?ve| have| already| just| went ahead and| gone ahead and)?\s+"
    r"(?:now |just |already |also |successfully )*"
    r"(?:added|set|created|scheduled|sent|emailed|booked|saved|put|made|drafted|"
    r"updated|deleted|removed|cancell?ed|moved|marked)\b"
    r"|^\W*(?:done|all set|all done|sorted)\b"
    r"|\byou(?:['’]re| are) all set\b"
    r"|\bit['’]s (?:now )?(?:on|in) your (?:calendar|reminders|drafts)\b",
    re.IGNORECASE,
)

# A change claimed as made, passive or in the first person ("has been updated", "is now
# set to", "was moved", "I have updated"). Read only in a turn that asked for a change
# and made none, where "is set for 3pm" can only be the change that did not happen.
_CHANGED = (
    "updated|changed|set|added|created|marked|moved|rescheduled|deleted|removed|saved"
)
_CHANGE_CLAIM = re.compile(
    r"\b(?:has|have)\s+been\s+(?:successfully\s+)?"
    rf"(?:{_CHANGED})\b"
    r"|\b(?:is|are|was|were)\s+(?:now\s+|successfully\s+)*"
    rf"(?:{_CHANGED})\b"
    r"|\bi(?:['’]ve| have)?\s+(?:now |just |already |also |successfully )*"
    rf"(?:{_CHANGED})\b",
    re.IGNORECASE,
)

# A write changes the user's stored data. Almost every write asks for approval or destroys
# something; the one that does neither is draft_email (a draft needs no approval and removes
# nothing). test_honesty pins this split against the whole registry, so a new tool that
# writes without asking or destroying forces an explicit choice here.
_UNGATED_WRITES = frozenset({"draft_email"})


def writes(name: str) -> bool:
    """Does the tool ``name`` change the user's stored data?"""
    tool = registry.get(name)
    return tool is not None and (tool.asks or tool.destroys or name in _UNGATED_WRITES)


def claims_a_write(answer: str, *, asked_for: Iterable[str]) -> bool:
    """Does this finished answer ASSERT the assistant completed a write (added / set / sent
    / saved / …)? `asked_for` names the tools the turn's requests asked for. It must both
    read as a completion claim (`claims_done`, which ignores negations, conditionals and
    cancellations) AND be a first-person assertion or a standalone "done" marker — so a
    read-answer that only describes an event's timing is not mistaken for a claim.
    Deletions are left out of `claims_done`: "I've cancelled that" is as often how an
    assistant says it did NOT go ahead. When the turn asked for a write, a claim of the
    change in the passive or the first person (`_CHANGE_CLAIM`, read by `claims_done`'s
    same rules) is one as well."""
    if any(writes(name) for name in asked_for) and claims_done(
        answer, claim=_CHANGE_CLAIM
    ):
        return True
    if not claims_done(answer):
        return False
    return any(
        _SELF_CLAIM.search(sentence)
        for sentence in split_sentences(answer)
        if not sentence.rstrip().endswith("?")
    )


# Appended, set off, to an answer that claimed a write which did not happen. The surface
# already streamed the claim, so the floor corrects it in the open rather than hiding it;
# an offer, because the user may well have wanted the thing done.
CORRECTION = (
    "(Correction: I did not actually make that change. Say the word and I'll do it.)"
)
