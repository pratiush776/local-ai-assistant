"""Tavi's ungrouped Knowledge and two independent owner statements."""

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

PROFILE = "demo-tavi"
OPENING = datetime.combine(week.FIRST, week.OPENING)


def test_only_the_conversation_supplies_each_intention():
    messages = {
        m["id"]: m for m in demo_profiles.section(PROFILE, "morning")["messages"]
    }
    personal = demo_profiles.section(PROFILE, "personal")
    projects = demo_profiles.section(PROFILE, "projects")
    assert personal["discover_links"] and projects["discover_links"]
    assert not projects["notes"]
    assert len(projects["goals"]) == len(personal["goals"]) == 2
    for goal in personal["goals"]:
        source = messages[goal["message_id"]]
        assert (
            goal["text"] in source["text"]
            and goal["author"] == source["author"] == "owner"
        )
        assert source["at"] == goal["available"]
        assert not goal["invite"] and personal_match.declines_reminders(goal["text"])

    for goal in personal["goals"] + projects["goals"]:
        assert not {"series", "linked_idea", "role"} & goal.keys()
    assert all(
        not {"goal", "linked_idea", "role"} & n.keys() for n in personal["notes"]
    )


@pytest.mark.parametrize(
    "goal_id,material_id,guide_id",
    [("x9rk", "g1hq", "d9me"), ("v4ge", "r7jb", "z4sw")],
)
def test_the_intended_pair_can_compete_in_the_full_pool(goal_id, material_id, guide_id):
    personal = demo_profiles.section(PROFILE, "personal")
    goal = next(g["text"] for g in personal["goals"] if g["id"] == goal_id)
    # Treat all other excerpts, even unrelated progress, as possible inputs.
    # Only the test knows which pair should be viable.
    pool = [
        {**n, "role": "technique" if "minutes" in n else "material"}
        for n in personal["notes"]
        if n["approved"] and n["available"] <= OPENING.isoformat()
    ]
    expected = {"material": material_id, "technique": guide_id}
    assert personal_match.valid(goal, pool, expected)
    assert personal_match.valid(goal, pool[::-1], expected)
    by_id = {n["id"]: n["text"] for n in pool}
    assert personal_match.can_highlight(goal, by_id[material_id], by_id[guide_id])


def test_week_starts_before_the_revision_with_an_unavailable_note(
    tmp_path, monkeypatch
):
    path = tmp_path / "tavi.db"
    monkeypatch.setattr(store, "DB_PATH", path)
    monkeypatch.setattr(store, "_db_ready", False)
    monkeypatch.delenv("ASSISTANT_DEMO_CALENDAR", raising=False)
    mira.seed(profile=PROFILE)
    week.seed(path, deeper=True)
    continuity.seed(path, OPENING, discovery=True)
    day = morning.access(path).morning
    assert day.name == "Tavi" and day.minutes_free == 117
    with store.connect() as db:
        now = {n["id"] for n in decision_notes.read(db, OPENING)}
        assert {"l7ra", "p3sv", "s2yn"} <= now
        assert not {"w8mp", "n5ew"} & now
        tomorrow = OPENING + timedelta(days=1)
        decision_notes.sync(db, tomorrow)
        later = {n["id"] for n in decision_notes.read(db, tomorrow)}
        assert later - now == {"n5ew"}
        catalog = {
            n["id"]: n["series"]
            for n in demo_profiles.section(PROFILE, "personal")["notes"]
        }
        assert catalog["n5ew"] == catalog["l7ra"] != catalog["p3sv"]
