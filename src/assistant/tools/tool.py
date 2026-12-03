"""What a tool is (`Tool`), what it gives back (`ToolResult`), how its body says it
could not do what was asked (`Failure`), and how a long list is given back (`listing`)."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Self


@dataclass(frozen=True)
class Tool:
    """One thing the model may ask for, declared once."""

    name: str
    description: str  # what the model reads to choose it
    parameters: dict  # the JSON schema of its arguments, as the model reads it
    run: Callable[..., str]  # called with the request's arguments as keywords
    asks: bool = True  # the user decides before it runs
    outside_text: bool = False  # its result holds text written by others
    recipients: Callable[[dict], str] | None = None  # where a request's addresses are
    destroys: bool = False  # it removes or overwrites the user's data for good
    # It changes who the user trusts — saving a person, confirming a handle. Like a send or
    # a destroy, this earns the warning after a stranger's text was read, because planted
    # text could try to add itself as a trusted contact.
    trust_changing: bool = False
    preview: Callable[[dict], str | None] | None = None  # what a request would affect
    # Called like `run`, before anybody is asked to approve: it raises `Failure` when
    # the request can not be carried out as it stands (a date that is no date, an id
    # that names nothing).
    check: Callable[..., None] | None = None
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


class Failure(Exception):
    """A tool could not do what was asked. Its message is what the model reads."""


class ToolResult(str):
    """What a tool gave back. The string is the text the model reads; `failed` says the
    tool did not do what was asked; `data` is what the code reads beside the text (the
    evidence a search found)."""

    data: dict | None
    failed: bool

    def __new__(
        cls, text: str, data: dict | None = None, *, failed: bool = False
    ) -> Self:
        obj = super().__new__(cls, text)
        obj.data = data
        obj.failed = failed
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
