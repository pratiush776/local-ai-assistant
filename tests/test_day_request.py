"""Plain text to local day constraints, without model or app access."""

from datetime import datetime

import pytest

from assistant.agent.day_request import parse, relevant
from assistant.agent.day_types import Fixed, Plan, Task


def request(text, *, at="08:00", previous=()):
    return parse(
        text, now=datetime.fromisoformat("2026-12-02T" + at), previous=previous
    )


def test_window_tasks_goal_and_a_fixed_interval():
    plan = request(
        "Help me plan my day from 9 am to 2 pm. My goal is to finish the novel. I need a 50-minute outline block and half an hour for revisions. My call is fixed at 11–12. Leave me lunch."
    )
    assert isinstance(plan, Plan)
    assert (plan.start, plan.end) == (540, 840)
    assert plan.tasks == (
        Task("outline", 50),
        Task("revisions", 30),
        Task("lunch", 30, kind="break"),
    )
    assert plan.fixed == (Fixed(660, 720, "call"),)
    assert plan.goal == "finish the novel"
    assert "suggested" in plan.notes[0]


def test_no_time_before_now_even_with_a_requested_start_in_the_past():
    plan = request(
        "Plan my afternoon from 1 to 5. I need 20 minutes on bass, 45 minutes on guitar and a ten minute break. Guitar matters more.",
        at="14:40",
    )
    assert isinstance(plan, Plan)
    assert (plan.start, plan.end) == (880, 1020)
    assert plan.tasks == (
        Task("guitar", 45),
        Task("bass", 20),
        Task("break", 10, kind="break"),
    )


def test_recovery_with_a_pronoun_and_departure():
    plan = request(
        "I was scrolling. It’s 2:20 pm. Help me get back on track until I leave at 4. I care most about the storyboard. I need thirty minutes on it and a 15-minute break.",
        at="14:20",
    )
    assert isinstance(plan, Plan)
    assert (plan.start, plan.end) == (860, 960)
    assert plan.tasks == (Task("storyboard", 30), Task("break", 15, kind="break"))


def test_newest_explicit_correction_wins_never_reusing_older_times():
    context = (
        "My goal is to publish my album. Guitar first at 11 am.",
        "Correction, work on lyrics first. Leave guitar until tomorrow.",
    )
    question = "I got distracted. Help me get back on track. I have until noon. Use our updated plan and leave me a break."
    plan = request(question, previous=context)
    assert isinstance(plan, Plan)
    assert plan.tasks[0].label == "lyrics" and plan.tasks[1].kind == "break"
    assert not plan.fixed
    assert plan.goal == "publish my album"
    assert plan.notes
    assert isinstance(
        request(question, previous=(*context, "I finished the lyrics.")), str
    )
    assert isinstance(request(question), str)


def test_experiment_and_application_fit_around_a_call():
    plan = request(
        "Plan my morning, 8 to 11, to get closer to learning watercolor. I want to test a brush then paint a landscape. I’m free except a meeting from 9:30 to 10."
    )
    assert isinstance(plan, Plan)
    assert plan.fixed == (Fixed(570, 600, "meeting"),)
    assert [t.label for t in plan.tasks] == ["test a brush", "paint a landscape"]
    assert all(t.minimum for t in plan.tasks)
    assert plan.notes


def test_early_arrival_and_travel_reserve_real_minutes():
    plan = request(
        "Plan the rest of my afternoon before work. My shift starts at 4 pm and the trip takes 20 minutes. A full rehearsal takes 45 minutes. I want to arrive early.",
        at="15:10",
    )
    assert isinstance(plan, Plan)
    assert set(plan.fixed) == {
        Fixed(930, 950, "Travel"),
        Fixed(950, 960, "Early arrival"),
    }
    assert plan.tasks[0] == Task("rehearsal", 45, minimum=10)
    assert any("10 minutes" in note for note in plan.notes)


def test_explicit_travel_and_margin_are_honored():
    plan = request(
        "Plan my afternoon until 6 pm. I need to arrive by 6 pm. The drive takes 40 minutes. I want to arrive 15 minutes early. I need 30 minutes of reading.",
        at="15:10",
    )
    # Two explicit limits are currently outside the single-window grammar.
    assert isinstance(plan, str)
    plan = request(
        "Plan my afternoon. I need to arrive by 6 pm. The drive takes 40 minutes. I want to arrive 15 minutes early. I need 30 minutes of reading.",
        at="15:10",
    )
    assert isinstance(plan, Plan)
    assert set(plan.fixed) == {
        Fixed(1025, 1065, "Travel"),
        Fixed(1065, 1080, "Early arrival"),
    }
    assert not plan.notes


@pytest.mark.parametrize(
    "text",
    [
        "Open my files and plan my day from 9 to noon.",
        "Please remind me to plan my morning from 9 to 11.",
        "Plan my day from 9 am to noon. I need an hour for hiking. Add a reminder for it.",
        "Plan tomorrow from 9 am to noon. I need an hour for reading.",
        "Plan my morning from 09:00 to 11:00 and book a 30-minute lesson.",
        "Tell a story about how to plan my day.",
        "Translate “Plan my day from 9 am to noon.”",
        "Plan my day trip to the coast from 9 am to noon.",
        "I lost time. No coaching. Help me restart.",
        "Don't plan my day from 9 to noon.",
    ],
)
def test_unrelated_declined_or_mixed_intent_keeps_the_normal_turn(text):
    assert not relevant(text)
    assert request(text) is None


@pytest.mark.parametrize(
    "text",
    [
        "Plan my day from 9 to 11. I need 25 minutes for practice.",
        "Plan my morning from 09:70 to noon. I need 25 minutes for practice.",
        "Plan my day from 9 am to 11 am. My call is at 10. I need 30 minutes for sewing.",
        "Plan my morning from 9 to 11. I need 20 minutes on it.",
        "Help me plan my day from 11 pm to 1 am. I need 20 minutes for chores.",
        "Help me plan my day from 8 am to noon. I need roughly 20 minutes for chores.",
        "Plan my day from 9 am to 10 am. It’s 9:45 am. I need 20 minutes for chores.",
        "I lost track of time. Help me restart.",
        "Plan my day from 10 to noon. I need 0 minutes for chores.",
        "Plan my morning from 9 to 11. I need 40 minutes of sewing and a 20-minute commute.",
    ],
)
def test_incomplete_or_uncertain_constraints_ask_one_question(text):
    answer = request(text)
    assert isinstance(answer, str)
    assert answer.count("?") == 1


@pytest.mark.parametrize(
    "phrase",
    [
        "Skip the break.",
        "No lunch.",
        "Don't include reading.",
        "Do not include my break.",
        "No buffer.",
    ],
)
def test_declines_do_not_supply_new_activities(phrase):
    plan = request(
        "Plan my morning from 8 to 11. I need 20 minutes for drawing. " + phrase
    )
    assert isinstance(plan, Plan)
    assert plan.tasks == (Task("drawing", 20),)


@pytest.mark.parametrize(
    "phrase", ["Don't include reading.", "Skip the 15 minute walk.", "Avoid reading."]
)
def test_contradictory_or_negated_duration_needs_clarification(phrase):
    answer = request(
        "Plan my morning from 8 to 11. I need 40 minutes for reading. " + phrase
    )
    assert isinstance(answer, str) and answer.count("?") == 1


@pytest.mark.parametrize("label", ["slack", "buffer"])
def test_named_buffer_is_an_independent_duration(label):
    plan = request(
        "Plan my morning from 8 to 11. I need 40 minutes for dancing and 15 minutes of "
        + label
        + "."
    )
    assert isinstance(plan, Plan)
    assert plan.tasks == (Task("dancing", 40), Task(label, 15, kind="break"))


@pytest.mark.parametrize(
    "span",
    [
        "1 hour 30 minutes",
        "1 hour and 15 minutes",
        "1h30m",
        "1.5 hours",
        "20 or 30 minutes",
        "an hour and a half",
    ],
)
def test_compound_or_uncertain_durations_need_clarification(span):
    answer = request(f"Plan my morning from 8 to 11. I need {span} of editing.")
    assert isinstance(answer, str) and answer.count("?") == 1
