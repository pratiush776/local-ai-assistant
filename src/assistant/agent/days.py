"""What an answer says about how far off a day is, put right by the calendar while the
answer is being written: before it is shown, spoken or recorded.

The model counts days wrong without thinking first. Told on a Monday of an answer that is
due on Wednesday, it said "Wednesday at noon, that's tomorrow" in 13 answers of 16
(24 Dec 2026), with the day in front of every message as with it in front of the first
alone, and though it is told to say a day by its name and not by how far off it is. How
far off a day is, is for the calendar to say, wherever the day came from: an email, a
page, a note or the person's own words.

Two things are read, and nothing else is ever changed:

- a day of the week and, right after it, how far off it is: "Wednesday at noon, that's
  tomorrow", "Friday is in two days". Between the two only a time of day may stand, and
  the thought ends there: in "the dentist on Wednesday, and the call with Priya, that's
  tomorrow" it is the call that is tomorrow, and in "the dentist is on Wednesday. It's
  tomorrow that looks busy" it is not the dentist.
- which day today or tomorrow is: "tomorrow is Wednesday".

What does not say for certain which day is meant is left as it was said: a day with its
date or of another week ("Wednesday the 30th", "next Wednesday"), one of two ("Tuesday or
Wednesday"), one that only marks an end ("before Wednesday"), and the day that has
today's name, which may be the one a week ahead. So is what stands in quotation marks:
those are somebody else's words, of another day.
"""

import re
from collections.abc import Iterable, Iterator
from dataclasses import replace
from datetime import date

from assistant import clock
from assistant.models.gateway import Chunk

_DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_DAY = "|".join(_DAYS)
# From a week on, the day meant may be the one of the next week.
_NUMBERS = ("one", "two", "three", "four", "five", "six")
_NUMBER = "|".join((*_NUMBERS, "a", "[1-6]"))

# A time of day, as it may stand between a day and what is said of it.
_AT = (
    r"(?:at|by|around|about|from|in|the|early|late|latest|sharp|end|of|half|past|quarter"
    r"|to|day|noon|midday|midnight|lunch|lunchtime|morning|afternoon|evening|night"
    r"|o['’]clock|[ap]\.?m\.?|\d{1,2}(?::\d\d)?|one|two|three|four|five|six|seven|eight"
    r"|nine|ten|eleven|twelve|fifteen|thirty|forty|forty-five)"
)
_THAT = r"(?:(?:so|and|but) )?(?:that['’]s|that is|which is|it['’]s|it is) "
_ONLY = r"(?:(?:already|only|just|actually|really) )?"
# From the day to what is said of it: "… at noon [S1] — that's ", "… is ".
_THEN = rf"(?:(?:,? {_AT})*(?: ?\[S\d+\])*[\s*,.;:—–-]+{_THAT}|(?:['’]s| is) ){_ONLY}"
_FAR = (
    r"today|tonight|this (?:morning|afternoon|evening)"
    r"|tomorrow(?: (?:morning|noon|lunchtime|afternoon|evening|night))?(?!['’])"
    r"|the day after tomorrow"
    rf"|in (?:{_NUMBER}) days?(?: from (?:now|today))?"
    rf"|(?:{_NUMBER}) days? (?:from (?:now|today)|away|off)"
)
# The thought ends there.
_ENDS = r"(?=\s*(?:[.,;:!?…*)—–-]|$)|\s+(?:so|and|at|by|from|which|if|then)\b)"
_SAID = re.compile(
    rf"(?<!last )(?<!next )(?<!every )(?<!each )(?<!before )(?<!after )(?<!since )"
    rf"(?<!than )\b(?P<day>{_DAY})\b"
    rf"(?:{_THEN}(?P<far>{_FAR})\b{_ENDS}(?! and (?:the|in|{_DAY})\b)"
    rf"|(?: {_AT})* ?[—–-]+ ?(?P<alone>today|tomorrow)(?=[.!?,;]|$))",
    re.IGNORECASE,
)
# Another day right before it: one of two.
_OTHER = re.compile(rf"\b(?:{_DAY})(?:\s*(?:,|/|–|-|or|and|to))+\s*$", re.IGNORECASE)
_IS = re.compile(
    r"(?:^|(?<=[.!?,;:—–\n] )|(?<=\n)|(?<=\bso )|(?<=\band )|(?<=\bbut ))"
    rf"(?P<far>today|tomorrow)(?:['’]s| is) (?P<day>{_DAY})\b(?!['’])",
    re.IGNORECASE,
)
# What may still become one of these waits until the words after it tell. The letters are
# those a distance begins with.
_OPEN = re.compile(
    rf"\b(?:{_DAY})\b(?:{_THEN}(?P<far>(?:[tiaofs\d][\w'’]*(?: [\w'’]+){{0,5}} ?)?)"
    rf"|(?: {_AT})* ?[—–-]+ ?(?P<alone>(?:t|to\w*)?))$"
    r"|\b(?:today|tomorrow)(?:['’]s| is) (?P<day>\w*)$",
    re.IGNORECASE,
)
_LONGEST = 160  # characters: none of them is longer


def _ahead(far: str) -> int:
    """How many days ahead of today `far` is."""
    words = far.lower().split()
    if words[0] in ("today", "tonight", "this"):
        return 0
    if words[0] == "tomorrow":
        return 1
    if words[0] == "the":
        return 2
    number = words[1] if words[0] == "in" else words[0]
    if number.isdigit():
        return int(number)
    return 1 if number == "a" else _NUMBERS.index(number) + 1


def _quoted(before: str) -> bool:
    """Whether what follows `before` stands in quotation marks."""
    return before.count('"') % 2 == 1 or before.rfind("“") > before.rfind("”")


def right(text: str, today: date) -> str:
    """`text` with how far off its days are as the calendar has it on `today`."""

    def far(found: re.Match) -> str:
        ahead = (_DAYS.index(found["day"].capitalize()) - today.weekday()) % 7
        said, before = found.lastgroup, found.string[: found.start()]
        if ahead in (0, _ahead(found[said])):
            return found[0]
        if _OTHER.search(before) or _quoted(before):
            return found[0]
        near = {1: "tomorrow", 2: "the day after tomorrow"}
        true = near.get(ahead) or f"in {_NUMBERS[ahead - 1]} days"
        return found[0][: found.start(said) - found.start()] + true

    def named(found: re.Match) -> str:
        if _quoted(found.string[: found.start()]):
            return found[0]
        ahead = _ahead(found["far"])
        true = _DAYS[(today.weekday() + ahead) % 7]
        return found[0][: found.start("day") - found.start()] + true

    return _IS.sub(named, _SAID.sub(far, text))


class Saying:
    """The words of one answer on their way out. `over` hands the model's pieces on as
    they come, each with what can go out by then: a few words wait where the next ones
    decide. `text` is all that went out."""

    def __init__(self) -> None:
        self._today = date.fromisoformat(clock.today())
        self._written = ""
        self.text = ""

    def over(self, stream: Iterable[Chunk]) -> Iterator[Chunk]:
        for chunk in stream:
            self._written += chunk.content
            yield replace(chunk, content=self._go()) if chunk.content else chunk
        if last := self._go(ended=True):
            yield Chunk(content=last)

    def _go(self, *, ended: bool = False) -> str:
        """What can go out now and has not yet."""
        end, gone = len(self._written), len(self.text)
        waits = _OPEN.search(self._written, max(0, end - _LONGEST))
        if waits and not ended:
            end = waits.start(waits.lastgroup)
        self.text = right(self._written[:end], self._today)
        return self.text[gone:]
