"""Conversation through Knowledge and Today, on an explicitly authorized fixture."""

import json
from unittest.mock import Mock

import pytest
from test_ren_profile import ACTIONS, OPENING, PROFILE

from assistant.today import (
    connections,
    continuity,
    conversation_intents,
    conversation_plan,
    investigation,
    mira,
    morning,
    personal_match,
    task_updates,
    week,
)
from assistant.tools import store


def read(messages, *, model):
    assert model == "test-provider"
    texts = {m["id"]: m["text"] for m in messages}
    assert "f8rn" not in texts and all(m["approved"] for m in messages)
    return [
        {"message_id": key, "action": action, "quote": texts[key].split(". ")[0] + "."}
        for key, action, *_ in ACTIONS
        if key == "k9vr" or "b1qo" not in texts
    ]


def match(project, goals, notes, *, model):
    status = "p8fu" if "stars" in project["title"] else "d7yg"
    assert "t5qd" not in {n["id"] for n in notes}
    return {"goal": project["id"], "status": status, "state": "pending"}


def choose(goal, notes, *, model):
    return next({"material": m, "technique": t} for _, a, m, t in ACTIONS if a in goal)


@pytest.fixture
def owner(tmp_path, monkeypatch):
    path = tmp_path / "day.db"
    monkeypatch.setattr(store, "DB_PATH", path)
    monkeypatch.setattr(store, "_db_ready", False)
    monkeypatch.delenv("ASSISTANT_DEMO_CALENDAR", raising=False)
    mira.seed(profile=PROFILE)
    week.seed(path, deeper=True)
    continuity.seed(path, OPENING, discovery=True)
    monkeypatch.setattr(conversation_intents, "discover", Mock(side_effect=read))
    monkeypatch.setattr(connections, "progress", Mock(side_effect=match))
    monkeypatch.setattr(personal_match, "discover", Mock(side_effect=choose))
    return path


def prepare(owner):
    return investigation.prepare(owner, model="test-provider", publish_local=True)


def day(owner):
    return morning.access(owner).morning


def test_only_preparation_can_read_an_approved_chat(owner):
    assert not day(owner).findings and day(owner).night_status == "partial"
    assert not conversation_intents.discover.called
    with store.connect() as db:
        original = list(db.execute("SELECT * FROM events"))
    assert prepare(owner) == "local"
    result = day(owner)
    assert result.night_status == "ready" and not result.nudge
    assert len(result.ideas) == 2 and len(result.findings) == 4
    assert {idea.summary for idea in result.ideas} == {
        "Moonrise backdrop rehearsal starts tomorrow at 11:15 AM.",
        "Harbour puppet show starts tomorrow at 5:00 PM.",
    }
    assert "I want to sew" not in str(result)
    assert "laundry basket" not in str(result)
    for finding in result.findings:
        source = next(s for s in finding.sources if s.title == "Your conversation")
        if finding.personal:
            assert source.text in finding.initiative.reason
            assert "Thursday at" in finding.personal.timing
        else:
            assert finding.sources[0].title == "Progress check"
            assert finding.sources[0].text.startswith("Did I ")
            assert finding.sources[1].title == "Theatre diary"
    with store.connect() as db:
        assert original == list(db.execute("SELECT * FROM events"))
        saved = db.execute("SELECT result FROM conversation_work").fetchone()[0]
        assert len(json.loads(saved)) == 2 and "I promised" not in saved
    assert prepare(owner) == "current" and day(owner) == result
    assert conversation_intents.discover.call_count == 1
    assert connections.progress.call_count == personal_match.discover.call_count == 2


def test_event_edit_recomputes_window_without_model_or_fabricated_deadline(owner):
    prepare(owner)

    def timing():
        return next(
            f.personal.timing
            for f in day(owner).findings
            if f.personal and "stars" in f.summary
        )

    assert "11:15 AM" in timing()
    with store.connect() as db:
        db.execute("UPDATE events SET start='2026-12-17T10:30:00' WHERE id='b8ai'")
    assert "10:30 AM" in timing()
    assert any("tomorrow at 10:30 AM" in idea.summary for idea in day(owner).ideas)
    with store.connect() as db:
        db.execute(
            "UPDATE events SET title='Moonrise backdrop meeting' WHERE id='z6qe'"
        )
    assert "Thursday" not in timing() and "until" not in timing()
    assert all("10:30 AM" not in idea.summary for idea in day(owner).ideas)
    assert conversation_intents.discover.call_count == 1


def test_cancellation_preserves_unrelated_owner_update_and_undo(owner):
    prepare(owner)
    d = day(owner)
    star = next(f for f in d.findings if f.record and "stars" in f.summary)
    with store.connect() as db:
        assert task_updates.change(
            db, OPENING, star, "I sewed all four felt stars onto the Moonrise backdrop."
        )
    d = day(owner)
    assert len(d.ideas) == 1
    morning.access(owner, morning.ChangeMorning(action="next_day", revision=d.revision))
    assert not day(owner).findings
    prepare(owner)
    d = day(owner)
    assert len(d.findings) == 1 and not d.ideas and "lantern cables" not in str(d)
    current = d.findings[0]
    assert current.id == star.id and current.correction
    with store.connect() as db:
        assert task_updates.change(db, OPENING.replace(day=17), current, None)
    assert len(day(owner).ideas) == 1
    assert conversation_intents.discover.call_count == 2


@pytest.mark.parametrize(
    "change",
    [
        "UPDATE week_sources SET allowed=0 WHERE kind='personal'",
        "UPDATE week_sources SET allowed=0 WHERE kind='investigation'",
        "UPDATE morning_demo SET context=json_remove(context,'$.messages[0]')",
    ],
)
def test_revocation_during_and_after_read(owner, change):
    def revoke(*args, **kw):
        with store.connect() as db:
            db.execute(change)
        return read(*args, **kw)

    conversation_intents.discover.side_effect = revoke
    assert prepare(owner) == "changed"
    assert not day(owner).findings
    with store.connect() as db:
        assert not db.execute("SELECT * FROM conversation_work").fetchall()
    assert not connections.progress.called


@pytest.mark.parametrize(
    "result",
    [
        None,
        [],
        [{"message_id": "k9vr", "quote": "words never said", "action": "try baking"}],
    ],
)
def test_failed_reader_vs_no_commitments(owner, result):
    conversation_intents.discover.side_effect = None
    conversation_intents.discover.return_value = result
    prepare(owner)
    state = day(owner)
    assert not state.findings and not state.ideas and not state.nudge
    assert state.night_status == ("ready" if result == [] else "partial")
    assert not connections.progress.called


def test_revocation_wipes_derived_action_and_disables_cached_work(owner):
    prepare(owner)
    with store.connect() as db:
        assert conversation_plan.records(db, OPENING)
        db.execute("UPDATE week_sources SET allowed=0 WHERE kind='personal'")
        for table in ("conversation_work", "discovered_links", "personal_work"):
            assert not list(db.execute("SELECT * FROM " + table))
    assert not day(owner).findings and not day(owner).ideas


def test_forget_clears_derivations_without_changing_owner_sources(owner):
    prepare(owner)
    with store.connect() as db:
        original = db.execute("SELECT context FROM morning_demo").fetchone()[0]
    assert investigation.prepare(owner, forget_only=True) == "forgotten"
    with store.connect() as db:
        assert db.execute("SELECT context FROM morning_demo").fetchone()[0] == original
        for table in ("conversation_work", "discovered_links", "personal_work"):
            assert not db.execute("SELECT 1 FROM " + table).fetchone()
    assert not day(owner).findings and not day(owner).ideas
    assert conversation_intents.discover.call_count == 1


@pytest.mark.parametrize(
    "value",
    [
        [{}],
        [None],
        [
            {
                "action": "sell the backdrop",
                "message_id": "k9vr",
                "quote": "Anyway I promised to sew four felt stars onto the Moonrise backdrop.",
            }
        ],
    ],
)
def test_checkpoint_rechecks_reader_shape_and_grounding(owner, value):
    conversation_intents.discover.side_effect = None
    conversation_intents.discover.return_value = value
    assert prepare(owner) == "changed"
    assert not day(owner).findings
    assert not connections.progress.called
