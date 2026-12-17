"""Distinct reviewed weeks use one engine and isolated fictional stores."""

import json
import sqlite3
from datetime import datetime

import pytest

from assistant.today import (
    continuity,
    decision_notes,
    demo_profiles,
    investigation,
    investigation_decision,
    mira,
    morning,
    personal_match,
    week,
)
from assistant.tools import store


@pytest.fixture
def owner(tmp_path, monkeypatch):
    path = tmp_path / "owner.db"
    monkeypatch.setattr(store, "DB_PATH", path)
    monkeypatch.setattr(store, "_db_ready", False)
    monkeypatch.delenv("ASSISTANT_DEMO_CALENDAR", raising=False)
    mira.seed(profile="demo-rowan")
    week.seed(path, deeper=True)
    continuity.seed(path, datetime.combine(week.FIRST, week.OPENING), discovery=True)
    return path


def step(path, change=None):
    current = morning.access(path).morning
    if not change:
        return current
    return morning.access(
        path, morning.ChangeMorning(revision=current.revision, action=change)
    ).morning


def test_new_owner_has_their_own_grants_and_project_revisions(owner, monkeypatch):
    morning_one = step(owner)
    assert morning_one.name == "Rowan" and morning_one.minutes_free == 27
    assert "pickup" in str(morning_one.items)
    assert not morning_one.exercise and not morning_one.ideas
    assert not morning_one.mail_available
    before = []

    def decide(goal, notes, topics, *, model):
        before.append((goal, notes))
        return investigation_decision.Decision("skip")

    monkeypatch.setattr(investigation_decision, "decide", decide)
    for action in (None, "next_day", "next_day", "reset"):
        state = step(owner, action)
        assert not state.nudge and not state.exercise
        assert not any(
            s in str(state) for s in ("Mira", "Structures exam", "Bridge notes")
        )
        assert investigation.prepare(owner) == "skip"
    assert "laugh" in str(before[0]) and "birthday song" not in str(before[0])
    assert "surprise guest" not in str(before)
    assert "pencil" not in str(before[0]) and "pencil" in str(before[1])
    assert "Finished the window" in str(before[2]) and "pencil" not in str(before[2])
    assert before[0] == before[3]


def test_no_templates_or_foreign_calendar_on_unknown_profile(owner):
    with store.connect() as db:
        assert demo_profiles.identity(db) == "demo-rowan"
        assert not week._inputs(db, week.FIRST)
        assert not db.execute("SELECT granted FROM morning_demo").fetchone()[0]
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(
                "UPDATE morning_demo SET context=json_set(context,'$.profile.id','demo-mira')"
            )
        db.execute("UPDATE morning_demo SET context=json_set(context,'$.fictional',0)")
        assert not demo_profiles.identity(db)
        assert not decision_notes.read(db, datetime.combine(week.FIRST, week.OPENING))
    assert investigation.prepare(owner) == "skip"
    with pytest.raises(ValueError):
        demo_profiles.section("../mira", "morning")
    with pytest.raises(FileExistsError):
        mira.seed()


def test_requested_idea_does_not_imply_permission_to_nudge(owner, monkeypatch):
    def plan(goal, notes, *, model):
        assert "reminders" in goal and len(notes) == 2
        return {"material": "counts", "technique": "labels"}

    monkeypatch.setattr(personal_match, "discover", plan)
    continuity.prepare(owner, datetime.combine(week.FIRST, week.OPENING))
    state = step(owner)
    assert len(state.ideas) == 1 and "menu" in state.ideas[0].title
    for view in (state, step(owner, "advance"), step(owner, "advance")):
        assert view.nudge is None
    assert not step(owner, "next_day").ideas


def test_name_changes_the_greeting_but_not_the_reasoning_input(
    owner, monkeypatch, tmp_path
):
    """Compare separate consented profiles with identical project evidence."""
    seen = []

    def record(goal, notes, topics, *, model):
        seen.append((goal, notes, topics))
        return investigation_decision.Decision("skip")

    monkeypatch.setattr(investigation_decision, "decide", record)
    assert investigation.prepare(owner) == "skip"
    alt = tmp_path / "other.json"
    data = json.loads(demo_profiles.PACKS["demo-rowan"].read_text())
    data["morning"]["profile"].update(id="demo-control", preferred_name="Alex")
    data["morning"]["messages"][0]["text"] = data["morning"]["messages"][0][
        "text"
    ].replace("Rowan", "Alex")
    data["week"]["profile"] = "demo-control"
    alt.write_text(json.dumps(data))
    monkeypatch.setitem(demo_profiles.PACKS, "demo-control", alt)
    path = tmp_path / "other.db"
    monkeypatch.setattr(store, "DB_PATH", path)
    monkeypatch.setattr(store, "_db_ready", False)
    mira.seed(profile="demo-control")
    week.seed(path, deeper=True)
    continuity.seed(path, datetime.combine(week.FIRST, week.OPENING), discovery=True)
    assert investigation.prepare(path) == "skip"
    assert step(path).name == "Alex"
    assert len(seen) == 2 and seen[0] == seen[1]
