"""Small, optional trials for reviewed advice, never claims about the outcome.

The public finding and personalized step have already been checked together.
These are suggestions for testing that step. Nothing is fetched, inferred by
a model or changed on the owner's behalf when a finding is read.
"""

import re

from . import investigation_evidence
from .findings import Practice, Source, WebNote
from .investigation_topics import TOPICS

_CHORD = r"[A-G][#♯b♭]?(?:maj|min|sus|dim|aug|add|m)?\d{0,2}"
_PAIR = re.compile(
    rf"(?<![\w/#♯♭])({_CHORD})\s*(?:-?to-?|and|then|→|[-–]+>?)\s*({_CHORD})(?![\w/#♯♭])"
)
_CHANGE = r"chang\w*|switch\w*|transitions?|shift\w*|alternat\w*|mov\w*"
_COPY = r"cop(?:y|ies|ying|ied)|back[ -]?ups?|back (?:them |it )?up"
_DRIVE = r"(?:external|spare|second|separate|portable|usb|flash)(?: hard)? drive"
_FADE = r"fad(?:e[ds]?|ing)"
_CROSSFADE = rf"cross[ -]?{_FADE}"
_OVERLAP = r"overlap\w*|(?:partly|partially) (?:hid\w*|cover\w*|obscur\w*)"
_SIZE = r"smaller|larger|bigger|sizes?"


def _mentions(pattern: str, text: str) -> bool:
    return bool(re.search(rf"\b(?:{pattern})\b", text, re.IGNORECASE))


def _available(resource: str, local: str) -> bool:
    """A wish, a publisher's example or someone else's gear is insufficient."""
    # Another permitted note may supersede access without repeating
    # the adjective, e.g. "that drive is locked away".
    short = "drive" if resource == _DRIVE else resource
    if _mentions(
        rf"(?:{short}|it) (?:is |was |has been )?(?:still )?"
        r"(?:locked (?:away|up|in)|out of reach|at (?:the )?repair shop|"
        r"back (?:home|at the shop)|left (?:at|in)|in for repairs)"
        rf"|(?:left|forgot|lost|returned|lent) (?:my |the |that )?(?:{resource}|{short})"
        rf"|(?:can['’]t|cannot) (?:use|reach|get to|access) (?:my |the |that )?(?:{resource}|{short})",
        local,
    ):
        return False
    found = False
    for sentence in re.split(r"[.!?](?!\s*[Ii]t\b)", local):
        if not _mentions(resource, sentence):
            continue
        if _mentions(
            r"no|not|never|without|\w+n['’]t|lost|missing|broken|unavailable|"
            r"full|failed|read[ -]only|borrowed|returned|lent|avoid|dead",
            sentence,
        ):
            return False
        found |= _mentions(
            r"(?:my|our|(?:i have|i['’]ve got|^(?:i )?found|i own)(?: an?| the| my)?)"
            rf"(?: little| small| spare| old| new| working| digital)* (?:{resource})"
            rf"|(?:{resource}) (?:is )?(?:available|ready|works|working)",
            sentence.strip(),
        )
    return found


def _guitar(local: str, step: str) -> Practice | None:
    if not _mentions(r"guitar|chords?", local):
        return None
    pair = _PAIR.search(step)
    if not pair:
        return None
    first, second = pair.groups()
    # Use the direction of the change in the owner's note, even if the
    # application step lists the two chords in the opposite order.
    changes = {
        (a, b) for a, b in _PAIR.findall(local) if {a, b} == {first, second} and a != b
    }
    if len(changes) != 1:
        return None
    first, second = changes.pop()
    if _mentions("metronome", step) and not _mentions(
        "without (?:using )?(?:a |the |your )?metronome|metronome-free", step
    ):
        if not _available("metronome", local):
            return None
        return Practice(
            start=f"Set a slow beat on your metronome. Play {first} on one click and {second} on the next.",
            check=f"Does {second} ring clearly on that next click, without a pause?",
            blocked="Would counting the two beats aloud work for you instead?",
            adjust="If you miss the click, slow the metronome down and repeat just the change.",
        )
    return Practice(
        start=f"Count “one, two” slowly and evenly. Play {first} on “one” and {second} on “two.”",
        check=f"Can you hear a clear {second} on “two” without stretching the count?",
        adjust="If you pause, count both beats more slowly and try just that change again.",
    )


def _photos(local: str, step: str) -> Practice | None:
    if not (
        _mentions(r"photos?|photographs?|pictures?|images?", local)
        and _mentions(_COPY, step)
        and _mentions(_DRIVE, step)
        and _available(_DRIVE, local)
    ):
        return None
    return Practice(
        start="Copy just one photo into a new, empty folder on the separate drive. Leave the original in place.",
        check="Open the copy from the drive. That checks just one photo. If it matches and there’s room, copy the rest. Compare file counts and open each copy beside its original. For exact backups, use a file comparison tool to check each file byte for byte.",
        adjust="Keep the originals. If there’s room, recopy the set to a fresh folder, reopen the copies and repeat the checks there. Use only the verified folder.",
        criteria="Each copied photo must match its own original. A duplicate or wrong image is a failure. Matching totals alone are inconclusive.",
        success="If each copy matches its original, that check is done. Keep the originals in place.",
        blocked="Leave the originals in place. Pause the transfer until you have a writable drive with room for a fresh copy.",
        check_set=True,
        clarify="Compare the file names first. If one is missing, keep the originals and retry the set in a fresh folder when there’s room. If the names match, does each copy show the same picture as its original?",
    )


def prepare(
    topic: str,
    goal: str,
    notes: list[str],
    note: WebNote,
    links: list[Source],
    *,
    model: str | None = None,
) -> Practice | None:
    """Offer a trial only for a technique shared by the two reviewed excerpts."""
    subject = TOPICS.get(topic)
    if not subject or not investigation_evidence.valid_review(
        subject, goal, notes, note, links
    ):
        return None
    local = ". ".join([goal, *notes])
    step = note.next_step
    guidance = [note.insight, *(s.text for s in links)]

    def shared(technique: str) -> bool:
        # “Avoid clicks” is compatible with a crossfade. “Avoid using
        # crossfades” is not a recommendation to try one.
        reject = (
            r"(?:avoid|never|no|do not|don['’]t|instead of) (?:want to )?"
            rf"(?:(?:use|using|try|trying|apply|applying) )?(?:a |an |the )?(?:{technique})"
        )
        return all(_mentions(technique, text) for text in guidance) and not any(
            _mentions(reject, text) for text in [*guidance, step, local]
        )

    if topic == "guitar" and shared("chords?") and shared(_CHANGE):
        return _guitar(local, step)
    if topic == "photos" and shared(_COPY):
        return _photos(local, step)
    if topic == "drawing" and _mentions(r"draw\w*|sketch\w*|depth|perspective", local):
        if shared(_OVERLAP) and _mentions(_OVERLAP + "|in front of|behind", step):
            return Practice(
                start="In a small sketch, draw the front shape in full. Stop the lines of the shape behind it at the front edge.",
                check="Can you tell which shape is closer from the outlines alone?",
                adjust="If the edges just touch, overlap them a little more and check again from a step back.",
            )
        if shared(_SIZE) and _mentions(_SIZE, step):
            return Practice(
                start="Sketch the same object twice side by side. Make one smaller and leave the details out.",
                check="Does the smaller one look farther away?",
                adjust="If they still look level, try a bigger difference in size in a fresh sketch.",
            )
    if topic == "audio" and _mentions(r"clips?|audio|recordings?|sound|edits?", local):
        # Reuse a single explicitly located cut. An ambiguous list, a
        # negative or a mere guess is not a reason to name the sounds.
        joins = {
            match[1]
            for sentence in re.split(r"[.!?]", local)
            if not _mentions(r"maybe|might|not|wrong|instead|\w+n['’]t", sentence)
            and (
                match := re.search(
                    r"\b(?:click|join|edit|cut|jump|gap)(?: is)? (between the [a-z]+(?: [a-z]+)? and the [a-z]+(?: [a-z]+)?)$",
                    sentence.strip(),
                    re.IGNORECASE,
                )
            )
        }
        where = next(iter(joins)) if len(joins) == 1 else "at that cut"
        if shared(_CROSSFADE) and _mentions(_CROSSFADE, step):
            start = f"On a copy, preview a short crossfade {where}. Let the first clip fade out as the next fades in."
        elif shared(_FADE) and _mentions(_FADE, step):
            start = f"On a copy, preview a short fade {where}. Play from just before the cut to just after it."
        else:
            return None
        artifact = "click" if _mentions("clicks?|clicking", local) else "jump"
        return Practice(
            start=start,
            check=f"Listen with and without the fade. Is the {artifact} gone, with the end of one sound and the start of the next still clear?",
            criteria=f"The {artifact} at the join must be gone AND both sounds intact. Either defect remaining is a failure.",
            success=f"If the {artifact} is gone and both sounds are clear, that’s a good place to stop. Keep the edited copy separate from the original.",
            blocked="Keep the original untouched. What editing controls do you have available?",
            clarify=f"Try listening in a quieter spot before changing the copy. Can you still hear the {artifact} at the join?",
            diagnose=f"What still sounds wrong at the cut, the {artifact} itself or part of a sound getting cut off?",
            retries={
                "clipped": (
                    "Part of either sound is cut off or obscured.",
                    "Shorten the fade a little on the working copy. Play across the cut again to check that both sounds come through in full.",
                ),
                "rough": (
                    "Both sounds are intact but a noise or jump remains at the join.",
                    f"Try a slightly longer fade on the working copy. Listen for the {artifact} again and make sure both sounds stay clear.",
                ),
            },
            adjust=f"If you lose part of either sound, shorten the fade. If both are clear but the {artifact} remains, try a slightly longer fade on the copy. Listen again.",
        )
    return None


def valid(
    practice: Practice,
    topic: str,
    goal: str,
    notes: list[str],
    note: WebNote,
    links: list[Source],
) -> bool:
    """Arbitrary saved text cannot add instructions to an approved trial."""
    return isinstance(practice, Practice) and practice == prepare(
        topic, goal, notes, note, links
    )
