"""Values shared by interpretation, placement and display of a proposed day.

All intervals are half-open local minutes within the given date. No storage,
provider handles, model details or authority to make a change live here.
"""

from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class Task:
    """Work in priority order. Only an explicit minimum permits a shorter block."""

    label: str
    minutes: int
    minimum: int | None = None
    kind: str = "work"


@dataclass(frozen=True)
class Fixed:
    start: int
    end: int
    label: str


@dataclass(frozen=True)
class Plan:
    day: date
    start: int
    end: int
    tasks: tuple[Task, ...]
    fixed: tuple[Fixed, ...] = ()
    goal: str = ""
    notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class Block:
    start: int
    end: int
    label: str
    kind: str


@dataclass(frozen=True)
class Schedule:
    blocks: tuple[Block, ...]
    deferred: tuple[Task, ...]
