"""The room changes, and checking the old room proves nothing about the new one."""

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


@pytest.fixture
def owner(tmp_path, monkeypatch):
    path = tmp_path / "imani.db"
    monkeypatch.setattr(store, "DB_PATH", path)
    monkeypatch.setattr(store, "_db_ready", False)
    monkeypatch.delenv("ASSISTANT_DEMO_CALENDAR", raising=False)
    mira.seed(profile="demo-imani")
    week.seed(path, deeper=True)
    continuity.seed(path, OPENING, discovery=True)
    return path


def step(path, action):
    state = morning.access(path).morning
    change = morning.ChangeMorning(revision=state.revision, action=action)
    return morning.access(path, change).morning


def test_only_the_current_screening_log_reaches_the_local_check(owner, monkeypatch):
    snapshots = []

    def decide(goal, notes, topics, *, model):
        assert len(notes) == 3
        assert "flyers" in notes[0] and "Book group" in notes[1]
        assert "director" not in str(notes)
        snapshots.append((goal, notes[2]))
        return investigation_decision.Decision("local", evidence=(2,))

    monkeypatch.setattr(investigation_decision, "decide", decide)

    def check():
        assert investigation.prepare(owner, publish_local=True) == "local"
        (record,) = morning.access(owner).morning.findings
        assert record.id == "project-film" and record.record == "answer"
        question, source = record.sources
        assert source.title == "Screening log"
        assert (question.text, source.text) == snapshots[-1]
        assert "director" not in record.summary
        return record.version

    initial = check()
    assert "Which room" in snapshots[0][0]
    assert "chose the Atlas Room" in snapshots[0][1]
    assert "all six rows" in snapshots[0][1]

    assert not step(owner, "next_day").findings
    partial = check()
    assert initial != partial
    assert "every row" in snapshots[1][0]
    assert "Pine Room" in snapshots[1][1]
    assert "Five rows still unchecked" in snapshots[1][1]

    assert not step(owner, "advance").findings
    final = check()
    assert final != partial
    assert snapshots[2][0] == snapshots[1][0]
    assert "Pine Room" in snapshots[2][1] and "all six rows" in snapshots[2][1]
    assert "Atlas" not in snapshots[2][1]

    # The same evidence stays current until the matinee begins.
    (still_current,) = step(owner, "advance").findings
    assert still_current.version == final
    assert investigation.prepare(owner, publish_local=True) == "current"
    assert not step(owner, "advance").findings
    assert investigation.prepare(owner, publish_local=True) == "skip"
    assert not step(owner, "next_day").findings
    assert len(snapshots) == 3
    step(owner, "reset")
    # The original result can be reused after rewind. Only current sources
    # may be shown and the later Pine Room result must disappear.
    assert investigation.prepare(owner, publish_local=True) in {"current", "local"}
    (record,) = morning.access(owner).morning.findings
    assert record.version == initial
    assert "Pine Room" not in record.summary


def test_withdrawn_update_cannot_restore_the_old_check(owner):
    with store.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        investigation.seed(db, OPENING)
    step(owner, "next_day")
    step(owner, "advance")
    with store.connect() as db:
        db.execute("UPDATE decision_notes SET approved=0 WHERE id='pine-all'")
        assert investigation._snapshot(db) is None


def test_bus_poem_is_optional_and_independent_of_the_screening(owner, monkeypatch):
    def pair(goal, notes, *, model):
        assert "bus tickets" in goal
        assert {n["space"] for n in notes} == {"Pocket finds", "Writing group"}
        return {"material": "stubs", "technique": "lines"}

    monkeypatch.setattr(personal_match, "discover", pair)
    continuity.prepare(owner, OPENING)
    with store.connect() as db:
        assert demo_profiles.identity(db) == "demo-imani"
    state = morning.access(owner).morning
    assert state.name == "Imani" and state.minutes_free == 32
    assert "volunteers" in str(state.items)
    assert not state.nudge
    (idea,) = state.ideas
    assert "city poem" in idea.title and idea.minutes == 7
    assert "street name" in idea.steps[0] and "film" not in idea.reason
    tomorrow = step(owner, "next_day")
    assert "matinee" in str(tomorrow.items)
    assert not tomorrow.ideas and not tomorrow.nudge
