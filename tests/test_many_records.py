"""An update, withdrawal or replacement belongs to one local project."""

import json
from datetime import datetime
from unittest.mock import Mock

import pytest
import test_sol_profile as sol

from assistant.today import (
    investigation,
    investigation_decision,
    task_updates,
)
from assistant.tools import store

owner = sol.owner
TRAY = "project-tray"
CLASS = "project-class"


def revise(change):
    with store.connect() as db:
        data = json.loads(
            db.execute(
                "SELECT material FROM week_sources WHERE kind='investigation'"
            ).fetchone()[0]
        )
        change(data["goals"])
        db.execute(
            "UPDATE week_sources SET material=? WHERE kind='investigation'",
            (json.dumps(data),),
        )


@pytest.fixture
def checks(owner, monkeypatch):
    with store.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        investigation.seed(db, sol.OPENING)

    def separate(goals):
        tray = goals[0]
        tray["series"] = ["rota"]
        goals.append(
            {
                **tray,
                "id": "class",
                "series": ["class"],
                "linked_idea": "personal-bags",
                "title": "Bag decorations",
                "text": "Which tray did the sewing class reserve for the bags?",
            }
        )

    revise(separate)
    decide = Mock(return_value=investigation_decision.Decision("local", evidence=(0,)))
    monkeypatch.setattr(investigation_decision, "decide", decide)
    monkeypatch.setattr(
        investigation.public_study, "read_topic", Mock(side_effect=AssertionError)
    )
    return decide


def records(at=sol.OPENING):
    with store.connect() as db:
        return {item.id: item for item in investigation.projects(db, at)}


def change(key, text, at=sol.OPENING):
    with store.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        current = next(f for f in investigation.projects(db, at) if f.id == key)
        assert task_updates.change(db, at, current, text)


def test_only_changed_scope_is_prepared_again(owner, checks):
    assert investigation.prepare(owner) == "skip"
    assert investigation.prepare(owner, allow_public_search=True) == "skip"
    checks.assert_not_called()
    assert investigation.prepare(owner, publish_local=True) == "local"
    assert checks.call_count == 2
    assert all(len(c.args[1]) == 1 for c in checks.call_args_list)
    initial = records()
    assert "blue tray" in initial[TRAY].summary
    assert "decorate bags" in initial[CLASS].summary
    assert investigation.prepare(owner, publish_local=True) == "current"
    tomorrow = datetime.fromisoformat(sol.step(owner, "next_day").at)
    assert investigation.prepare(owner, publish_local=True) == "current"
    assert records(tomorrow)[CLASS].version != initial[CLASS].version
    assert checks.call_count == 2
    later = datetime.fromisoformat(sol.step(owner, "advance").at)
    assert set(records(later)) == {CLASS}
    assert investigation.prepare(owner, publish_local=True) == "local"
    assert checks.call_count == 3
    assert "green tray" in records(later)[TRAY].summary


def test_independent_updates_undo_and_overnight_supersession(owner, checks):
    investigation.prepare(owner, publish_local=True)
    change(TRAY, "I sorted the blue tray.")
    change(CLASS, "I reserved the red tray.")
    change(CLASS, "We picked the white tray.")
    change(CLASS, None)
    with store.connect() as db:
        assert task_updates.paused(db, sol.OPENING, "personal-buttons")
        assert task_updates.paused(db, sol.OPENING, "personal-bags")
    tomorrow = datetime.fromisoformat(sol.step(owner, "next_day").at)
    assert all(f.correction for f in records(tomorrow).values())
    later = datetime.fromisoformat(sol.step(owner, "advance").at)
    assert records(later)[CLASS].correction.text == "I reserved the red tray."
    with store.connect() as db:
        assert not task_updates.paused(db, later, "personal-buttons")
        assert task_updates.paused(db, later, "personal-bags")
    change(CLASS, None, later)
    assert "decorate bags" in records(later)[CLASS].summary
    assert checks.call_count == 2


@pytest.mark.parametrize("withdraw", ["goal", "note"])
def test_reapproval_does_not_resurrect_an_update_or_clear_other_tasks(
    owner, checks, withdraw
):
    investigation.prepare(owner, publish_local=True)
    change(TRAY, "I sorted the blue tray.")
    change(CLASS, "I reserved the red tray.")
    original = records()[CLASS]

    def approve(value):
        if withdraw == "goal":
            revise(lambda goals: goals[0].update(approved=value))
        else:
            with store.connect() as db:
                db.execute(
                    "UPDATE decision_notes SET approved=? WHERE id='blue'", (value,)
                )

    approve(False)
    assert records() == {CLASS: original}
    approve(True)
    assert records() == {CLASS: original}
    assert investigation.prepare(owner, publish_local=True) == "local"
    assert not records()[TRAY].correction
    assert records()[CLASS] == original and checks.call_count == 3
    assert investigation.prepare(owner, forget_only=True) == "forgotten"
    assert not records()


def test_revocation_during_first_call_does_not_block_other_task(owner, checks):
    def revoke(goal, notes, topics, *, model):
        if "blue tray" in notes[0]:
            with store.connect() as db:
                db.execute("UPDATE decision_notes SET approved=0 WHERE id='blue'")
        return investigation_decision.Decision("local", evidence=(0,))

    checks.side_effect = revoke
    assert investigation.prepare(owner, publish_local=True) == "changed"
    assert checks.call_count == 2 and set(records()) == {CLASS}


def test_ambiguous_goals_cannot_share_one_pool_of_notes(owner, checks):
    revise(lambda goals: goals[1].pop("series"))
    assert investigation.prepare(owner, publish_local=True) == "skip"
    checks.assert_not_called()
    assert not records()


def test_owners_pending_result_cannot_answer_for_a_different_person(monkeypatch):
    route = Mock(return_value={"choice": "ask"})
    monkeypatch.setattr(investigation_decision.investigate, "_ask", route)
    answer = investigation_decision.decide(
        "Did the clerk sign the shipping forms?",
        ["I still have the shipping forms to sign."],
        {},
    )
    assert answer.action == "ask" and not answer.evidence
    route.assert_called_once()


@pytest.mark.parametrize("reason", ["expire", "dismiss"])
def test_expiry_and_dismissal_retire_only_the_selected_task(owner, checks, reason):
    if reason == "expire":
        revise(lambda goals: goals[0].update(until="2026-12-16T09:01:00"))
    investigation.prepare(owner, publish_local=True)
    change(TRAY, "I sorted the blue tray.")
    change(CLASS, "I reserved the red tray.")
    if reason == "dismiss":
        with store.connect() as db:
            db.execute("INSERT INTO research_declined VALUES(?)", (TRAY,))
    at = datetime.fromisoformat(sol.step(owner, "advance").at)
    assert set(records(at)) == {CLASS}
    with store.connect() as db:
        assert [row[0] for row in db.execute("SELECT task FROM project_updates")] == [
            CLASS
        ]
        assert task_updates.paused(db, at, "personal-bags")


@pytest.mark.parametrize(
    "entry,verdict,expected",
    [
        ("I still have three shipping forms to fill in.", "yes", "local"),
        (
            "I checked the orders but the three shipping forms are still blank.",
            "yes",
            "local",
        ),
        (
            "I checked the labels but the shipping forms from yesterday are still blank.",
            "no",
            "ask",
        ),
        (
            "I checked the labels. The three shipping forms are still blank.",
            None,
            "ask",
        ),
        ("I filled in two of the shipping forms.", None, "ask"),
        ("Kai still has three shipping forms to fill in.", None, "ask"),
        ("I still have three lunch vouchers to buy.", None, "ask"),
    ],
)
def test_one_explicit_pending_entry_can_answer_a_status_question(
    monkeypatch, entry, verdict, expected
):
    route = Mock(side_effect=[{"choice": "ask"}, {"unfinished": verdict}])
    monkeypatch.setattr(investigation_decision.investigate, "_ask", route)
    result = investigation_decision.decide(
        "Have I filled in all three shipping forms?", [entry], {}
    )
    assert result.action == expected
    assert result.evidence == ((0,) if expected == "local" else ())
    if expected == "local":
        assert route.call_args.args[1] == "check_outstanding_step"
        assert route.call_args.args[3]["entry"] == entry
