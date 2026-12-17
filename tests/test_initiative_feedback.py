"""A report can refer only to a current exercise in its own conversation."""

from types import SimpleNamespace

import pytest

from assistant.today import initiative_chat as chat
from assistant.today import morning, week_reply
from assistant.today.findings import Finding, Practice, Source, WebNote


@pytest.fixture
def trial(tmp_path, monkeypatch):
    exercise = Practice(
        start="Crease a scrap.",
        check="Do the edges match?",
        adjust="Try a shorter crease.",
        success="That fold works.",
    )
    finding = Finding(
        id="project-wrapper",
        kind="investigation",
        version="v1",
        summary="Gift wrapper · Try a paper fold.",
        expires_at="2026-12-23T00:00:00",
        web=WebNote(
            insight="Aligning edges can help folds.",
            next_step=exercise.start,
            limit="The paper has not been tested.",
            checked_on="2026-12-22",
        ),
        practice=exercise,
        sources=[
            Source(
                title="Goal",
                text="I tried a simple fold last year and it worked. I want a neat wrapper.",
            )
        ],
    )
    day = SimpleNamespace(revision=1, findings=[finding])
    monkeypatch.setattr(morning, "access", lambda path: SimpleNamespace(morning=day))
    monkeypatch.setattr(
        week_reply.local,
        "structured_output",
        lambda *a, **kw: pytest.fail("Unexpected inference"),
    )

    def ask(text, thread="home"):
        return chat.answer(tmp_path, thread, text, model="test")

    assert finding.summary in ask("Tell me about the gift wrapper.")
    return ask, day, exercise


def test_report_requires_focus_in_this_thread(trial):
    ask, _, exercise = trial
    assert "Which finding" in ask("it worked", thread="new")
    assert exercise.start == ask("What should I try first?")
    assert exercise.success == ask("it worked")


@pytest.mark.parametrize("report", ["it worked", "That didn't work, now what?"])
def test_new_version_does_not_inherit_an_outcome(trial, report):
    ask, day, _ = trial
    day.findings[0] = day.findings[0].model_copy(update={"version": "v2"})
    assert "exercise changed" in ask(report)
    assert "Which finding" in ask("it worked")


def test_note_lookup_can_still_read_the_latest_version(trial):
    ask, day, _ = trial
    item = day.findings[0]
    note = Source(title="Supplies", text="New roll of kraft paper.")
    day.findings[0] = item.model_copy(
        update={"version": "v2", "sources": [*item.sources, note]}
    )
    assert note.text in ask("What do my notes say?")


def test_stopping_releases_the_thread(trial):
    ask, _, _ = trial
    assert "leave it here" in ask("stop")
    assert "Which finding" in ask("it worked")


def test_unrelated_report_does_not_keep_the_exercise_in_focus(trial, monkeypatch):
    ask, _, exercise = trial
    calls = []

    def other(model, turns, schema, validate, **kw):
        calls.append(kw["tool_name"])
        return validate({"outcome": "other"})

    monkeypatch.setattr(week_reply.local, "structured_output", other)
    assert exercise.success not in ask("my barbecue works")
    assert "Which finding" in ask("it worked")
    assert calls == ["trial_feedback"]
