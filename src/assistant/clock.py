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
