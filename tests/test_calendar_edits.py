"""Edits made in Today use the same temporary demo calendar seen on a new GET."""

import pytest
import test_continuity as trials
import test_morning_api as api
from test_continuity import post
from test_today_ideas import choices

demo = api.demo
ready = api.ready
trial = trials.trial


def by_kind(day, kind):
    return next(i for i in day["items"] if i["kind"] == kind)


def edit(c, d, i, at, status=200, **fields):
    return post(c, d, "edit_item", status, item_id=i["item_id"], time=at, **fields)


def booked(day):
    return next(i for i in day["items"] if i["idea_id"])


def test_evening_placement_and_edit_survive_reload(trial, ready, demo):
    d = api.get(ready)
    key = d["suggested_id"]
    placed = post(ready, d, "place", idea_id=key, time="17:00", minutes=60)
    assert not placed["suggested_id"]
    item = booked(placed)
    assert item["start"] == by_kind(placed, "reminder")["start"]
    assert item["end"].endswith("18:00:00")
    assert choices(placed)[key]["minutes"] == 60
    moved = edit(
        ready, placed, item, "19:15", minutes=27, title="  Record a soundscape  "
    )
    assert api.get(api.client(demo)) == moved
    assert booked(moved)["title"] == "Record a soundscape"
    assert booked(moved)["end"].endswith("19:42:00")
    assert choices(moved)[key]["minutes"] == 27
    detail = next(f for f in moved["findings"] if f["id"] == key)["personal"]
    assert detail["minutes"] == 27 and "7:15 PM" in detail["timing"]
    assert detail["title"] == "Record a soundscape"
    edit(ready, placed, item, "16:00", 409)
    assert api.get(ready) == moved
    removed = post(ready, moved, "remove", idea_id=key)
    assert choices(removed)[key]["scheduled_at"] is None
    assert choices(removed)[key]["minutes"] == choices(d)[key]["minutes"]


def test_studio_move_rechecks_departure_notice_and_offer(trial, ready):
    d = api.get(ready)
    studio = by_kind(d, "event")
    assert (
        studio["update"] and d["suggested_id"] and not by_kind(d, "upcoming")["item_id"]
    )
    moved = edit(ready, d, studio, "09:07", title="Print workshop", minutes=49)
    current = by_kind(moved, "event")
    assert current["leave_at"].endswith("08:57:00") and not current["update"]
    assert current["end"].endswith("09:56:00") and moved["minutes_free"] == 9
    assert not moved["suggested_id"] and not moved["nudge"]
    assert not any(f["kind"] == "update" for f in moved["findings"])
    assert api.get(ready) == moved


def test_reminder_and_external_change(trial, ready):
    d = api.get(ready)
    item = by_kind(d, "reminder")
    edit(ready, d, item, "09:00", 409, minutes=10)
    moved = edit(ready, d, item, "08:51", title="Collect ticket")
    assert moved["minutes_free"] == 3 and not moved["suggested_id"]
    assert by_kind(moved, "reminder")["title"] == "Collect ticket"
    again = by_kind(moved, "reminder")
    api.execute("UPDATE reminders SET text='Ticket collected'")
    edit(ready, moved, again, "17:15", 409)
    assert by_kind(api.get(ready), "reminder")["title"] == "Ticket collected"


def test_overlaps_in_both_travel_directions_and_unknowns_roll_back(trial, ready):
    d = post(ready, api.get(ready), "place", idea_id="music", time="14:00", minutes=25)
    item = booked(d)
    studio = by_kind(d, "event")
    edit(ready, d, item, "09:45", 409)
    edit(ready, d, studio, "14:30", 409)
    edit(ready, d, item, "10:20", 409)
    edit(ready, d, item, "23:55", 409)
    edit(ready, d, item, "16:50", 409)
    edit(ready, d, {"item_id": "studio"}, "11:00", 409)
    edit(ready, d, studio, "00:08", 409)
    assert api.get(ready) == d
    past = edit(ready, d, studio, "07:00")
    assert by_kind(past, "event")["end"].endswith("08:00:00")


@pytest.mark.parametrize(
    "data",
    [
        {"minutes": True},
        {"minutes": 0},
        {"minutes": 1441},
        {"minutes": 2.5},
        {"title": " "},
        {"title": "Line\nbreak"},
        {"idea_id": "music"},
    ],
)
def test_strict_edit_contract(ready, data):
    d = api.get(ready)
    edit(ready, d, by_kind(d, "event"), "12:00", 422, **data)
    assert api.get(ready) == d


def test_claims_do_not_follow_an_external_event_change(ready):
    d = api.get(ready)
    item = by_kind(d, "event")
    api.execute("UPDATE events SET start='2026-12-16T10:15' WHERE id='studio'")
    edit(ready, d, item, "11:00", 409)
    assert by_kind(api.get(ready), "event")["start"].endswith("10:15:00")


def test_exam_deadline_applies_to_both_custom_duration_and_move(
    ready, demo, monkeypatch
):
    from assistant.today import week

    week.seed(demo)
    monkeypatch.setattr(week, "prepare", lambda *a, **k: None)
    d = api.post(ready, api.get(ready), "next_day")
    fri = api.post(ready, d, "next_day")
    post(ready, fri, "place", 409, idea_id="bridge", time="08:49", minutes=12)
    placed = post(ready, fri, "place", idea_id="bridge", time="08:49", minutes=11)
    edit(ready, placed, booked(placed), "11:00", 409)
    assert api.get(ready) == placed


def test_edited_bridge_has_the_same_title_and_duration_everywhere(ready):
    d = post(ready, api.get(ready), "place", idea_id="bridge", time="13:00", minutes=18)
    updated = edit(ready, d, booked(d), "09:18", minutes=21, title="Timed revision")
    assert updated["exercise"]["minutes"] == choices(updated)["bridge"]["minutes"] == 21
    assert updated["exercise"]["title"] == booked(updated)["title"] == "Timed revision"
    api.execute("UPDATE events SET title=title WHERE origin='local'")
    edit(ready, updated, booked(updated), "15:00", 409)
    assert not api.execute("SELECT 1 FROM morning_placements")
