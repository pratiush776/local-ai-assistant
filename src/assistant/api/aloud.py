"""What the voice says while Splash works, written by code: one short line for the tool
the model has just named (`row`), for what it does next, or that it is thinking or still
starting.

Each row of `LINES` holds the lines for one kind of work, so that the same work is not
always announced alike (`pick`). `ENDINGS` says why a turn ended without its answer, or
with a part of it. `question` is how a change is asked about, `again` how it is asked
about once more, `receipt` how it is confirmed once made, and `made` how one that nobody
was asked about is.
"""

import random
import threading
from collections.abc import Collection

from assistant.tools import screen

THINKING = "thinking"  # no tool is named yet
WAKING = "waking"  # the model does not answer yet: it is still starting
READING = "reading"  # it reads what a look-up on the web brought
STILL = "still"  # a line was said, and the same work goes on
_CHANGE = "change"

# By what the model asks for: a tool, or a tool and its `what`.
LINES: dict[str, tuple[str, ...]] = {
    "day": ("Let me look at your day.", "Let me check your day."),
    "find": ("Let me look.",),
    "find events": ("Let me check your calendar.", "Let me look at your calendar."),
    "find reminders": (
        "Let me check your reminders.",
        "Let me look at your reminders.",
    ),
    "find emails": ("Let me look through your email.", "Let me check your email."),
    "find drafts": ("Let me check your drafts.",),
    "find people": ("Let me check your contacts.", "Let me look in your contacts."),
    "find notes": ("Let me look through your notes.", "Let me check my notes."),
    "open": ("Let me read it.", "Let me open it."),  # an item of a list
    "open calendar": ("Opening your calendar.",),
    "open reminders": ("Opening your reminders.",),
    "open mail": ("Opening your mail.",),
    "open clock": ("Opening the clock.",),
    "open knowledge": ("Opening Knowledge.",),
    "open back": (),
    "open close": (),
    "web": ("Let me look that up.", "Let me check that on the web."),
    "work_out": ("Let me work that out.", "Let me do the math."),
    "write_email": ("Let me write that.", "Let me put that into words."),
    "picture": ("Let me picture that.",),
    _CHANGE: ("Okay.", "Sure.", "All right."),
    THINKING: ("Let me think.", "Give me a second."),
    WAKING: ("One moment, I'm just waking up.",),
    READING: ("Let me read through it.", "Reading it now."),
    STILL: ("Just a moment.", "Still on it."),
}
# By how the turn stopped (`agent.engine.ENDINGS`), in the words the screen says it in
# (web/src/core/endings.ts).
_NO_ANSWER = "I couldn't answer just now. Your Mac may be busy."
ENDINGS = {
    "time": "This took too long, so I stopped.",
    "cut_off": "My answer was cut off before it finished.",
    "repeat": "I got stuck repeating a step, so I stopped.",
    "empty": _NO_ANSWER,
    "model_error": _NO_ANSWER,
    "model_in_use": "Another Splash on this Mac is using the model. Close it, then try "
    "again.",
    "model_missing": "My model isn't on this Mac, so I can't answer.",
    "context_overflow": "This chat has grown too long for me to read. Start a new chat "
    "and ask again.",
    "busy": "I'm still finishing something else in this chat.",
}
# What is asked about with its day and time, which a person should hear before they say
# yes, and what is told with its first two facts once it is made without asking; and the
# most words of one value that are said: the rest is on the screen.
_WITH_FACTS = ("reminder", "event")
_TOLD = (*_WITH_FACTS, "person")
_MOST_WORDS = 12
_PRESS = "Press the button for this one."


def question(decision: dict) -> list[str]:
    """The sentences a question is asked in: for a reminder or an event what it is and
    when (its first two rows, each as the voice says it), then the title every question
    has, and that it takes a press when a spoken yes is not enough."""
    about = _facts(decision, _WITH_FACTS)
    asked = [f"{about}.", decision["title"]] if about else [decision["title"]]
    return [*asked, _PRESS] if decision.get("needs_press") else asked


def _facts(decision: dict, kinds: Collection[str]) -> str:
    """What the card of one of the `kinds` is about, in a line: its first two rows, each
    as the voice says it. Empty for any other."""
    rows = decision.get("rows", [])[:2] if decision.get("kind") in kinds else []
    said = [row.get("said") or row["value"] for row in rows]
    return ", ".join(s for s in said if len(s.split()) <= _MOST_WORDS).rstrip(".")


def again(decision: dict) -> str:
    """What is said to an answer that does not count: that the question takes a press,
    or, when it was not clear that somebody answered, the question once more."""
    return _PRESS if decision["needs_press"] else decision["title"]


def receipt(line: str, back: str | None = None) -> str:
    """What is said of a change once it is made: that it is. `line` is the whole receipt
    ("Added: Pay rent, Sunday at 3:00 PM."), and what follows its colon was in the
    question and stands on the screen. `back` is the line of the wrong change that was
    taken back for it."""
    done, colon, _ = line.partition(": ")
    return _and_back(f"{done}." if colon else line, back)


def made(change: dict, back: str | None = None) -> str:
    """What is said of a change that was made without a question (`change` holds the
    words it would have had): that it is, and what it is about, which nobody said
    before: "Reminder added: Pay rent, Sunday at 3 PM.". `back` as for a `receipt`."""
    about = _facts(change, _TOLD)
    said = f"{change['done']}: {about}." if about else f"{change['done']}."
    return _and_back(said, back)


def _and_back(said: str, back: str | None) -> str:
    return f"{said} {back}" if back else said


# The changes with little to write: the question that follows says what they do.
_CHANGES = (
    "add_event",
    "change_event",
    "add_reminder",
    "change_reminder",
    "mark_emails",
    "save_person",
)
_ROWS = dict.fromkeys(_CHANGES, _CHANGE)

_last: dict[str, str] = {}  # the line said last of each row
_lock = threading.Lock()


def row(tool: str, what: str | None) -> str | None:
    """The row of `LINES` for the tool `tool` the model named, with its `what` where it
    has one: the tool's own row for a `what` without one, None for a tool with none."""
    if what is not None:
        said = " ".join(what.split()).lower()
        if tool == "open":  # an app by any of its names, as the tool reads it
            said = screen.app_named(said) or said
        if f"{tool} {said}" in LINES:
            return f"{tool} {said}"
    name = _ROWS.get(tool, tool)
    return name if name in LINES else None


def pick(row: str, said: Collection[str]) -> str | None:
    """The line to say now for `row`: none of those `said` in this turn, and another
    than the row's last one while there is another. None when no line is left."""
    with _lock:
        left = [line for line in LINES[row] if line not in said]
        others = [line for line in left if line != _last.get(row)]
        if not left:
            return None
        _last[row] = random.choice(others or left)
        return _last[row]
