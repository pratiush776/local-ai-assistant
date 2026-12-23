"""When each message of the person was written, as the model is told it."""

from collections.abc import Sequence
from datetime import datetime
from typing import TYPE_CHECKING

from assistant import clock

if TYPE_CHECKING:
    from assistant.conversations.record import Entry


def local_times(entries: Sequence["Entry"]) -> dict[int, datetime]:
    """The local time of each user message among `entries`, by entry id
    (`builder.build`'s `times`).

    The record keeps real UTC instants. Each is read with the local offset of its own
    moment, across daylight saving changes too. With the clock pinned they slide
    together (`clock.slide`), so a message of today is of the pinned day. A message whose
    record has no usable instant is left out: its time is never guessed."""
    times = {e.id: local_time(e.created_at) for e in entries if e.kind == "user"}
    return {id: time for id, time in times.items() if time is not None}


def local_time(recorded: str) -> datetime | None:
    """The local time of one instant as the record keeps it; None for no usable one."""
    try:
        instant = datetime.fromisoformat(recorded)
        return None if instant.tzinfo is None else instant.astimezone() + clock.slide()
    except (OSError, OverflowError, TypeError, ValueError):
        return None
