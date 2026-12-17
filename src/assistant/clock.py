"""The assistant's clock — one source of truth for "today".

Production reads the REAL current date, so the assistant's sense of time reflects reality.
A persona or test run pins the date via the ``ASSISTANT_TODAY`` env var (an ISO ``YYYY-MM-DD``)
so "today" matches the timeframe of the fixtures it is running against — Emma's bundled world
is built around ``PERSONA_ANCHOR``, but the loaders slide its dates by ``persona_shift()`` so
the RUNNING persona always sits around today() (recent, not frozen in 2024) while the JSON
stays the stable source of truth. Pin ASSISTANT_TODAY to the anchor and the shift is zero, so
tests and evals see the fixtures unchanged.

It also holds the clock's style (`style`): 12-hour or 24-hour, month or day first, as the
Mac's clock writes them, pinnable via ``ASSISTANT_CLOCK``.
"""

import functools
import os
import re
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from typing import NamedTuple

# The date Emma's bundled persona fixtures (calendar, inbox, files) are built around. Kept as
# a reference so a persona/test run can anchor to it; it is NOT read directly by the runtime.
PERSONA_ANCHOR = "2024-05-15"


class Style(NamedTuple):
    """How times and dates are written, as the Mac's clock writes them."""

    twelve_hour: bool  # 5:00 PM, else 17:00
    month_first: bool  # December 10, else 10 December


US = Style(twelve_hour=True, month_first=True)
TWENTY_FOUR_HOUR = Style(twelve_hour=False, month_first=False)

# ``ASSISTANT_CLOCK`` pins the style for a test or a pinned run, as ``ASSISTANT_TODAY``
# pins the day; unset, the style is read from the Mac.
PINNED_STYLES = {"us": US, "24-hour": TWENTY_FOUR_HOUR}


def style() -> Style:
    """The clock style: the ``ASSISTANT_CLOCK`` pin (``us`` or ``24-hour``), else the
    Mac's own (`_mac_style`)."""
    pinned = os.environ.get("ASSISTANT_CLOCK")
    if pinned:
        if pinned not in PINNED_STYLES:  # reject a malformed pin loudly
            raise ValueError(
                f"ASSISTANT_CLOCK is {pinned!r}; give one of {', '.join(PINNED_STYLES)}"
            )
        return PINNED_STYLES[pinned]
    return _mac_style()


def _setting(name: str) -> str | None:
    """A global setting of the Mac (``defaults read -g``), or None when it is not set
    or can not be read (not a Mac, no ``defaults``)."""
    try:
        read = subprocess.run(
            ["defaults", "read", "-g", name],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return read.stdout.strip() if read.returncode == 0 else None


@functools.cache
def _mac_style() -> Style:
    """The style of the Mac's clock, read once. Month first in the US region; the hour
    style the user forced (System Settings, 24-hour time), else 12-hour in the US region
    and 24-hour elsewhere. A Mac whose region can not be read is written in the US style."""
    locale = _setting("AppleLocale")  # 'en_US', 'en_GB@rg=uszzzz', 'fr-FR'
    if locale is None:
        return US
    named = re.search(r"rg=([a-z]{2})", locale, re.IGNORECASE) or re.search(
        r"[_-]([a-z]{2})(?![a-z])", locale, re.IGNORECASE
    )
    us = named is not None and named[1].upper() == "US"
    if _setting("AppleICUForce12HourTime") == "1":
        twelve_hour = True
    elif _setting("AppleICUForce24HourTime") == "1":
        twelve_hour = False
    else:
        twelve_hour = us
    return Style(twelve_hour=twelve_hour, month_first=us)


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
        if os.environ.get("ASSISTANT_LOCAL_TIME"):
            return local_now().astimezone(UTC)
        return datetime.fromisoformat(pinned).replace(tzinfo=UTC)
    return datetime.now(UTC)


def _wall_clock() -> datetime:
    """The machine's own local moment, whatever the pin."""
    return datetime.now().astimezone()


def local_now() -> datetime:
    """The local moment now, in the machine's time zone. In a run with
    ``ASSISTANT_TODAY`` pinned it is the pinned day at the real local time of day, so a
    pinned run's day is its pinned day and its time of day moves on as the clock does."""
    # Only a stepped fictional clock pins both the date and the local time.
    if os.environ.get("ASSISTANT_TODAY") and (
        at := os.environ.get("ASSISTANT_LOCAL_TIME")
    ):
        return datetime.fromisoformat(f"{today()}T{at}").astimezone()
    real = _wall_clock()
    if not os.environ.get("ASSISTANT_TODAY"):
        return real
    return datetime.combine(date.fromisoformat(today()), real.timetz())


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
