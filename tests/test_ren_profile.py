"""Ren's raw conversation contains no authored intentions or task questions."""

from datetime import datetime, timedelta

import pytest

from assistant.today import (
    continuity,
    decision_notes,
    demo_profiles,
    mira,
    morning,
    personal_match,
    week,
)
from assistant.tools import store

PROFILE = "demo-ren"
OPENING = datetime.combine(week.FIRST, week.OPENING)
ACTIONS = [
    ("k9vr", "sew four felt stars onto the Moonrise backdrop", "a4js", "r2bc"),
    ("q3ax", "label three lantern cables for the Harbour puppet show", "v1mn", "h5qt"),
]


def test_ordinary_turns_without_per_task_setup():
    scene = demo_profiles.section(PROFILE, "morning")
    chats = scene["messages"]
    assert [m["at"] for m in chats] == sorted(m["at"] for m in chats)
    assert all(
        set(m) == {"id", "thread", "at", "author", "text", "approved"} for m in chats
    )
    assert {m["author"] for m in chats} == {"owner", "assistant"}
    assert len({m["id"] for m in chats}) == len(chats) <= 12
    assert not scene["owner_approved_links"] and not scene["preferences"]
    for area in ("personal", "projects"):
        data = demo_profiles.section(PROFILE, area)
        assert data["conversation"] and data["discover_links"]
        assert data["goals"] == []
        assert not any(
            {"goal", "role", "linked_idea", "message_id"} & row.keys()
            for row in data["notes"]
        )

    def active(at):
        return {m["id"] for m in chats if m["approved"] and m["at"] <= at.isoformat()}

    opening = active(OPENING)
    assert {"e8sk", "m2pn", "k9vr", "q3ax", "y4gz", "w7lm"} <= opening
    assert "f8rn" not in opening
    assert active(OPENING + timedelta(days=1)) - opening == {"b1qo"}


@pytest.mark.parametrize("message,action,material,guide", ACTIONS)
def test_possible_actions_are_grounded_in_available_notes(
    message, action, material, guide
):
    # Only this check is given reference pairs. The demo must infer both
    # activities, then independently check the method against the inventory.
    chats = demo_profiles.section(PROFILE, "morning")["messages"]
    source = next(m for m in chats if m["id"] == message)
    assert (
        source["author"] == "owner" and source["approved"] and action in source["text"]
    )
    notes = demo_profiles.section(PROFILE, "personal")["notes"]
    available = [
        {**n, "role": "technique" if "minutes" in n else "material"}
        for n in notes
        if n["approved"] and n["available"] <= OPENING.isoformat()
    ]
    goal = "I want to " + action
    pair = {"material": material, "technique": guide}
    assert personal_match.valid(goal, available, pair)
    assert personal_match.valid(goal, available[::-1], pair)
    note_text = {n["id"]: n["text"] for n in available}
    assert personal_match.can_highlight(goal, note_text[material], note_text[guide])


@pytest.fixture
def ren_db(tmp_path, monkeypatch):
    db_path = tmp_path / "ren.db"
    monkeypatch.setattr(store, "DB_PATH", db_path)
    monkeypatch.setattr(store, "_db_ready", False)
    monkeypatch.delenv("ASSISTANT_DEMO_CALENDAR", raising=False)
    mira.seed(profile=PROFILE)
    week.seed(db_path, deeper=True)
    continuity.seed(db_path, OPENING, discovery=True)
    return db_path


def test_delivery_change_preserves_the_next_day_commitments(ren_db):
    db_path = ren_db
    d = morning.access(db_path).morning
    assert d.name == "Ren" and d.minutes_free == 97 and d.nudge is None
    with store.connect() as db:
        ids = {n["id"] for n in decision_notes.read(db, OPENING)}
        assert {"p8fu", "d7yg", "e5wa", "c4me", "u9sf", "i6uv"} <= ids
        assert "t5qd" not in ids
    for command, minutes in [("advance", 14), ("advance", 109), ("next_day", 147)]:
        d = morning.access(
            db_path, morning.ChangeMorning(action=command, revision=d.revision)
        ).morning
        assert d.minutes_free == minutes and d.nudge is None
    assert [item.title for item in d.items] == [
        "Moonrise backdrop rehearsal",
        "Harbour puppet show",
    ]


def test_calendar_change_is_current_and_versioned_even_with_the_same_copy(ren_db):
    def changes(day):
        return [f for f in day.findings or [] if f.schedule_change]

    before = morning.access(ren_db).morning
    assert not changes(before)
    day = morning.access(
        ren_db, morning.ChangeMorning(action="advance", revision=before.revision)
    ).morning
    (notice,) = changes(day)
    assert notice.kind == "update"
    assert notice.model_dump()["schedule_change"] == {
        "title": "Dress form delivery",
        "previous_start": "2026-12-16T10:25:00",
        "start": "2026-12-16T09:32:00",
        "end": "2026-12-16T09:45:00",
        "received": "2026-12-16T09:12:00",
    }
    # Seconds are absent from both the short summary and the evidence labels.
    with store.connect() as db:
        db.execute("UPDATE demo_changes SET received='2026-12-16T09:12:30'")
    (revised,) = changes(morning.access(ren_db).morning)
    assert revised.summary == notice.summary and revised.sources == notice.sources
    assert revised.version != notice.version

    after = morning.access(
        ren_db, morning.ChangeMorning(action="advance", revision=day.revision)
    ).morning
    assert not changes(after)
