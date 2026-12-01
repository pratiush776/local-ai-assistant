"""What a tool is (`Tool`), what it gives back (`ToolResult`), and how its body says
it could not do what was asked (`Failure`)."""

from collections.abc import Callable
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
    destroys: bool = False  # it removes the user's data for good
    preview: Callable[[dict], str | None] | None = None  # what a request would affect

    @property
    def sends(self) -> bool:
        """It reaches people outside: its requests carry addresses."""
        return self.recipients is not None

    @property
    def sensitive(self) -> bool:
        """It sends or destroys: after a stranger's text was read, the user is warned."""
        return self.sends or self.destroys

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
