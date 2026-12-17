"""Nell's optional travel exercise and photo project have separate evidence."""

from datetime import datetime

import pytest

from assistant.today import (
    continuity,
    demo_profiles,
    investigation,
    investigation_decision,
    mira,
    morning,
    personal_match,
    week,
)
from assistant.today.investigation_topics import TOPICS
from assistant.tools import store

OPENING = datetime.combine(week.FIRST, week.OPENING)


@pytest.fixture
def owner(tmp_path, monkeypatch):
    path = tmp_path / "nell.db"
    monkeypatch.setattr(store, "DB_PATH", path)
    monkeypatch.setattr(store, "_db_ready", False)
    monkeypatch.delenv("ASSISTANT_DEMO_CALENDAR", raising=False)
    mira.seed(profile="demo-nell")
    week.seed(path, deeper=True)
    continuity.seed(path, OPENING, discovery=True)
    return path


def tomorrow(path):
    state = morning.access(path).morning
    change = morning.ChangeMorning(revision=state.revision, action="next_day")
    return morning.access(path, change).morning


def test_current_project_material_is_approved_supported_and_day_bound(
    owner, monkeypatch
):
    calls = []

    def decide(goal, notes, topics, *, model):
        calls.append(goal)
        assert "Five quilt photos" in goal
        assert len(notes) == 2
        assert any("nearly identical filenames" in text for text in notes)
        assert any("Found my spare external drive" in text for text in notes)
        assert "lender" not in str(notes) and "Can't find" not in str(notes)
        return investigation_decision.Decision("research", topic="photos")

    monkeypatch.setattr(investigation_decision, "decide", decide)
    assert investigation.prepare(owner) == "needs permission"
    with store.connect() as db:
        assert demo_profiles.identity(db) == "demo-nell"
        scope = investigation._scope(db, OPENING)
        choice = investigation_decision.Decision("research", topic="photos")
        assert investigation._support(scope, TOPICS["photos"], choice) == [0, 1]
    tomorrow(owner)
    assert investigation.prepare(owner) == "skip"
    assert len(calls) == 1


def test_nells_tag_is_optional_and_uses_only_travel_materials(owner, monkeypatch):
    def plan(goal, notes, *, model):
        assert "luggage tag" in goal
        assert {n["space"] for n in notes} == {"Travel kit", "Color workshop"}
        return {"material": "scraps", "technique": "palette"}

    monkeypatch.setattr(personal_match, "discover", plan)
    continuity.prepare(owner, OPENING)
    state = morning.access(owner).morning
    assert state.name == "Nell" and state.minutes_free == 42
    assert "registrar" in str(state.items)
    assert not state.nudge and not state.mail_available
    (idea,) = state.ideas
    assert "luggage tag" in idea.title and idea.minutes == 6
    assert "cotton scraps" in idea.steps[0] and "photos" not in idea.reason
    next_morning = tomorrow(owner)
    assert "workroom" in str(next_morning.items)
    assert not next_morning.ideas and not next_morning.nudge
