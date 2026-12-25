"""What a tool is (`Tool`), what it gives back (`ToolResult`), how its body says it
could not do what was asked (`Failure`), how a long list is given back (`listing`), the
question the user is asked before it changes something (`Card`), and the chat and turn
a tool runs in (`in_turn`, `turn`, whether a text it writes may be someone else's words:
`may_be_others`, and the number the chat gives a passage it reads: `number`, `tag`)."""

import json
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import TYPE_CHECKING, Self

if TYPE_CHECKING:
    from assistant.app_view import Ref

# The chat and the turn the engine runs a tool in (`in_turn`); None outside a turn.
_turn: ContextVar[tuple[str, str] | None] = ContextVar("turn", default=None)
# How that turn tells whether a text may be someone else's words (`may_be_others`); None
# outside a turn, and in one that had read none of theirs before the tool ran.
_others: ContextVar[Callable[[str], bool] | None] = ContextVar("others", default=None)
# How that turn numbers a passage by its evidence id (`number`); None outside a turn.
_number: ContextVar[Callable[[str], int] | None] = ContextVar("number", default=None)


@contextmanager
def in_turn(
    thread_id: str,
    turn_id: str,
    *,
    others: Callable[[str], bool] | None = None,
    number: Callable[[str], int] | None = None,
) -> Iterator[None]:
    """For the block: the tools that run in it run in the turn `turn_id` of the chat
    `thread_id` (`turn`), which tells with `others` whether a text they write may be
    someone else's words (`may_be_others`), and which numbers the passages they give with
    `number` (`number`)."""
    token = _turn.set((thread_id, turn_id))
    asking = _others.set(others)
    numbering = _number.set(number)
    try:
        yield
    finally:
        _number.reset(numbering)
        _others.reset(asking)
        _turn.reset(token)


def turn() -> tuple[str, str] | None:
    """The chat and the turn the tool running now runs in, as ``(thread_id,
    turn_id)``; None when it runs outside a turn (a surface without a chat)."""
    return _turn.get()


def number(evidence_id: str) -> int | None:
    """The number the chat gives the passage whose evidence id is `evidence_id` (a
    `knowledge.evidence.Evidence`'s): the one it was first given in the chat, else the
    next. None outside a turn, or in a turn that numbers none (`numbering`)."""
    numbering = _number.get()
    return numbering(evidence_id) if numbering is not None else None


def tag(evidence_id: str) -> str | None:
    """The source tag the model reads in front of the passage whose evidence id is
    `evidence_id`, and cites it by: ``[S<n>]``, `n` its number in the chat (`number`).
    None outside a turn, or in a turn that numbers none."""
    n = number(evidence_id)
    return None if n is None else f"[S{n}]"


def numbering() -> bool:
    """Whether the tool running now runs in a turn that numbers the passages it reads
    (`number`)."""
    return _number.get() is not None


def may_be_others(text: str) -> bool:
    """Whether the words of `text`, which the tool running now is about to store, may be
    someone else's, as the turn it runs in tells (`agent.engine._others_words`). False
    outside a turn."""
    others = _others.get()
    return others is not None and others(text)


@dataclass(frozen=True)
class Row:
    """One value of a card: what it is (`label`), as it will be saved (`value`), what it
    was before (`was`), or None when it is new or unchanged, and how the voice says the
    value (`said`), or None when it says it as it is."""

    label: str
    value: str
    was: str | None = None
    said: str | None = None


@dataclass(frozen=True)
class Card:
    """The question asked before a tool changes something, in plain words, written by
    the tool from the values it will run with: what the change is (`kind`: "reminder",
    "event", "person", "draft", "file", "email", "picture", "video" or "other"), the
    question (`title`), the words of the yes button (`action`), the change (`rows`),
    one sentence about its consequence (`note`), the receipt's words for each way it
    can end (`done`, `not_done`, `failed`), and the items it acts on (`refs`, by their
    stores' ids: fixed when the question is asked, so a yes acts on those; none for a
    change to nothing that exists yet)."""

    kind: str
    title: str
    action: str
    rows: tuple[Row, ...]
    note: str | None
    done: str
    not_done: str
    failed: str
    refs: tuple["Ref", ...] = ()
    # Preview the exact input pictures, in order, for edit approvals only.
    source_ids: tuple[str, ...] = ()
    region: tuple[float, float, float, float] | None = None


@dataclass(frozen=True)
class Tool:
    """One thing the model may ask for, declared once."""

    name: str
    description: str  # what the model reads to choose it
    parameters: dict  # the JSON schema of its arguments, as the model reads it
    run: Callable[..., str]  # called with the request's arguments as keywords
    asks: bool = True  # the user decides before it runs
    # For a tool that asks: a request for which it returns True runs without asking.
    # None: every request asks. Read through `registry.asks`.
    free: Callable[[dict], bool] | None = None
    outside_text: bool = False  # its result holds text written by others
    recipients: Callable[[dict], str] | None = None  # where a request's addresses are
    destroys: bool = False  # it removes or overwrites the user's data for good
    deletes: bool = False  # it destroys all of an item
    # What it changes is on this Mac and can be put back exactly (`tools.undo`): where a
    # chat can take it back, it runs without asking (`agent.changes`).
    undo: bool = False
    # It changes who the user trusts — saving a person, confirming a handle. Like a send or
    # a destroy, this earns the warning after a stranger's text was read, because planted
    # text could try to add itself as a trusted contact.
    trust_changing: bool = False
    # The question asked before a request runs, from its arguments; it raises `Failure`
    # when they can not be read. None: `generic_card` asks.
    card: Callable[[dict], Card] | None = None
    # Called like `run`, before anybody is asked to approve: it raises `Failure` when
    # the request can not be carried out as it stands (a date that is no date, an id
    # that names nothing).
    check: Callable[..., None] | None = None
    # The request's name and arguments as they are recorded, from the arguments as
    # asked and the question waiting in the chat that the request may correct (its
    # ``{"id", "name", "arguments"}``, or None), once, when the request is received:
    # what the request names relative to that moment ("in 20 minutes", the reminder
    # still on its card) is fixed there, so the card shows and the yes runs the same
    # values, perhaps as another tool's request. Arguments it can not read are given
    # back as they are, under its own name, for `check` to refuse. None: recorded as
    # asked.
    settle: Callable[[dict, dict | None], tuple[str, dict]] | None = None
    source: str | None = None  # the outside server it runs on; None for a built-in

    @property
    def sends(self) -> bool:
        """It reaches people outside: its requests carry addresses."""
        return self.recipients is not None

    @property
    def sensitive(self) -> bool:
        """It sends, destroys or changes trust: after a stranger's text was read, the user
        is warned, because that is where a hidden instruction would try to use it."""
        return self.sends or self.destroys or self.trust_changing

    def entry(self) -> dict:
        """Its entry in the menu the model reads."""
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


def in_words(name: str) -> str:
    """A name written for the user: 'file_id' as 'File id'."""
    words = name.replace("_", " ").strip()
    return words[:1].upper() + words[1:]


def generic_card(name: str, args: dict, source: str | None) -> Card:
    """The question for a tool that writes no card of its own (a tool of an outside
    service): its name in words, and each argument as given, a value that is not text
    as JSON. `source` is the outside server it runs on, None for a built-in."""
    rows = tuple(
        Row(
            in_words(key),
            value if isinstance(value, str) else json.dumps(value, ensure_ascii=False),
        )
        for key, value in args.items()
    )
    return Card(
        kind="other",
        title=f"{in_words(name)}?",
        action=in_words(name),
        rows=rows,
        note=f"This runs on {in_words(source)}." if source else None,
        done="Done",
        not_done="Not done",
        failed="Couldn't do it",
    )


class Failure(Exception):
    """A tool could not do what was asked. Its message is what the model reads;
    `outside_text` says it quotes text written by others (an invitation's title)."""

    def __init__(self, message: str, *, outside_text: bool = False) -> None:
        super().__init__(message)
        self.outside_text = outside_text


class Needless(Failure):
    """The app does what was asked for by itself: nothing is to be run, asked or shown.
    Its message is what the model reads."""


class ToolResult(str):
    """What a tool gave back. The string is the text the model reads; `failed` says the
    tool did not do what was asked; `data` is what the code reads beside the text (the
    evidence a search found); `outside_text` says this result holds text written by
    others, though its tool's results need not (an invitation among the user's own
    events): it is then recorded untrusted and fenced, as a result of a tool with
    `Tool.outside_text` always is."""

    data: dict | None
    failed: bool
    outside_text: bool

    def __new__(
        cls,
        text: str,
        data: dict | None = None,
        *,
        failed: bool = False,
        outside_text: bool = False,
    ) -> Self:
        obj = super().__new__(cls, text)
        obj.data = data
        obj.failed = failed
        obj.outside_text = outside_text
        return obj


def not_shown(left: int, more: str) -> str:
    """The last line of a list that was cut: how many entries are left out, and how to
    get at them (`more`: "give a date or a range")."""
    return f"[{left} more not shown: {more}.]"


def listing(lines: Sequence[str], limit: int, more: str) -> str:
    """At most `limit` of `lines`, one to a line. When there are more, `not_shown` is the
    last line, so the model knows the list is not whole and what to ask for."""
    if len(lines) <= limit:
        return "\n".join(lines)
    return "\n".join([*lines[:limit], not_shown(len(lines) - limit, more)])
