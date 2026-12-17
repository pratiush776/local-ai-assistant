"""An activity can carry across dates while a calendar entry belongs to one day."""

import pytest
import test_morning_api as api
from test_today_ideas import change, choices

from assistant.today import week

demo = api.demo
ready = api.ready


@pytest.fixture
def client(ready, demo, monkeypatch):
    week.seed(demo)
    monkeypatch.setattr(week, "prepare", lambda *args, **kwargs: None)
    return ready


def local_events():
    return api.execute("SELECT * FROM events WHERE origin='local' ORDER BY start")


def test_undo_thursday_preserves_wednesday_and_reset_restores_its_link(client):
    wed = change(client, api.get(client), "place", "bridge", time="11:00")
    original = local_events()
    assert len(original) == 1
    thu = api.post(client, wed, "next_day")
    assert choices(thu)["bridge"]["scheduled_at"] is None
    placed = change(client, thu, "place", "bridge", time="11:30")
    assert choices(placed)["bridge"]["scheduled_at"] == "2026-12-17T11:30:00"
    assert len(local_events()) == 2
    change(client, placed, "place", "bridge", 409, time="13:00")

    undone = change(client, placed, "remove", "bridge")
    assert choices(undone)["bridge"]["scheduled_at"] is None
    assert local_events() == original
    reset = api.post(client, undone, "reset")
    assert choices(reset)["bridge"]["scheduled_at"] == "2026-12-16T11:00:00"
    change(client, reset, "remove", "bridge")
    assert not local_events()


def test_current_revision_cannot_remove_another_days_booking(client):
    wed = change(client, api.get(client), "place", "bridge", time="11:00")
    original = local_events()
    thu = api.post(client, wed, "next_day")
    change(client, thu, "remove", "bridge", 409)
    assert local_events() == original
    assert api.get(client) == thu


def test_friday_practice_must_fit_before_the_exam(client):
    thu = api.post(client, api.get(client), "next_day")
    fri = api.post(client, thu, "next_day")
    assert fri["at"].startswith("2026-12-18T08:48")
    for start in ("09:00", "10:30", "11:15"):
        change(client, fri, "place", "bridge", 409, time=start)
    assert not local_events()
    assert all(slot <= "08:55" for slot in choices(fri)["bridge"]["slots"])

    placed = change(client, fri, "place", "bridge", time="08:49")
    assert choices(placed)["bridge"]["scheduled_at"] == "2026-12-18T08:49:00"
    expired = api.post(client, placed, "advance")
    assert "bridge" not in choices(expired)
    change(client, expired, "place", "bridge", 409, time="11:15")
    change(client, expired, "remove", "bridge")
    assert not local_events()
