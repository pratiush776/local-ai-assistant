"""When each message was written, on the person's clock (`context.history`)."""

import time
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import pytest

from assistant import clock
from assistant.context.history import local_times


@pytest.fixture(autouse=True)
def new_york(monkeypatch):
    monkeypatch.delenv("ASSISTANT_TODAY", raising=False)
    monkeypatch.setenv("TZ", "America/New_York")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def entry(id, created_at, kind="user"):
    return SimpleNamespace(id=id, kind=kind, created_at=created_at)


def shown(times):
    return {id: f"{at:%Y-%m-%d %H:%M}" for id, at in times.items()}


def test_each_message_is_read_with_the_offset_of_its_own_moment():
    entries = [
        entry(1, "2024-01-10T02:30:00+00:00"),  # winter: five hours behind
        entry(2, "2024-07-10T02:30:00+00:00"),  # summer: four
        entry(3, "2024-07-10T02:31:00+00:00", kind="assistant"),
    ]
    assert shown(local_times(entries)) == {
        1: "2024-01-09 21:30",
        2: "2024-07-09 22:30",
    }


def test_a_message_with_no_usable_time_is_left_out():
    broken = ["", "yesterday", None, "2024-07-10T02:30:00"]  # the last has no offset
    entries = [entry(n, stamp) for n, stamp in enumerate(broken)]
    assert local_times([*entries, entry(9, "2024-07-10T16:00:00+00:00")]).keys() == {9}


def test_with_the_day_pinned_a_message_of_today_is_of_the_pinned_day(monkeypatch):
    monkeypatch.setenv("ASSISTANT_TODAY", "2024-05-16")
    real = date.today()
    noon = f"{real}T16:00:00+00:00"
    before = f"{real - timedelta(days=2)}T16:00:00+00:00"
    days = [
        at.date() for at in local_times([entry(1, before), entry(2, noon)]).values()
    ]
    assert days == [date(2024, 5, 14), date(2024, 5, 16)]


def test_with_the_time_pinned_too_a_message_of_now_is_of_that_time(monkeypatch):
    clock._slide.cache_clear()
    monkeypatch.setenv("ASSISTANT_TODAY", "2024-07-16")  # summer, whatever today is
    monkeypatch.setenv("ASSISTANT_LOCAL_TIME", "08:00")
    now = datetime(2026, 1, 20, 23, 30).astimezone()
    monkeypatch.setattr(clock, "_wall_clock", lambda: now)
    entries = [entry(1, now.astimezone(UTC).isoformat())]
    assert shown(local_times(entries)) == {1: "2024-07-16 08:00"}
    # and it keeps that time while the machine's clock moves on
    now += timedelta(minutes=10)
    entries.append(entry(2, now.astimezone(UTC).isoformat()))
    assert shown(local_times(entries)) == {
        1: "2024-07-16 08:00",
        2: "2024-07-16 08:10",
    }
    clock._slide.cache_clear()
