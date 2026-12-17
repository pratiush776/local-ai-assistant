"""The assistant clock: the real date in production, pinnable via ASSISTANT_TODAY so a
persona/test run matches its dated fixtures. (conftest pins it to PERSONA_ANCHOR for the
suite; these tests override that to exercise the real-date default.)"""

import os
from datetime import date, datetime, time, timedelta

import pytest

from assistant import clock


def test_today_is_the_real_date_without_a_pin(monkeypatch):
    monkeypatch.delenv("ASSISTANT_TODAY", raising=False)
    assert clock.today() == date.today().isoformat()


def test_today_honors_the_pin(monkeypatch):
    monkeypatch.setenv("ASSISTANT_TODAY", "2026-01-15")
    assert clock.today() == "2026-01-15"


def test_demo_wall_time_and_timestamps_agree_across_a_clock_step(monkeypatch):
    monkeypatch.setenv("ASSISTANT_TODAY", "2026-12-16")
    for at in ("08:48:00", "09:18:00"):
        monkeypatch.setenv("ASSISTANT_LOCAL_TIME", at)
        local = clock.local_now()
        assert local.replace(tzinfo=None).isoformat() == f"2026-12-16T{at}"
        assert clock.now() == local


def test_pinned_sets_the_day_for_a_block_and_puts_back_what_was_there(monkeypatch):
    monkeypatch.setenv("ASSISTANT_TODAY", "2026-01-15")
    with clock.pinned("2024-05-15"):
        assert clock.today() == "2024-05-15"
    assert clock.today() == "2026-01-15"

    monkeypatch.delenv("ASSISTANT_TODAY")
    with pytest.raises(RuntimeError), clock.pinned("2024-05-15"):
        raise RuntimeError("the block failed")
    assert "ASSISTANT_TODAY" not in os.environ  # nothing was pinned before: nothing is


def test_a_malformed_pin_is_rejected_loudly(monkeypatch):
    monkeypatch.setenv("ASSISTANT_TODAY", "not-a-date")
    with pytest.raises(ValueError):
        clock.today()


def test_persona_shift_is_zero_when_pinned_to_the_anchor(monkeypatch):
    monkeypatch.setenv("ASSISTANT_TODAY", clock.PERSONA_ANCHOR)
    assert clock.persona_shift() == timedelta(0)
    # so a pinned run returns fixture strings byte-for-byte (tests/evals load 2024 unchanged)
    assert clock.shift_iso("2024-05-14T18:00") == "2024-05-14T18:00"
    assert clock.shift_iso("2024-03-27T20:17:00") == "2024-03-27T20:17:00"


def test_shift_slides_the_date_and_preserves_the_time_format(monkeypatch):
    # anchor 2024-05-15 -> pin 2024-05-20 is +5 days; the time and its precision are preserved
    monkeypatch.setenv("ASSISTANT_TODAY", "2024-05-20")
    assert clock.shift_iso("2024-05-14T18:00") == "2024-05-19T18:00"
    assert clock.shift_iso("2024-03-27T20:17:00") == "2024-04-01T20:17:00"
    assert (
        clock.shift_iso("2024-05-15") == "2024-05-20"
    )  # the anchor day lands on today()


def test_the_date_line_spells_out_the_weekday_and_the_week_ahead(monkeypatch):
    monkeypatch.setenv("ASSISTANT_TODAY", "2024-05-15")
    assert clock.date_line() == (
        "Today is Wednesday, 2024-05-15. The next seven days: Thursday 2024-05-16, "
        "Friday 2024-05-17, Saturday 2024-05-18, Sunday 2024-05-19, Monday 2024-05-20, "
        "Tuesday 2024-05-21, Wednesday 2024-05-22."
    )
    # across a month end and a year end the dates still come from the calendar
    monkeypatch.setenv("ASSISTANT_TODAY", "2026-12-30")
    line = clock.date_line()
    assert line.startswith("Today is Wednesday, 2026-12-30.")
    assert "Friday 2027-01-01" in line and line.endswith("Wednesday 2027-01-06.")


# ---------- the local moment now ----------


def test_the_local_moment_now_is_the_machines_without_a_pin(monkeypatch):
    monkeypatch.delenv("ASSISTANT_TODAY")
    real = datetime(2026, 12, 4, 11, 39, 12).astimezone()
    monkeypatch.setattr(clock, "_wall_clock", lambda: real)
    assert clock.local_now() == real


def test_a_pinned_run_is_the_pinned_day_at_the_real_time_of_day(monkeypatch):
    monkeypatch.setenv("ASSISTANT_TODAY", "2024-05-15")
    real = datetime(2026, 12, 4, 23, 58, 30).astimezone()
    monkeypatch.setattr(clock, "_wall_clock", lambda: real)
    now = clock.local_now()
    assert (now.date(), now.time(), now.utcoffset()) == (
        date(2024, 5, 15),
        time(23, 58, 30),
        real.utcoffset(),
    )


def test_the_machine_clock_is_local_and_aware():
    assert clock._wall_clock().utcoffset() is not None


# ---------- the clock's style ----------


def test_the_style_pin_names_one_of_two_styles(monkeypatch):
    monkeypatch.setenv("ASSISTANT_CLOCK", "us")
    assert clock.style() == clock.Style(twelve_hour=True, month_first=True)
    monkeypatch.setenv("ASSISTANT_CLOCK", "24-hour")
    assert clock.style() == clock.Style(twelve_hour=False, month_first=False)


def test_a_malformed_style_pin_is_rejected_loudly(monkeypatch):
    monkeypatch.setenv("ASSISTANT_CLOCK", "12h")
    with pytest.raises(ValueError):
        clock.style()


def mac(monkeypatch, **settings):
    """The style of a Mac whose global settings are `settings` (absent ones are not
    set), read fresh."""
    monkeypatch.delenv("ASSISTANT_CLOCK")
    monkeypatch.setattr(clock, "_setting", settings.get)
    clock._mac_style.cache_clear()
    try:
        return clock.style()
    finally:
        clock._mac_style.cache_clear()


@pytest.mark.parametrize(
    ("settings", "style"),
    [
        ({"AppleLocale": "en_US"}, (True, True)),  # this Mac
        ({"AppleLocale": "en_US", "AppleICUForce24HourTime": "1"}, (False, True)),
        ({"AppleLocale": "en_GB"}, (False, False)),
        ({"AppleLocale": "en_GB", "AppleICUForce12HourTime": "1"}, (True, False)),
        ({"AppleLocale": "en_GB", "AppleICUForce24HourTime": "0"}, (False, False)),
        ({"AppleLocale": "fr-FR"}, (False, False)),
        ({"AppleLocale": "en_GB@rg=uszzzz"}, (True, True)),  # the region set apart
        ({"AppleLocale": "en_US@calendar=gregorian"}, (True, True)),
        ({}, (True, True)),  # unreadable: the US style
    ],
)
def test_the_style_is_read_from_the_macs_region_and_forced_hour(
    monkeypatch, settings, style
):
    assert mac(monkeypatch, **settings) == clock.Style(*style)


def test_the_mac_is_read_once(monkeypatch):
    monkeypatch.delenv("ASSISTANT_CLOCK")
    read = []
    monkeypatch.setattr(clock, "_setting", lambda name: read.append(name) or None)
    clock._mac_style.cache_clear()
    try:
        clock.style()
        clock.style()
    finally:
        clock._mac_style.cache_clear()
    assert read == ["AppleLocale"]


def test_a_setting_that_can_not_be_read_is_none(monkeypatch):
    def missing(*args, **kwargs):
        raise FileNotFoundError("defaults")

    monkeypatch.setattr(clock.subprocess, "run", missing)
    assert clock._setting("AppleLocale") is None
