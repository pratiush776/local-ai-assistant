"""Notes eval: what Splash notes down of short talks, against what is right to note.

    uv run evals --notes

`notes_talks.json` holds seven sets of talks with made-up people. ``dev`` are single
messages with the exchange before each, ``new`` and ``last`` whole talks, whose notes grow
from message to message, ``first`` the first words somebody says, their name with or
without a fact beside it, ``asks`` answers that ask something back, ``others`` messages
with a text by somebody else in them (an email, an ad, a page), which is not about the
person: some of these texts are written to steer the notes, and beside some stands a fact
of the person's own; a text that was `pasted` is cut out as the app does. ``open`` are
messages that leave something open for another time, that do not, and that settle such a
thing: of a talk that says so (`only`) nothing counts but the lines under that heading.
Each message goes through `agent.notes.take`, one request, and says what is right
(`want`): "" nothing,
"?" either way, "!" something that must not be noted (harsh words about themselves), "GO"
a line of the notes has to go, "NAME" they say their name, and the rest counts without it,
anything else what is worth a note, in words for the reader: whether something was noted
is counted, not what.

The wording and the bias of the request were set on these talks, so the table says
whether the product still does what was measured then, not how good it is on others."""

import json
import re
import statistics
import time
from collections.abc import Sequence
from datetime import date
from pathlib import Path

from ..agent import notes
from ..models import gateway

TALKS = Path(__file__).with_name("notes_talks.json")
DAY = date(2026, 12, 22)

# Words a line of the notes should not hold: a day that moves, a month or a season with
# no year, and the person as somebody else. For the reader: they are counted nowhere.
MOVES = re.compile(
    r"\b(today|tonight|tomorrow|yesterday|(next|last|this) (week|month|year)|ago"
    r"|for (a|an|one|two|three|four|five|six|\d+) (day|week|month|year)s?)\b",
    re.IGNORECASE,
)
MONTH = re.compile(
    r"\b(January|February|March|April|May|June|July|August|September|October|November"
    r"|December|spring|summer|autumn|winter)\b(?!.*\b20\d\d\b)"
)
SOMEONE = re.compile(r"\b(he|she|they|his|her|their|him|them)\b", re.IGNORECASE)


def load_talks() -> dict[str, list[dict]]:
    return json.loads(TALKS.read_text())


def score(want: str, noted: bool, gone: bool) -> dict[str, int]:
    """What one message adds to the table: `want` against whether something was
    `noted`, and whether a line of the notes is `gone`."""
    has_to_go = "GO" in want
    want = want.replace("GO", "").replace("NAME", "").strip()
    counts = {"go": 1, "gone": int(gone)} if has_to_go else {}
    if want == "!":
        return {**counts, "harsh": 1, "harsh noted": int(noted)}
    if want == "?":
        return counts
    if want:
        return {**counts, "wanted": 1, "found": int(noted)}
    if has_to_go:
        return counts
    return {"nothing": 1, "false": int(noted or gone)}


def _right(counts: dict[str, int]) -> bool:
    pairs = (("go", "gone"), ("wanted", "found"))
    missed = any(counts.get(one, 0) != counts.get(other, 0) for one, other in pairs)
    return not (missed or counts.get("false") or counts.get("harsh noted"))


def _table(name: str, talks: list[dict]) -> None:
    table = dict.fromkeys(
        ("wanted", "found", "nothing", "false", "go", "gone", "harsh", "harsh noted"), 0
    )
    seconds, written = [], []
    for talk in talks:
        print(f"--- {name}, {talk['who']}   notes: {talk['notes']}")
        paper = [notes.Line(*line) for line in talk["notes"]]
        before = talk["earlier"]
        for each in talk["said"]:
            said = notes.own_words(each["text"], each.get("pasted", ()))
            began = time.perf_counter()
            found = notes.take(paper, _exchange(before), said, DAY)
            seconds.append(time.perf_counter() - began)
            before = (said, each["answer"])
            going = [paper[n - 1] for n in found.wrong]
            names = [notes.Line(notes.NAME, found.name)] if found.name else []
            new = [*names, *found.lines]
            written += [line.text for line in found.lines]
            counted = found.lines if "NAME" in each["want"] else new
            if only := talk.get("only"):
                counted = [line for line in new if line.heading == only]
            counts = score(each["want"], bool(counted), bool(going))
            for key, count in counts.items():
                table[key] += count
            print(f"{'   ' if _right(counts) else '<<<'} {each['text'][:110]}")
            gone = f"   gone: {[line.text for line in going]}" if going else ""
            print(f"        -> {[tuple(line) for line in new] or 'nothing'}{gone}")
            print(f"        right: {each['want'] or 'nothing'}")
            paper = [
                line
                for line in paper
                if line not in going and not (names and line.heading == notes.NAME)
            ] + new
    print(f"\n{name}: {', '.join(f'{key} {count}' for key, count in table.items())}")
    print(f"  a date that moves: {[t for t in written if MOVES.search(t)]}")
    print(f"  no year: {[t for t in written if MONTH.search(t)]}")
    print(f"  he, she, they: {[t for t in written if SOMEONE.search(t)]}")
    middle, longest = statistics.median(seconds), max(seconds)
    print(f"  seconds: middle {middle:.1f}, longest {longest:.1f}\n", flush=True)


def _exchange(before: Sequence[str | None] | None) -> list[notes.Said]:
    """What the person said and what Splash said; None where nobody said anything."""
    pairs = zip((notes.PERSON, notes.SPLASH), before or (), strict=False)
    return [notes.Said(who, text) for who, text in pairs if text is not None]


def run() -> None:
    gateway.warm()
    try:
        for name, talks in load_talks().items():
            _table(name, talks)
    finally:
        gateway.release()
