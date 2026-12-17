"""The morning API and real local calendar share a temporary demo profile."""

from datetime import datetime, timedelta

import test_morning_api as api

demo = api.demo
ready = api.ready


def change(client, state, action, idea_id, status=200, **fields):
    result = client.post(
        api.PATH + "/morning",
        json={
            "revision": state["revision"],
            "action": action,
            "idea_id": idea_id,
            **fields,
        },
    )
    assert result.status_code == status, result.text
    if status == 200:
        assert result.headers["cache-control"] == "no-store"
        return result.json()["morning"]


def choices(state):
    return {idea["id"]: idea for idea in state["ideas"]}


def test_place_reset_and_remove_one_calendar_event(ready, demo):
    original = api.execute("SELECT * FROM events ORDER BY id")
    offer = api.post(ready, api.get(ready), "advance")
    assert offer["nudge"] == "bridge"
    ideas = choices(offer)
    assert set(ideas) == {"bridge", "sketch", "music"}
    assert all(i["slots"] and i["scheduled_at"] is None for i in ideas.values())
    assert api.execute("SELECT * FROM events ORDER BY id") == original

    slot = ideas["bridge"]["slots"][0]
    placed = change(ready, offer, "place", "bridge", time=slot)
    (event,) = [item for item in placed["items"] if item["idea_id"]]
    assert event["idea_id"] == "bridge" and placed["nudge"] is None
    bridge = choices(placed)["bridge"]
    assert bridge["scheduled_at"] == event["start"] and not bridge["slots"]
    (row,) = api.execute("SELECT * FROM events WHERE origin='local'")
    begin = datetime.fromisoformat(row["start"])
    assert begin.strftime("%H:%M") == slot
    assert begin.isoformat() == event["start"] and row["title"] == bridge["title"]
    assert datetime.fromisoformat(row["end"]) - begin == timedelta(minutes=5)

    change(ready, offer, "remove", "bridge", 409)
    change(ready, offer, "place", "music", 409, time="14:00")
    assert api.get(api.client(demo)) == placed
    reset = api.post(ready, placed, "reset")
    assert choices(reset)["bridge"]["scheduled_at"] == event["start"]
    removed = change(ready, reset, "remove", "bridge")
    assert choices(removed)["bridge"]["scheduled_at"] is None
    assert api.execute("SELECT * FROM events ORDER BY id") == original


def test_new_reminder_blocks_an_advertised_slot_without_any_booking(ready):
    state = api.get(ready)
    slot = choices(state)["sketch"]["slots"][0]
    api.execute("UPDATE reminders SET time=?", slot)
    change(ready, state, "place", "sketch", 409, time=slot)
    current = api.get(ready)
    assert current["revision"] == state["revision"]
    assert slot not in choices(current)["sketch"]["slots"]
    assert not api.execute("SELECT 1 FROM events WHERE origin='local'")


def test_calendar_edits_and_unrelated_events_are_outside_today_control(ready):
    state = api.get(ready)
    change(ready, state, "remove", "studio", 409)
    change(ready, state, "place", "music", 422, time="12:07", title="Other")
    placed = change(ready, state, "place", "music", time="12:07")
    api.execute("UPDATE events SET title='My edit' WHERE origin='local'")
    change(ready, placed, "remove", "music", 409)
    current = api.get(ready)
    assert choices(current)["music"]["scheduled_at"] is None
    assert all(item["idea_id"] is None for item in current["items"])
    assert {item["title"] for item in current["items"]} >= {"Design studio", "My edit"}


def test_bridge_and_optional_exercises_finish_independently(ready):
    state = api.get(ready)
    change(ready, state, "complete", "bridge", 409)
    for action in ("start", "reveal", "next", "reveal", "next"):
        state = api.post(ready, state, action)
    assert set(choices(state)) == {"sketch", "music"} and state["nudge"] is None
    state = change(ready, state, "complete", "sketch")
    assert set(choices(api.get(ready))) == {"music"}
    state = change(ready, state, "complete", "music")
    assert not state["ideas"]
    assert not api.execute("SELECT 1 FROM events WHERE origin='local'")


def test_own_slot_allows_only_that_activity_to_start(ready):
    state = change(ready, api.get(ready), "place", "music", time="09:18")
    at_slot = api.post(ready, state, "advance")
    ideas = choices(at_slot)
    assert ideas["music"]["can_start"] and not ideas["sketch"]["can_start"]
    assert not at_slot["can_start"] and at_slot["nudge"] is None
    done = change(ready, at_slot, "complete", "music")
    music = choices(done)["music"]
    assert music["completed"] and not music["can_start"]
    assert music["scheduled_at"] == at_slot["at"]
    assert api.execute("SELECT 1 FROM events WHERE origin='local'")
