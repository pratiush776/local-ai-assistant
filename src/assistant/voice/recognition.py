"""Overlap long spoken turns at word boundaries, and hear when words end unfinished.

No rewriting, tool selection or learning happens here.
"""

import re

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


def unfinished(text: str) -> bool:
    """Give a correction, filler or unfinished clause a longer pause."""
    return text.endswith((",", "…", "...")) or bool(_ENDS_OPEN.search(text))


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
