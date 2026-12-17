"""A different tray needs work. A different day alone changes nothing."""

from datetime import datetime

import pytest

from assistant.today import (
    continuity,
    investigation,
    investigation_decision,
    mira,
    morning,
    personal_match,
    week,
)
from assistant.tools import store

OPENING = datetime.combine(week.FIRST, week.OPENING)


@pytest.fixture
def owner(tmp_path, monkeypatch):
    path = tmp_path / "sol.db"
    monkeypatch.setattr(store, "DB_PATH", path)
    monkeypatch.setattr(store, "_db_ready", False)
    monkeypatch.delenv("ASSISTANT_DEMO_CALENDAR", raising=False)
    mira.seed(profile="demo-sol")
    week.seed(path, deeper=True)
    continuity.seed(path, OPENING, discovery=True)
    return path


def step(path, action):
    current = morning.access(path).morning
    change = morning.ChangeMorning(revision=current.revision, action=action)
    return morning.access(path, change).morning


def test_same_task_until_the_replacement_arrives(owner, monkeypatch):
    matches = []

    def pair(goal, notes, *, model):
        (material,) = [n for n in notes if n["role"] == "material"]
        matches.append(material["id"])
        return {"material": material["id"], "technique": "pairs"}

    def decide(goal, notes, topics, *, model):
        other, rota = notes
        assert "sewing class" in other and "clothing swap" in rota
        return investigation_decision.Decision("local", evidence=(1,))

    monkeypatch.setattr(personal_match, "discover", pair)
    monkeypatch.setattr(investigation_decision, "decide", decide)

    def check(color, *, fresh):
        assert investigation.prepare(owner, publish_local=True) in {"local", "current"}
        with store.connect() as db:
            _, scope = investigation._snapshot(db)
        at = datetime.fromisoformat(morning.access(owner).morning.at)
        continuity.prepare(owner, at)
        state = morning.access(owner).morning
        assert state.name == "Sol" and not state.nudge
        record = next(f for f in state.findings if f.id == "project-tray")
        assert record.record == "answer" and f"{color} tray" in record.summary
        (idea,) = state.ideas
        assert idea.id == scope.goal["linked_idea"] == "personal-buttons"
        assert f"{color} tray" in idea.reason and idea.minutes == 8
        assert f"{color} tray" not in idea.summary
        assert state.suggested_id == (idea.id if fresh else None)
        return scope

    first = check("blue", fresh=True)
    assert step(owner, "next_day").at.startswith("2026-12-17T08:48")
    carried = check("blue", fresh=False)
    assert carried.goal == first.goal and carried.notes == first.notes
    assert step(owner, "advance").at.startswith("2026-12-17T09:18")
    replacement = check("green", fresh=True)
    assert replacement.goal == first.goal
    assert [n["id"] for n in replacement.notes] == ["class", "green"]
    assert matches == ["blue-buttons", "green-buttons"]


def test_withdrawal_does_not_restore_the_previous_tray(owner):
    with store.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        investigation.seed(db, OPENING)
    step(owner, "next_day")
    changed = step(owner, "advance")
    with store.connect() as db:
        db.execute(
            "UPDATE decision_notes SET approved=0 WHERE id IN ('green','green-buttons')"
        )
        assert investigation._snapshot(db) is None
        _, _, candidates = continuity._scope(db, datetime.fromisoformat(changed.at))
        assert not candidates
