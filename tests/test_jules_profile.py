"""One person's two card projects stay separate when an appointment moves."""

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
from assistant.tools import store

OPENING = datetime.combine(week.FIRST, week.OPENING)
CAPTIONS = "personal-captions"
PLACES = "personal-places"


def test_each_project_has_a_supported_activity():
    personal = demo_profiles.section("demo-jules", "personal")
    projects = demo_profiles.section("demo-jules", "projects")
    activities = {"personal-" + g["id"]: g for g in personal["goals"]}
    assert set(activities) == {g["linked_idea"] for g in projects["goals"]}
    for goal in activities.values():
        notes = [n for n in personal["notes"] if n["series"] in goal["series"]]
        pair = {n["role"]: n["id"] for n in notes}
        texts = {n["role"]: n["text"] for n in notes}
        assert personal_match.valid(goal["text"], notes, pair)
        assert personal_match.can_highlight(
            goal["text"], texts["material"], texts["technique"]
        )


@pytest.fixture
def owner(tmp_path, monkeypatch):
    path = tmp_path / "jules.db"
    monkeypatch.setattr(store, "DB_PATH", path)
    monkeypatch.setattr(store, "_db_ready", False)
    monkeypatch.delenv("ASSISTANT_DEMO_CALENDAR", raising=False)
    mira.seed(profile="demo-jules")
    week.seed(path, deeper=True)
    continuity.seed(path, OPENING, discovery=True)

    def pair(goal, notes, *, model):
        expected = {"prints", "labels"} if "tram" in goal else {"guests", "seating"}
        assert {n["id"] for n in notes} == expected
        return {n["role"]: n["id"] for n in notes}

    def local(goal, notes, topics, *, model):
        (entry,) = notes
        assert ("Kit" in entry) == ("tram" in goal)
        return investigation_decision.Decision("local", evidence=(0,))

    monkeypatch.setattr(personal_match, "discover", pair)
    monkeypatch.setattr(investigation_decision, "decide", local)
    continuity.prepare(path, OPENING)
    investigation.prepare(path, publish_local=True)
    return path


def step(path, previous, action="advance"):
    return morning.access(
        path, morning.ChangeMorning(revision=previous.revision, action=action)
    ).morning


def test_short_gap_changes_the_suggestion_without_losing_the_longer_task(owner):
    opening = morning.access(owner).morning
    assert opening.name == "Jules" and opening.minutes_free == 92
    assert opening.suggested_id == CAPTIONS
    titles = {i.id: i.title for i in opening.ideas}
    assert {f.id: f.linked_idea for f in opening.findings if f.record} == {
        "project-exhibit": titles[CAPTIONS],
        "project-supper": titles[PLACES],
    }

    short = step(owner, opening)
    assert short.minutes_free == 15 and short.suggested_id == PLACES
    assert {i.id: i.can_start for i in short.ideas} == {CAPTIONS: False, PLACES: True}

    later = step(owner, short)
    assert later.suggested_id == CAPTIONS
    for state in (opening, short, later):
        assert state.nudge is None
        assert {i.id: i.minutes for i in state.ideas} == {CAPTIONS: 22, PLACES: 7}
        assert not any(i.scheduled_at for i in state.ideas)


def test_withdrawn_material_only_removes_its_own_activity(owner):
    with store.connect() as db:
        db.execute("UPDATE decision_notes SET approved=0 WHERE id='prints'")
    current = morning.access(owner).morning
    assert [i.id for i in current.ideas] == [PLACES]
    assert {f.id for f in current.findings if f.record} == {
        "project-exhibit",
        "project-supper",
    }


def test_only_the_unexpired_project_carries_into_thursday_afternoon(owner):
    today = morning.access(owner).morning
    step(owner, today, "next_day")
    investigation.prepare(owner, publish_local=True)
    tomorrow = morning.access(owner).morning
    assert {i.id for i in tomorrow.ideas} == {CAPTIONS, PLACES}
    assert {f.id for f in tomorrow.findings if f.record} == {
        "project-exhibit",
        "project-supper",
    }
    for _ in morning.MOMENTS[1:]:
        tomorrow = step(owner, tomorrow)
    assert [i.id for i in tomorrow.ideas] == [PLACES]
    assert [f.id for f in tomorrow.findings if f.record] == ["project-supper"]
    assert "Kit" not in str(tomorrow.findings)
