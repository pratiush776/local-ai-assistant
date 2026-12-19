"""Overlap long spoken turns at word boundaries and flag uncertain details.

No rewriting, tool selection or learning happens here. The UI can ask for
confirmation or offer an optional correction to a time or a visible name.
"""

import re
from difflib import SequenceMatcher

from . import stt
from .vad import RATE

# Re-read the last three seconds of each window with the next one. At normal
# speed the microphone drops committed samples while the user keeps speaking.
WINDOW = 12 * RATE * 2
STEP = 9 * RATE * 2
# A window can start mid-word. Give the recognizer the same quiet lead-in it
# gets from the detector, otherwise it can skip even complete words nearby.
_LEAD = bytes(300 * 32)
_ENDS_OPEN = re.compile(
    r"\b(?:a|an|the|and|or|but|so|to|for|at|in|on|by|with|about|from|until|"
    r"actually|instead|sorry|wait|um+|uh+|erm+|i mean|let me think|make that|"
    r"hang on|no wait|change that to|just a second)[.!?,…]*$",
    re.IGNORECASE,
)
_NEGATIONS = {"no", "not", "never", "stop", "cancel", "don't", "cannot", "without"}
_NUMBERS = set(
    "one two three four five six seven eight nine ten eleven twelve thirteen fourteen "  # noqa: SIM905
    "fifteen sixteen seventeen eighteen nineteen twenty thirty forty fifty sixty "
    "hundred thousand million zero first second third am pm noon midnight "
    "monday tuesday wednesday thursday friday saturday sunday tomorrow today".split()
)
# Homophones can be confidently decoded as ordinary words. Ask for a time
# check in scheduling context rather than substituting a guessed number.
_UNCLEAR_TIME = re.compile(
    r"\b(?:remind|reminder|schedule|alarm|appointment|reschedule|meeting)\b.*?"
    r"\b(?:today|tomorrow|(?:mon|tues|wednes|thurs|fri|satur|sun)day)"
    r"\s+(?P<heard>attend|ate|at (?:to|too|for|won))\b",
    re.IGNORECASE,
)
_TIME_OPTIONS = {
    "attend": "at ten",
    "ate": "at eight",
    "at to": "at two",
    "at too": "at two",
    "at for": "at four",
    "at won": "at one",
}
_ACTIONS = {"send", "email", "message", "delete", "remove", "cancel", "move", "archive"}


def unfinished(text: str) -> bool:
    """Give a correction, filler or unfinished clause a longer pause."""
    return text.endswith((",", "…", "...")) or bool(_ENDS_OPEN.search(text))


_QUESTION = re.compile(
    r"^(?:who|what|where|when|how|why|which|is|are|do|does|did|can you explain|tell me|name)\b",
    re.IGNORECASE,
)
_COMMAND = re.compile(
    r"\b(?:send|call|book|schedule|cancel|move|delete|add|save|edit|set|remind|change my|remember|forget)\b",
    re.IGNORECASE,
)


def complete_question(text: str) -> bool:
    """A short pause is enough for a complete question. Keep room for corrections."""
    return bool(
        text.endswith(("?", ".", "!"))
        and len(text.split()) >= 3
        and _QUESTION.match(text)
        and not _COMMAND.search(text)
        and not unfinished(text)
    )


def text_of(words: list[stt.Word]) -> str:
    return "".join(w.text for w in words).strip()


def _key(text: str) -> str:
    return re.sub(r"[^'\w]", "", text.casefold().replace("’", "'"))


def _join(left: list[stt.Word], right: list[stt.Word], seam: float) -> list[stt.Word]:
    """Prefer the nearest matching word in the overlap, then use aligned times.

    A time constraint on anchors preserves repeated words and corrections.
    Keep original punctuation and spaces except at the boundary.
    """
    anchors = [
        (abs(w.start - seam) + abs(w.start - v.start), i, j)
        for i, w in enumerate(left)
        if abs(w.start - seam) <= 1.3
        for j, v in enumerate(right)
        if abs(w.start - v.start) <= 0.32 and _key(w.text) == _key(v.text)
    ]
    if anchors:
        _, i, j = min(anchors)
        before, after = left[:i], right[j:]
    elif not right or right[0].start > left[-1].start + 0.32:
        # No overlap was recognized. Don't discard good speech at the edge.
        before, after = left, right
    else:
        before = [w for w in left if w.start < seam]
        after = [w for w in right if w.start >= seam]
    if before and after and not after[0].text.startswith(" "):
        first = after[0]
        after[0] = stt.Word(" " + first.text, first.start, first.confidence)
    return before + after


def transcribe(pcm: bytes, previous: list[stt.Word], offset: float) -> list[stt.Word]:
    """Resolve the newest rolling window. Also handle a backlogged final pass."""
    words = previous
    for start in range(0, len(pcm), STEP):
        at = offset + start / (2 * RATE)
        chunk = pcm[start : start + WINDOW]
        decoded = stt.decode(_LEAD + chunk, at - 0.3) if at else stt.decode(chunk, at)
        words = _join(words, decoded, at + 1.5) if words else decoded
        if start + WINDOW >= len(pcm):
            break
    return words


def _suggest(words: list[stt.Word], index: int, vocabulary: tuple[str, ...]):
    # Only distinct, similar spellings of names from the current screen are
    # candidates. Never suggest replacing a whole phrase or selecting a contact.
    source = _key(words[index].text)
    scores = sorted(
        (
            (SequenceMatcher(None, source, _key(name)).ratio(), name)
            for name in vocabulary
            if len(source) >= 3 and " " not in name and _key(name) != source
        ),
        reverse=True,
    )
    if not scores or scores[0][0] < 0.7:
        return None
    if len(scores) > 1 and scores[0][0] - scores[1][0] < 0.1:
        return None
    return "".join(
        w.text if i != index else re.sub(r"[\w'-]+", scores[0][1], w.text, count=1)
        for i, w in enumerate(words)
    ).strip()


def review(
    words: list[stt.Word], vocabulary: tuple[str, ...]
) -> tuple[str | None, str | None]:
    """Flag risk for review. Parakeet scores are entropy cues, not probabilities."""
    keys = [_key(w.text) for w in words]
    for i, (w, key) in enumerate(zip(words, keys)):
        if w.confidence >= 0.94:
            continue
        negative = key in _NEGATIONS or key.endswith("n't")
        near_action = i + 1 < len(keys) and keys[i + 1] in _ACTIONS
        if negative or (near_action and w.confidence < 0.84):
            return "negation", None
    text = text_of(words)
    if match := _UNCLEAR_TIME.search(text):
        start, end = match.span("heard")
        option = _TIME_OPTIONS.get(match["heard"].casefold())
        return "time", text[:start] + option + text[end:] if option else None
    for i, (w, key) in enumerate(zip(words, keys)):
        if w.confidence < 0.90 and (key in _NUMBERS or any(c.isdigit() for c in key)):
            return "number", None
        if w.confidence < 0.90 and key and key != "i":
            suggestion = _suggest(words, i, vocabulary)
            named = i and (w.text.strip()[0].isupper() or keys[i - 1] in _ACTIONS)
            if named or suggestion:
                return "name", suggestion
    if any(w.confidence < 0.70 for w in words):
        return "unclear", None
    return None, None
