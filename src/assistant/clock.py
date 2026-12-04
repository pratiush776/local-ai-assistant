"""The assistant's clock — one source of truth for "today".

Production reads the REAL current date, so the assistant's sense of time reflects reality.
A persona or test run pins the date via the ``ASSISTANT_TODAY`` env var (an ISO ``YYYY-MM-DD``)
so "today" matches the timeframe of the fixtures it is running against — Emma's bundled world
is built around ``PERSONA_ANCHOR``, but the loaders slide its dates by ``persona_shift()`` so
the RUNNING persona always sits around today() (recent, not frozen in 2024) while the JSON
stays the stable source of truth. Pin ASSISTANT_TODAY to the anchor and the shift is zero, so
tests and evals see the fixtures unchanged.
"""

import os
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta

# The date Emma's bundled persona fixtures (calendar, inbox, files) are built around. Kept as
# a reference so a persona/test run can anchor to it; it is NOT read directly by the runtime.
PERSONA_ANCHOR = "2024-05-15"


def today() -> str:
    """Today as an ISO date string (``YYYY-MM-DD``). ``ASSISTANT_TODAY`` overrides it (for a
    persona demo or a test anchored to dated fixtures); otherwise it is the real current date."""
    pinned = os.environ.get("ASSISTANT_TODAY")
    if pinned:
        return date.fromisoformat(
            pinned
        ).isoformat()  # validate; reject a malformed pin loudly
    return date.today().isoformat()


@contextmanager
def pinned(day: str) -> Iterator[None]:
    """Today pinned to `day` for the block, then as it was. Everything reads the clock
    at each call, so the tools, the date line and the persona's fixtures all follow.
    An eval written against dated fixtures pins the date itself with this, so its
    result does not depend on the day it is run or on the caller's environment."""
    before = os.environ.get("ASSISTANT_TODAY")
    os.environ["ASSISTANT_TODAY"] = day
    try:
        yield
    finally:
        if before is None:
            del os.environ["ASSISTANT_TODAY"]
        else:
            os.environ["ASSISTANT_TODAY"] = before


def date_line() -> str:
    """Today and the week ahead, spelled out for a model's instructions:

        Today is Wednesday, 2024-05-15. The next seven days: Thursday 2024-05-16, ...

    A model told nothing about the date invents one ("what's on my calendar today?" was
    looked up for 2025-01-01). Told only the date, it has to work out the weekday, and it
    gets that wrong too ("remind me friday" landed on a Thursday). Both are sums a small
    model fumbles, so the instructions carry the answers; dates further out still go
    through the date tools."""
    day = date.fromisoformat(today())
    ahead = ", ".join(
        f"{day + timedelta(days=n):%A %Y-%m-%d}" for n in range(1, 8)
    )  # %A is English: nothing in the app sets a locale
    return f"Today is {day:%A}, {day.isoformat()}. The next seven days: {ahead}."


def now() -> datetime:
    """The current timezone-aware moment. Honors an ``ASSISTANT_TODAY`` pin (at midnight UTC)
    so a pinned run's wall clock agrees with its calendar day."""
    pinned = os.environ.get("ASSISTANT_TODAY")
    if pinned:
        return datetime.fromisoformat(pinned).replace(tzinfo=UTC)
    return datetime.now(UTC)


def persona_shift() -> timedelta:
    """How far to slide the persona fixtures so their ``PERSONA_ANCHOR`` day lands on today(),
    preserving their relative structure (an event "tomorrow" stays "tomorrow"). Zero when
    today() IS the anchor (the pinned persona/test case), so fixtures load unchanged."""
    return date.fromisoformat(today()) - date.fromisoformat(PERSONA_ANCHOR)


def shift_iso(value: str) -> str:
    """Slide one ISO date or datetime string by ``persona_shift()``: the DATE part moves, the
    time and its exact formatting are preserved. A no-op when the shift is zero (so a pinned
    run returns the fixture's original strings byte-for-byte)."""
    shift = persona_shift()
    if not shift:
        return value
    datepart, sep, rest = value.partition("T")
    return f"{(date.fromisoformat(datepart) + shift).isoformat()}{sep}{rest}"
