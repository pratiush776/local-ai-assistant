"""The changes Splash makes without asking first, and taking them back.

What the app keeps on this Mac and can put back exactly (`tools.tool.Tool.undo`) is
changed as soon as it is asked for (`engine._at_once`), and says so in a receipt with an
Undo. What that needs is kept with the chat, as notes of its record, so it goes when the
chat goes:

``at_once``
    ``{"request_id", "decision"}``: a change about to be made without a question, with
    the words its question would have had: its receipt is made of them.
``can_undo``
    ``{"request_id", ...}``: a change made, asked about or not, with what puts it back
    (`tools.undo.kept`).
``undone``
    ``{"request_id", "by_hand", "line"}``: it was put back, by the receipt's button or
    in words, with what the model reads of the button.

In words, code decides (`asked_back`): the whole message says nothing else. It means the
changes of the chat's last turn that made any and still has them, so said again it means
the turn before that; "the last one" means one change.

"No, I meant the bank." asks for a change and says that the last one was wrong. The model
makes the one that was meant; code, which finds the same change of another item in the
turn before (`mistaken`), takes that one back first.
"""

import re
import threading
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from assistant.app_view import Ref
from assistant.conversations import record
from assistant.tools import undo

AT_ONCE = "at_once"
CAN_UNDO = "can_undo"
UNDONE = "undone"

# What may stand around it: "Oops, wait, can you undo that please?"
_AROUND = (
    r"(?:oh|ah|oops|whoops|wait|hey|no|nope|sorry|actually|ok|okay|um|uh|splash|please|"
    r"just|then|now|again|thanks|thank you|let s|(?:can|could|will|would) you)"
)
_IT = r"(?:it|that|this|them|those)"
_CHANGES = (
    rf"(?:{_IT}|(?P<one>(?:the|that|your|my) last (?:one|change|thing))"
    rf"|(?:the|that|this) change|what you(?: just)? did"
    rf"|both(?: (?:of )?{_IT})?|all(?: (?:of )?{_IT})?|everything)"
)


def _whole(words: str) -> re.Pattern[str]:
    """A message that says `words` and nothing else."""
    return re.compile(rf"(?:{_AROUND} )*(?:{words})(?: {_AROUND})*")


# Always about a change.
_UNDO = _whole(rf"undo(?: {_CHANGES})?")
# Said right after a change it can only mean that one; later it may mean anything.
_BACK = _whole(
    rf"(?:take|put|bring|change) (?:{_IT} back|back {_IT})"
    rf"(?: (?:to )?(?:how|the way|as) (?:it|they) (?:was|were))?"
    rf"|(?:restore|revert) {_IT}"
)
# The same, unless Splash had just asked something: then it is the answer.
_NOT_THAT = _whole(r"not (?:that|this)(?: one)?")

# Beside another change, what says that the last one was wrong...
_WRONG = re.compile(
    r"\bi (?:mean|meant|said)\b|\bnot (?:the|that|this)\b|\bwrong one\b"
)
# ...and so does a no it begins with, unless Splash had asked something...
_NO = re.compile(r"(?:(?:oh|ah|oops|whoops|wait|sorry|um|uh) )*(?:no|nope|nah)\b")
# ...but not when both are wanted.
_BOTH = re.compile(r"\b(?:also|too|as well|another|more|both|all|either)\b")

# What Splash says when it was asked to in words, by what the change had done.
_LINES = {
    "added": "Removed again: {name}.",
    "changed": "Back as it was: {name}.",
    "deleted": "Back again: {name}.",
}
# ...and why it left the item alone, by how that is now (`undo.found`).
_LEFT_ALONE = {
    "changed": "{name} was changed since, so I left it as it is.",
    "gone": "{name} is not there any more.",
}
# What the model reads of the button, after "the person" (`snapshot.HAND_SEEN`).
_BY_HAND = {
    "added": "removed again the {kind} you had added: {name}",
    "changed": "put back the {kind} you had changed: {name}",
    "deleted": "put back the {kind} you had deleted: {name}",
}

_one_at_a_time = threading.Lock()  # a second press finds the first one's note


@dataclass(frozen=True)
class Undone:
    """What came of taking a change back: whether it was put back (`back`), what is said
    about it (`line`), and the items it is about."""

    back: bool
    line: str
    refs: tuple[Ref, ...]


def _of(entry: record.Entry, what: str) -> bool:
    return entry.kind == record.NOTE and entry.payload["what"] == what


def _undone(entries: Sequence[record.Entry]) -> set[str]:
    return {e.payload["data"]["request_id"] for e in entries if _of(e, UNDONE)}


def states(entries: Sequence[record.Entry]) -> dict[str, str | None]:
    """The changes among `entries` that could be undone when they were made, by request
    id: "done" for one put back, "open" while it can be, None when what it changed is no
    longer as it left it."""
    undone = _undone(entries)
    return {
        change["request_id"]: "done"
        if change["request_id"] in undone
        else "open"
        if undo.found(change) == "left"
        else None
        for change in (e.payload["data"] for e in entries if _of(e, CAN_UNDO))
    }


def asked_back(
    text: str, entries: Sequence[record.Entry], turn_id: str
) -> list[record.Entry]:
    """The changes that the message `text`, sent as the turn `turn_id` of the chat whose
    record is `entries`, asks to take back: their ``can_undo`` notes, the newest first.
    None when it asks for anything else, or a question stood in the chat, which it may
    be about."""
    words = _words(text)
    to_undo = _UNDO.fullmatch(words)
    not_that = _NOT_THAT.fullmatch(words)
    if not (to_undo or not_that or _BACK.fullmatch(words)):
        return []
    earlier = [e for e in entries if e.turn_id != turn_id]
    turn = _last_turn(earlier)
    if _question_left(turn) or (not_that and _asked_something(turn)):
        return []
    undone = _undone(earlier)
    made = [
        e
        for e in reversed(earlier)
        if _of(e, CAN_UNDO) and e.payload["data"]["request_id"] not in undone
    ]
    if not made or not (to_undo or made[0] in turn):
        return []
    if to_undo and to_undo["one"]:
        return made[:1]
    return [e for e in made if e.turn_id == made[0].turn_id]


def mistaken(
    text: str, entries: Sequence[record.Entry], turn_id: str, decision: dict
) -> record.Entry | None:
    """The change that the message `text` says was wrong, now that the turn `turn_id` is
    about to make the one of `decision` for it (`entries` are the chat's record): the
    same change of another item, the only one like it that the turn before made. Its
    ``can_undo`` note, or None when the message says no such thing, or wants both."""
    words = _words(text)
    turn = _last_turn([e for e in entries if e.turn_id != turn_id])
    asked = _asked_something(turn) or _question_left(turn)
    wrong = _WRONG.search(words) or (_NO.match(words) and not asked)
    if not wrong or _BOTH.search(words):
        return None
    decisions = [
        e.payload["data"]["decision"]
        for e in turn
        if e.kind == record.NOTE and "decision" in e.payload["data"]
    ]
    alike = {
        made["request_id"]
        for made in decisions
        if (made["kind"], made["done"]) == (decision["kind"], decision["done"])
        and made["refs"]
        and decision["refs"]
        and not any(ref in decision["refs"] for ref in made["refs"])
    }
    undone = _undone(entries)
    notes = [
        e
        for e in turn
        if _of(e, CAN_UNDO)
        and e.payload["data"]["request_id"] in alike
        and e.payload["data"]["request_id"] not in undone
    ]
    return notes[0] if len(notes) == 1 else None


def _words(text: str) -> str:
    return " ".join(re.findall(r"\w+", text.casefold()))


def _last_turn(entries: Sequence[record.Entry]) -> list[record.Entry]:
    """The entries of the newest turn a message began among `entries`."""
    last = next((e.turn_id for e in reversed(entries) if e.kind == record.USER), None)
    return [e for e in entries if e.turn_id == last]


def _asked_something(turn: Sequence[record.Entry]) -> bool:
    """Whether what Splash said last in the turn ends with a question."""
    said = (
        e.payload["text"].strip() for e in reversed(turn) if e.kind == record.ASSISTANT
    )
    return next(filter(None, said), "").endswith("?")


def _question_left(turn: Sequence[record.Entry]) -> bool:
    """Whether the turn ended at a card nobody answered."""
    notes = [e.payload for e in turn if e.kind == record.NOTE]
    asked, decided = (
        {n["data"].get("request_id") for n in notes if n["what"] in names}
        for names in (
            ("approval_requested",),
            ("approval_granted", "approval_denied"),
        )
    )
    return bool(asked - decided)


def find(entries: Sequence[record.Entry], request_id: str) -> record.Entry | None:
    """The ``can_undo`` note of the change `request_id`, or None."""
    return next(
        (
            e
            for e in entries
            if _of(e, CAN_UNDO) and e.payload["data"]["request_id"] == request_id
        ),
        None,
    )


def take_back(note: record.Entry, *, by_hand: bool, db_path: Path) -> Undone:
    """Put back the change of `note` (a ``can_undo`` note) and keep that it was
    (``undone``). A change put back before is left so, and is said to be back."""
    change, thread_id = note.payload["data"], note.thread_id
    what, name = change["what"], change["name"]
    refs = tuple(Ref(**ref) for ref in change["refs"])
    line = _LINES[what].format(name=name)
    with _one_at_a_time:
        if change["request_id"] in _undone(record.entries(thread_id, db_path=db_path)):
            return Undone(True, line, refs)
        now = undo.put_back(change)
        if now != "left":
            line = _LEFT_ALONE[now].format(name=name[:1].upper() + name[1:])
            return Undone(False, line, refs)
        did = _BY_HAND[what].format(kind=refs[0].kind, name=name)
        record.append_note(
            thread_id,
            note.turn_id,
            UNDONE,
            {"request_id": change["request_id"], "by_hand": by_hand, "line": did},
            existing=True,
            db_path=db_path,
        )
    return Undone(True, line, refs)
