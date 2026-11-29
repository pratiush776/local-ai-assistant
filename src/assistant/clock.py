"""The assistant's clock — one source of truth for "today".

Production reads the REAL current date, so the assistant's sense of time reflects reality.
A persona or test run pins the date via the ``ASSISTANT_TODAY`` env var (an ISO ``YYYY-MM-DD``)
so "today" matches the timeframe of the fixtures it is running against — Emma's bundled world
is built around ``PERSONA_ANCHOR`` today, but re-dating those fixtures to a recent date and
pinning this to match (or unsetting it entirely for real data) is a one-line change, not a
constant woven through the agent, tools and jobs.
"""

import os
from datetime import UTC, date, datetime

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
