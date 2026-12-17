"""A quiet or busy day must leave a valid activity within reach."""

from datetime import UTC, datetime, timedelta

import pytest

from assistant.today import placement
from assistant.today.personal_timing import choose, if_started_now

NOW = datetime(2026, 12, 17, 9, 18)


def after(minutes):
    return NOW + timedelta(minutes=minutes)


def place(**changes):
    facts = {
        "at": NOW,
        "until": after(90),
        "minutes": 12,
        "free": 40,
        "items": [],
        "fresh": True,
        "allowed": True,
        "quiet": False,
        "handled": False,
        "scheduled": False,
        "deferred": False,
        "nudged": False,
        "opening": False,
        "ready": True,
        "competing": False,
    }
    return choose(**(facts | changes))


def event(begin, end, leave=None):
    return {
        "kind": "event",
        "start": after(begin).isoformat(),
        "end": after(end).isoformat(),
        "leave_at": None if leave is None else after(leave).isoformat(),
    }


def reminder(due):
    return {"kind": "reminder", "start": after(due).isoformat(), "end": None}


def test_one_interruption_per_goal_even_when_a_correction_is_fresh():
    assert place(opening=True) == "suggest"
    assert place() == "offer"
    assert place(nudged=True) == "shelf"
    assert place(nudged=True, fresh=True, opening=True) == "shelf"
    assert place(handled=True, nudged=True, quiet=True) == "hide"


@pytest.mark.parametrize("allowed", [False, None, 1, "yes"])
def test_view_permission_alone_never_grants_an_interruption(allowed):
    assert place(allowed=allowed) == "suggest"


@pytest.mark.parametrize(
    "change",
    [
        {"deferred": True},
        {"quiet": True},
        {"scheduled": True},
        {"competing": True},
        {"ready": False},
        {"fresh": False},
        {"free": None},
        {"free": 16},
    ],
)
def test_keep_for_manual_use_only(change):
    assert place(**change) == "shelf"
    assert place(opening=True, **change) == "shelf"


def test_respect_expiry_and_leave_room_for_transition():
    assert place(until=after(17), free=17) == "offer"
    assert place(until=after(16)) == "shelf"
    assert place(until=after(12)) == "shelf"
    assert place(until=after(11)) == "hide"
    # Existing placement may already be underway.
    assert place(until=after(11), scheduled=True) == "shelf"
    assert place(until=NOW, scheduled=True) == "hide"


@pytest.mark.parametrize(
    "change",
    [
        {"minutes": True},
        {"minutes": 0},
        {"minutes": 1441},
        {"until": None},
        {"until": NOW.replace(tzinfo=UTC)},
    ],
)
def test_invalid_opportunity_is_withdrawn(change):
    assert place(**change) == "hide"


@pytest.mark.parametrize(
    "block",
    [
        event(-1, 1),
        event(0, 60),
        event(16, 50),
        event(30, 45, leave=-1),
        event(30, 45, leave=16),
        reminder(0),
        reminder(16),
        {"kind": "event", "start": "later"},
        event(20, 50, leave=35),
    ],
)
def test_stale_free_estimate_cannot_override_the_schedule(block):
    assert place(items=[event(45, 60), block]) == "shelf"


def test_boundary_events_and_reminders_leave_a_contiguous_opening():
    items = [reminder(-1), event(-30, 0), reminder(17), event(30, 45, leave=17)]
    assert place(items=items, free=17) == "offer"
    assert place(at=NOW.replace(hour=23, minute=50), until=after(1440)) == "shelf"


def test_busy_now_can_still_place_an_activity_that_fits_later():
    items = [event(-2, 12)]
    # The first free minute starts a 12-minute slot ending exactly at expiry.
    assert place(free=0, items=items, until=after(24)) == "shelf"
    assert placement.validate("09:30", 12, NOW, items) == (after(12), after(24))


def test_priority_change_releases_the_same_day_without_renewing_an_invitation():
    assert place(competing=True) == "shelf"
    assert place(at=after(30)) == "offer"
    assert place(at=after(45), nudged=True) == "shelf"
    assert place(at=after(1440), until=after(2880), fresh=False) == "shelf"


def test_projection_does_not_turn_midnight_into_a_commitment():
    estimate = if_started_now(at=NOW, minutes=12, free=882, items=[])
    assert estimate.finish_at == after(12)
    assert estimate.minutes_left_after is None and estimate.free_until is None
    assert if_started_now(at=NOW, minutes=12, free=883, items=[]) is None


@pytest.mark.parametrize(
    "change",
    [
        {"at": NOW.replace(tzinfo=UTC)},
        {"minutes": True},
        {"minutes": 0},
        {"free": None},
        {"free": 16},
        {"items": [reminder(25), reminder(40)]},
        {"items": [event(50, 60, leave=25), reminder(40)]},
        {"items": [{"kind": "reminder", "start": "unknown"}]},
    ],
)
def test_projection_requires_a_valid_uninterrupted_opening(change):
    case = {"at": NOW, "minutes": 12, "free": 40, "items": [reminder(40)]}
    assert if_started_now(**(case | change)) is None


def test_reasons_use_departure_and_reminders_not_assumed_calendar_gaps():
    from assistant.today.personal_timing import explain

    def why(free, items):
        return explain(
            key="mine", at=NOW, until=after(120), minutes=12, free=free, items=items
        )

    travel = event(42, 90, leave=32)
    assert "9:30 AM" in why(32, [travel])
    assert "20 minutes before you need to leave at 9:50 AM" in why(32, [travel])
    assert "reminder is due" in why(20, [travel, reminder(20)])
    assert "for later" in why(16, [reminder(16)])
    assert "can’t verify" in why(None, [])
    assert "calendar conflict" in why(882, [])
    assert "on your calendar" in why(0, [dict(event(0, 12), idea_id="mine")])
