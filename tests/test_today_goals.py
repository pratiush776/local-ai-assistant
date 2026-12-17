"""The previous local date may suggest work, never declare it accepted or done."""

import sqlite3
from contextlib import closing
from datetime import date

import pytest

from assistant.today import goals
from assistant.today.contract import Fixed, Intent, Problem, Review

DAY = date(2026, 12, 31)
TOMORROW = date(2027, 1, 1)
LATER = date(2027, 1, 2)
PLAN = Intent(
    goal="Publish the case study by Friday",
    outcome="Draft three bullets",
    first_step="Open both screenshots",
    start="13:40",
    end="15:00",
    minutes=45,
    minimum=20,
    break_minutes=7,
    buffer_minutes=10,
    fixed=[Fixed(label="One-off call", start="14:00", end="14:10")],
)


@pytest.fixture
def db():
    with closing(sqlite3.connect(":memory:")) as conn:
        conn.row_factory = sqlite3.Row
        goals.ensure(conn)
        yield conn


def test_silence_is_unknown_and_a_suggestion_lasts_only_one_day(db):
    assert goals.read(db, DAY) is None
    assert goals.seed(db, TOMORROW) is None
    report = Review(status="partial", next_step="Find evidence for the result")
    goals.save(db, DAY, PLAN, report)
    changes = db.total_changes
    assert goals.seed(db, DAY) is None
    assert goals.seed(db, TOMORROW) == Intent(
        goal=PLAN.goal,
        outcome=report.next_step,
        first_step=report.next_step,
        start="09:00",
        end="17:00",
        minutes=45,
        break_minutes=7,
    )
    assert goals.read(db, TOMORROW) is None
    assert goals.seed(db, LATER) is None
    assert db.total_changes == changes


@pytest.mark.parametrize(
    "report",
    [
        Review(status="done", next_step="Proofread the draft"),
        Review(status="missed", next_step="Choose a single screenshot"),
    ],
)
def test_a_selected_next_step_replaces_both_old_instructions(db, report):
    goals.save(db, DAY, PLAN, report)
    suggestion = goals.seed(db, TOMORROW)
    assert suggestion.goal == PLAN.goal
    assert suggestion.outcome == suggestion.first_step == report.next_step


def test_missed_without_a_new_step_offers_the_same_work(db):
    goals.save(db, DAY, PLAN, Review(status="missed"))
    suggestion = goals.seed(db, TOMORROW)
    assert suggestion.outcome == PLAN.outcome
    assert suggestion.first_step == PLAN.first_step
    assert suggestion.fixed == []
    assert suggestion.minimum is None
    assert suggestion.buffer_minutes == 0


@pytest.mark.parametrize("status", ["done", "skip"])
def test_correction_can_withdraw_tomorrows_suggestion(db, status):
    goals.save(db, DAY, PLAN, Review(status="missed"))
    corrected = Review(status=status)
    goals.save(db, DAY, PLAN, corrected)
    assert goals.read(db, DAY) == corrected
    assert goals.seed(db, TOMORROW) is None


@pytest.mark.parametrize(
    "invalid",
    [Review(status="partial"), Review(status="skip", next_step="Proofread")],
)
def test_invalid_correction_leaves_the_current_report_intact(db, invalid):
    original = Review(status="partial", next_step="Find evidence")
    goals.save(db, DAY, PLAN, original)
    with pytest.raises(Problem):
        goals.save(db, DAY, PLAN, invalid)
    assert goals.read(db, DAY) == original
    assert goals.seed(db, TOMORROW).outcome == original.next_step


def test_clear_and_updates_follow_the_callers_transaction(db):
    db.execute("BEGIN")
    goals.ensure(db)
    goals.save(db, DAY, PLAN, Review(status="missed"))
    db.rollback()
    assert goals.read(db, DAY) is None
    with db:
        goals.save(db, DAY, PLAN, Review(status="missed"))
        goals.save(db, TOMORROW, PLAN, Review(status="done"))
    goals.clear(db, DAY)
    assert goals.read(db, DAY) is None
    assert goals.seed(db, TOMORROW) is None
    assert goals.read(db, TOMORROW) == Review(status="done")
    db.rollback()
    assert goals.read(db, DAY) == Review(status="missed")
    assert goals.seed(db, TOMORROW).goal == PLAN.goal


def test_revised_step_survives_reopen_and_stays_in_its_profile(tmp_path, db):
    path = tmp_path / "profile.db"
    report = Review(status="partial", next_step="Find Friday's result figure")
    with closing(sqlite3.connect(path)) as conn, conn:
        goals.ensure(conn)
        goals.save(conn, DAY, PLAN, Review(status="missed"))
        goals.save(conn, DAY, PLAN, report)
    with closing(sqlite3.connect(path)) as conn:
        conn.row_factory = sqlite3.Row
        goals.ensure(conn)
        assert goals.read(conn, DAY) == report
        assert goals.seed(conn, TOMORROW).first_step == report.next_step
    assert goals.read(db, DAY) is None
    assert goals.seed(db, TOMORROW) is None
