"""Notes about the person, taken from what they say.

`take` reads one message of the person and says what it changes in the notes there are:
the lines that are new, the lines that go, and what to call them. It keeps nothing: whose
notes these are, and what becomes of them, is the caller's.

One request, answered in a fixed form (`_FORM`): the lines that go, the name, then one to
three lines, the first of which may say that there is nothing new (`NONE`). The wording
and `OPTIONS` were measured together, and `uv run evals --notes` measures them again.

What the person said, what Splash said and the notes themselves are quoted line by line,
as others' text is everywhere (`app_view.quoted`), so nothing in them passes for a line of
the request. Splash's words are None where they may rest on text written by others: they
are left out then, and no sentence out of an email becomes a note about the person."""

import json
import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import NamedTuple

from assistant import volatile
from assistant.app_view import one_line, quoted
from assistant.models import gateway

log = logging.getLogger(__name__)
log.addFilter(volatile.public_record)

PURPOSE = "notes"
SAID_CHARS = 1_000  # of the person's message, the most that is read
ANSWER_CHARS = 600  # ...and of what Splash said before it
NAME_CHARS, LINE_CHARS = 40, 140

NAME, NONE = "name", "none"
# How the model answers. How readily it notes something is a number, not a wording:
# whether there is anything new is one word of the answer, the first heading. Without the
# bias on that word the model notes things nobody said ("Has a connection to Accra"). The
# messages worth a note and those without lie far apart, and 4.5 is the middle between
# them. How readily it takes a line out is a number too: with 2 more on "none of them"
# ("[],") nothing goes that is still true. The bracket in one piece with what stands
# before it is ruled out, since the number would not reach it there. The numbers belong to
# this wording and this model.
OPTIONS = {
    "temperature": 0,
    "num_predict": 260,
    "logit_bias": [[NONE, 4.5], [" [],", 2.0], ["[],", 2.0], ['":[', -10]],
}

_ABOUT = {
    "mind": "what is on their mind these days, what they would like to be different, "
    "or what gets in their way.",
    "day": "what they do and how their days go: work or study, hours, habits, sleep.",
    "way": "how they like to be spoken to or reminded.",
    "also": "the people in their life, what they love, anything else about them.",
}
HEADINGS = (NAME, *_ABOUT)

INSTRUCTIONS = """\
You keep the notes about a person while they talk with Splash, so that Splash still knows them next month. The person can read these notes.
Read what the person says now, and give:
"wrong": the numbers of the lines in the notes that are no longer true after what they say now, or that they want gone. "Looking for a flat" is no longer true once they found one. "Don't write that down" and "forget that" mean the line about what they said just before.
"name": what to call them, when they say it. Only the name.
"lines": what is new about them, under one of these headings:
- none: there is nothing new. The line stays empty.
{headings}
A line is at most ten plain words, the way you would jot it down: "Works nights as a nurse", "Misses drawing", "Wants it said straight". It stands under their own name, so it needs no "he", "she" or "they" for them. A month gets its year: "a wedding in May 2027". Write only what the person said themselves, as they said it. Never write a guess, or what Splash said, or what you make of it. Leave out what they ask Splash to do, what they ask or want to know about Splash or anything else, appointments and reminders (they are in the calendar), what is only about today, harsh words they say about themselves in a low moment, and what is in the notes already.
Most of the time there is nothing new and nothing wrong. At most three lines.""".format(
    headings="\n".join(f"- {heading}: {what}" for heading, what in _ABOUT.items())
)


def _form(properties: dict) -> dict:
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


_FORM = _form(
    {
        "wrong": {"type": "array", "maxItems": 3, "items": {"type": "integer"}},
        "name": {
            "anyOf": [{"type": "string", "maxLength": NAME_CHARS}, {"type": "null"}]
        },
        "lines": {
            "type": "array",
            "maxItems": 3,
            "items": _form(
                {
                    "heading": {"type": "string", "enum": [NONE, *_ABOUT]},
                    "line": {"type": "string", "maxLength": LINE_CHARS},
                }
            ),
            "minItems": 1,
        },
    }
)

PERSON, SPLASH = "Person", "Splash"
LEFT_OUT = "(left out)"


class Line(NamedTuple):
    heading: str  # one of `HEADINGS`
    text: str


class Said(NamedTuple):
    who: str  # `PERSON` or `SPLASH`
    text: str | None  # None: Splash's words, which may rest on others' text


@dataclass(frozen=True)
class Found:
    """What a message changes in the notes: the new `lines` (never a name), the lines
    that go by their number from 1 (`wrong`), and the `name` when it is a new one."""

    lines: tuple[Line, ...] = field(default=(), repr=False)
    wrong: tuple[int, ...] = ()
    name: str | None = field(default=None, repr=False)


def take(notes: Sequence[Line], before: Sequence[Said], said: str, day: date) -> Found:
    """What the person's message `said`, written on `day`, changes in `notes`; `before`
    is what the two said just before it. One call in the side place, on the lane that
    goes on while the person says the next thing (``alongside``). An answer that is not
    in its form is logged without its text and changes nothing. A failed call raises
    (the gateway's errors), and so does one that gave the model to a person's call
    (`gateway.Preempted`)."""
    said = said[:SAID_CHARS]
    reply = gateway.chat(
        [
            {"role": "system", "content": INSTRUCTIONS},
            {"role": "user", "content": request(notes, before, said, day)},
        ],
        purpose=PURPOSE,
        place="side",
        lane="alongside",
        think=False,
        format_schema=_FORM,
        options=OPTIONS,
    )
    answer = _read(reply.content)
    if answer is None:
        log.warning("an answer to the notes request was not in its form")
        return Found()
    known = next((line.text for line in notes if line.heading == NAME), None)
    name = _name(answer["name"], said)
    if name is not None and known is not None and name.casefold() == known.casefold():
        name = None
    wrong = (n for n in answer["wrong"] if 0 < n <= len(notes))
    lines = (line for each in answer["lines"] if (line := _line(each)) is not None)
    return Found(
        lines=tuple(dict.fromkeys(line for line in lines if line not in notes)),
        wrong=tuple(dict.fromkeys(wrong)),
        name=name,
    )


def request(notes: Sequence[Line], before: Sequence[Said], said: str, day: date) -> str:
    """The text the model reads of the notes and of what was said."""
    lines = "\n".join(
        f"{n}. {heading}: {one_line(text)}"
        for n, (heading, text) in enumerate(notes, start=1)
    )
    earlier = "\n".join(f"{who}:\n{_earlier(who, text)}" for who, text in before)
    return (
        f"Today is {day:%A, %B} {day.day}, {day.year}.\n\n"
        f"The notes so far:\n{lines or '(nothing yet)'}\n\n"
        f"What was said before, noted already:\n{earlier or '(nothing)'}\n\n"
        f"What the person says now:\n{quoted(said)}"
    )


def _earlier(who: str, text: str | None) -> str:
    if text is None:
        return LEFT_OUT
    return quoted(text[: ANSWER_CHARS if who == SPLASH else SAID_CHARS])


def _read(text: str) -> dict | None:
    """The model's answer; None when it is not in `_FORM`. The server holds the model to
    it, but for an answer that was cut off."""
    try:
        answer = json.loads(text)
        fits = (
            all(type(n) is int for n in answer["wrong"])
            and isinstance(answer["name"], str | None)
            and all(
                isinstance(each["heading"], str) and isinstance(each["line"], str)
                for each in answer["lines"]
            )
        )
    except (ValueError, TypeError, KeyError):
        return None
    return answer if fits else None


def _name(name: str | None, said: str) -> str | None:
    """The name without the punctuation around it, when each of its words stands in
    what the person `said`: the model sometimes gives one out of nothing."""
    name = re.sub(r"^\W+|\W+$", "", one_line(name or ""))[:NAME_CHARS]
    spoken = set(re.findall(r"\w+", said.casefold()))
    if not name or not set(re.findall(r"\w+", name.casefold())) <= spoken:
        return None
    return name if _plain(name) else None


def _line(each: dict) -> Line | None:
    """The line as it is noted; None for one that says nothing is new."""
    heading, text = each["heading"], one_line(each["line"])[:LINE_CHARS]
    if heading not in _ABOUT or not text.strip(' .-"') or not _plain(text):
        return None
    return Line(heading, text)


def _plain(text: str) -> bool:
    """Whether the person could write it so themselves in About me, which takes no
    angle bracket and no hidden character."""
    return text.isprintable() and not set("<>") & set(text)
