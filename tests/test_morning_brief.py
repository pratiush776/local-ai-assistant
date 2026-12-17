import json
from copy import deepcopy
from datetime import datetime
from pathlib import Path

import pytest

from assistant.today import brief

NOW = datetime(2026, 12, 16, 9, 18)


@pytest.fixture
def data():
    return json.loads(Path(brief.__file__).with_name("mira.json").read_text())


def test_dated_brief_preserves_conflicting_sources_without_mutating_them(data):
    original = deepcopy(data)
    result = brief.project(data, datetime(2026, 12, 16, 8, 48))
    assert data == original
    assert result["mail_available"] is True
    assert result["minutes_free"] == 62
    event, reminder, exam = result["items"]
    assert event == {
        "kind": "event",
        "title": "Design studio",
        "start": "2026-12-16T10:00:00",
        "end": "2026-12-16T11:00:00",
        "location": "West Hall 204",
        "leave_at": "2026-12-16T09:50:00",
        "update": {
            "subject": "Room update for Wednesday",
            "received": "2026-12-16T06:40:00",
            "body": data["mail"][0]["body"],
            "location": "West Hall 210",
        },
    }
    assert reminder["kind"] == "reminder"
    assert reminder["start"] == "2026-12-16T17:00:00"
    assert reminder["end"] is None
    assert exam["kind"] == "upcoming"
    assert exam["start"] == "2026-12-18T09:00:00"
    assert "sketchbooks" not in json.dumps(result)


def test_unavailable_mail_is_distinct_from_no_mail_yet(data):
    before = brief.project(data, NOW.replace(hour=6))
    assert before["mail_available"] is True
    assert before["items"][0]["update"] is None
    data["mail_available"] = False
    offline = brief.project(data, NOW)
    assert offline["mail_available"] is False
    assert offline["items"] == before["items"]
    assert offline["minutes_free"] == 32


@pytest.mark.parametrize(
    "collection, changes",
    [
        ("updates", {"old": "West Hall 203"}),
        ("updates", {"new": "West Hall 211"}),
        ("updates", {"mail": "sale"}),
        ("updates", {"new": 210}),
        ("calendar", {"title": "Studio tour"}),
        ("calendar", {"location": "West Hall 210"}),
        ("mail", {"received": "2026-12-15T06:40:00"}),
        ("mail", {"subject": "Room update for Thursday"}),
        (
            "mail",
            {
                "body": "Today's 10 am Design studio will NOT meet in West Hall 210 instead of 204."
            },
        ),
    ],
)
def test_unsupported_room_change_withheld(data, collection, changes):
    data[collection][0].update(changes)
    assert brief.project(data, NOW)["items"][0]["update"] is None


def test_move_recomputes_leave_time_and_invalidates_mail(data):
    data["calendar"][0]["start"] = "2026-12-16T09:40:00"
    moved = brief.project(data, NOW)
    assert moved["minutes_free"] == 12
    assert moved["items"][0]["leave_at"] == "2026-12-16T09:30:00"
    assert moved["items"][0]["update"] is None


@pytest.mark.parametrize(
    "record, changes",
    [
        ("walk-time", {"event": "exam"}),
        ("walk-time", {"applies_on": "2026-12-17"}),
        ("walk-time", {"minutes": 2}),
        ("walk-time", {"source": "missing"}),
        ("chat-walk", {"author": "assistant"}),
        ("chat-walk", {"at": "2026-12-14T10:00:00"}),
        ("chat-walk", {"text": "I might not walk."}),
    ],
)
def test_no_walk_estimate_without_support(data, record, changes):
    rows = data["messages"] + data["knowledge"]
    next(row for row in rows if row["id"] == record).update(changes)
    result = brief.project(data, NOW)
    assert result["minutes_free"] is None
    assert result["items"][0]["leave_at"] is None


def test_open_due_point_bounds_only_the_current_interval(data):
    data["reminders"][0]["due"] = "2026-12-16T09:21:00"
    result = brief.project(data, NOW)
    assert result["minutes_free"] == 3
    assert result["items"][0]["kind"] == "reminder"
    assert brief.project(data, NOW.replace(minute=21))["minutes_free"] == 0
    assert brief.project(data, NOW.replace(minute=22))["minutes_free"] == 28
    data["reminders"][0]["done"] = True
    result = brief.project(data, NOW)
    assert result["minutes_free"] == 32
    assert all(i["kind"] != "reminder" for i in result["items"])


def test_other_commitments_bound_gap_even_across_midnight(data):
    call = {
        "id": "call",
        "title": "Call",
        "start": "2026-12-16T09:25:30",
        "end": "2026-12-16T09:32:00",
    }
    data["calendar"].append(call)
    assert brief.project(data, NOW)["minutes_free"] == 7
    call["start"] = "2026-12-15T23:59:00"
    assert brief.project(data, NOW)["minutes_free"] == 0
    assert brief.project(data, NOW.replace(minute=32))["minutes_free"] == 18
    call["start"] = "unknown"
    assert brief.project(data, NOW)["minutes_free"] is None


def test_local_time_and_day_boundaries(data):
    assert (
        brief.project(data, datetime.fromisoformat("2026-12-16T14:46:00Z"))[
            "minutes_free"
        ]
        == 4
    )
    assert brief.project(data, NOW.replace(minute=50))["minutes_free"] == 0
    assert brief.project(data, NOW.replace(hour=10))["minutes_free"] == 0
    # The next boundary after studio is the open 5 PM reminder.
    assert brief.project(data, NOW.replace(hour=11))["minutes_free"] == 342
    (exam,) = brief.project(data, NOW.replace(day=18))["items"]
    assert exam["kind"] == "event"
    assert exam["leave_at"] is None


def test_ambiguous_references_are_withheld(data):
    data["mail"].append(dict(data["mail"][0]))
    data["knowledge"].append(
        next(item for item in data["knowledge"] if item["id"] == "walk-time")
    )
    result = brief.project(data, NOW)
    assert result["items"][0]["update"] is None
    assert result["items"][0]["leave_at"] is None
    assert result["minutes_free"] is None


def test_no_claim_from_unannotated_mail_or_missing_walk(data):
    data["updates"].clear()
    data["knowledge"].clear()
    result = brief.project(data, NOW)
    event, _, exam = result["items"]
    assert event["location"] == "West Hall 204"
    assert event["update"] is None
    assert result["minutes_free"] is None
    assert exam["title"] == "Structures exam"
