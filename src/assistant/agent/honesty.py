"""The honesty floor: a finished answer must not claim a write that did not happen.

The instructions (`assistant.agent.top`) already tell the model never to say something was
done before the tool has answered. This is the code floor under that rule — a ceiling (prompt) / floor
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

from assistant import apps
from assistant.agent import snapshot
from assistant.conversations.record import Entry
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


def writes(name: str) -> bool:
    """Does the tool ``name`` change the user's stored data?"""
    tool = registry.get(name)
    return tool is not None and (tool.asks or tool.destroys)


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
    answer = _QUOTE.sub("", answer)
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


def verified_tab_reply(answer: str, own: list[Entry]) -> bool:
    """A leading "Done" can acknowledge navigation alone.

    Require a matching, purely navigational request and a fresh tool snapshot.
    Never treat the initial screen or an attempted write as evidence of success.
    """
    user = next((e.payload for e in own if e.kind == "user"), None)
    results = [e.payload for e in own if e.kind == "tool"]
    if (
        not user
        or user.get("attachments")
        or not results
        or any(r["tool_name"] != "screen" or r["is_error"] for r in results)
    ):
        return False
    seen = snapshot.latest_in(own, own[-1].turn_id)
    if (
        not seen
        or seen.source != "tool"
        or seen.request_id != results[-1]["request_id"]
        or seen.app not in apps.PROVIDERS
        or seen.open
        or not seen.what
        or seen.what.q
    ):
        return False
    provider = apps.PROVIDERS[seen.app]
    tab = provider.tabs.get(seen.what.tab)
    description = provider.labels.get(seen.what.tab)
    if not tab or not description:
        return False
    name, target = re.escape(provider.title), re.escape(tab)
    if not re.fullmatch(
        rf"(?:please )?(?:open {name},? (?:and |then |and then ))?"
        rf"(?:show(?: me)?|switch to|go to|open) (?:the )?{target} tab[.!?]?",
        " ".join(user["text"].split()),
        re.IGNORECASE,
    ):
        return False

    header, _, rest = answer.strip().partition("\n")
    count = len(seen.rows)
    label = re.escape(description)
    if not re.fullmatch(
        rf"done[ ,!.—–-]+{name} is (?:now )?open on the {target} tab"
        rf"(?:, showing {count} {label})?[.:!]?",
        header,
        re.IGNORECASE,
    ):
        return False
    # Permit a numbered list after the verified heading, never additional
    # narration or an assertion of a change embedded in one of the rows.
    rows = rest.strip().splitlines()
    return not rows or (
        len(rows) == count
        and all(row.startswith(f"{n}. ") for n, row in enumerate(rows, 1))
        and not claims_done(rest, deletion=True)
        and not re.search(
            rf"\b(?:i|we|{_CHANGED}|drafted|sent|archived|starred|emailed)\b",
            rest,
            re.IGNORECASE,
        )
    )


# Appended, set off, to an answer that claimed a write which did not happen. The surface
# already streamed the claim, so the floor corrects it in the open rather than hiding it;
# an offer, because the user may well have wanted the thing done.
CORRECTION = (
    "(Correction: I did not actually make that change. Say the word and I'll do it.)"
)


# Mail's Send is a button for the person. The standard chat tools can only
# write drafts. They cannot edit an original document either. A successful
# write to another record is no evidence of either of those actions.
_FIRST_PERSON = r"^(?:(?:done|okay|ok|yes|sure)[,!. ]+)?i(?:['’]ve| have)? (?:already |just |now |successfully )*"
_SENT = re.compile(
    _FIRST_PERSON + r"(?:emailed|sent (?:an? |the |your |that |this )?"
    r"(?:e-?mail|message|reply|draft))\b",
    re.IGNORECASE,
)
_ORIGINAL = r"(?:the |your |this |that )?(?:[\w-]+ ){0,2}(?:file|document|pdf)"
_ADDED = r"(?:added|inserted|appended) [^.!?]{1,100} (?:in|to|into)"
_EDITED = re.compile(
    _FIRST_PERSON
    + rf"(?:(?:edited|rewrote|modified|updated|changed|revised) {_ORIGINAL}|"
    rf"{_ADDED} {_ORIGINAL}|"
    rf"(?:found|opened|read|located) {_ORIGINAL} and {_ADDED} it)"
    r"(?=$|[.,!]| (?:by|to include|with|itself|directly|as requested)\b)",
    re.IGNORECASE,
)
_QUOTE = re.compile(
    r'(?m)^>.*$|“[^”]*”|"[^"]*"|(?<!\w)‘[^’]*’|'
    r"(?<!\w)'[^']*'(?!\w)|\x60[^\x60]*\x60"
)


def other_writer() -> bool:
    """An additional writing extension can change what the assistant can do."""
    return any(
        t.source and t.name != "mark_emails" and (t.sends or t.asks or t.destroys)
        for t in registry.TOOLS
    )


def unsupported_claim(answer: str) -> str | None:
    """An explicit claim about what I did, not a question or quoted words."""
    text = _QUOTE.sub("", answer)
    if claims_done(text, claim=_SENT) and not other_writer():
        return (
            "Correction — I didn't send an email. Only you can send a draft from Mail."
        )
    if claims_done(text, claim=_EDITED) and not other_writer():
        return "Correction — I can't change the original document. I can suggest edits here."
    return None
