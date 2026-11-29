"""The assistant clock: the real date in production, pinnable via ASSISTANT_TODAY so a
persona/test run matches its dated fixtures. (conftest pins it to PERSONA_ANCHOR for the
suite; these tests override that to exercise the real-date default.)"""

from datetime import date

import pytest

from assistant import clock


def test_today_is_the_real_date_without_a_pin(monkeypatch):
    monkeypatch.delenv("ASSISTANT_TODAY", raising=False)
    assert clock.today() == date.today().isoformat()


def test_today_honors_the_pin(monkeypatch):
    monkeypatch.setenv("ASSISTANT_TODAY", "2026-01-15")
    assert clock.today() == "2026-01-15"


def test_a_malformed_pin_is_rejected_loudly(monkeypatch):
    monkeypatch.setenv("ASSISTANT_TODAY", "not-a-date")
    with pytest.raises(ValueError):
        clock.today()
