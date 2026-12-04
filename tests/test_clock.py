"""The assistant clock: the real date in production, pinnable via ASSISTANT_TODAY so a
persona/test run matches its dated fixtures. (conftest pins it to PERSONA_ANCHOR for the
suite; these tests override that to exercise the real-date default.)"""

import os
from datetime import date, timedelta

import pytest

from assistant import clock


def test_today_is_the_real_date_without_a_pin(monkeypatch):
    monkeypatch.delenv("ASSISTANT_TODAY", raising=False)
    assert clock.today() == date.today().isoformat()


def test_today_honors_the_pin(monkeypatch):
    monkeypatch.setenv("ASSISTANT_TODAY", "2026-01-15")
    assert clock.today() == "2026-01-15"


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
