"""When each message of the person was written, as the model is told it."""

from collections.abc import Sequence
from datetime import date, datetime
from typing import TYPE_CHECKING

from assistant import clock

if TYPE_CHECKING:
    from assistant.conversations.record import Entry


def local_times(entries: Sequence["Entry"]) -> dict[int, datetime]:
    """The local time of each user message among `entries`, by entry id
    (`builder.build`'s `times`).

    The record keeps real UTC instants. Each is read with the local offset of its own
    moment, across daylight saving changes too. With the day pinned
    (``ASSISTANT_TODAY``) the dates slide together, so a message of today is of the
    pinned day. A message whose record has no usable instant is left out: its time is
    never guessed."""
    slide = date.fromisoformat(clock.today()) - date.today()
    times: dict[int, datetime] = {}
    for entry in entries:
        if entry.kind != "user":
            continue
        try:
            instant = datetime.fromisoformat(entry.created_at)
            if instant.tzinfo is not None:
                times[entry.id] = instant.astimezone() + slide
        except (OSError, OverflowError, TypeError, ValueError):
            continue
    return times
