"""Discuss a current research result without commingling projects or browsing."""

import json
from types import SimpleNamespace

import pytest

from assistant.today import initiative_chat as chat
from assistant.today import morning, week_reply
from assistant.today.findings import Finding, Practice, Source, WebNote


@pytest.fixture
def findings(monkeypatch):
    lead = Finding(
        id="lantern",
        kind="investigation",
        version="a",
        summary="Paper lanterns · Try testing a fold on scrap paper.",
        expires_at="2026-12-18T00:00:00",
        web=WebNote(
            insight="Scoring cardstock helps it fold along a line.",
            next_step="Try scoring a discarded cover with the blunt tool.",
            limit="I haven’t tried this on your paper.",
            checked_on="2026-12-16",
        ),
        sources=[
            Source(title="Goal", text="I want my cardstock lanterns to fold cleanly."),
            Source(
                title="Inventory", text="I kept the booklet covers and a blunt tool."
            ),
            Source(
                title="Craft Lab", text="Score before folding.", url="https://a.test"
            ),
            Source(
                title="Art School", text="Crease along the score.", url="https://b.test"
            ),
        ],
    )
    guide = lead.model_copy(
        update={
            "id": "guide",
            "kind": "study",
            "summary": "Your exam calls for another example.",
            "web": lead.web.model_copy(
                update={
                    "insight": "Another example is stenciling.",
                    "limit": "Check with the instructor.",
                }
            ),
            "sources": [
                Source(title="Guide", text="Find two techniques."),
                Source(title="Course notes", text="Woodcuts."),
            ],
        }
    )
    items = [guide, lead]

    def read(_path):
        return SimpleNamespace(
            morning=SimpleNamespace(revision=1, findings=list(items))
        )

    monkeypatch.setattr(morning, "access", read)
    monkeypatch.setattr(
        week_reply.local,
        "structured_output",
        lambda *a, **kw: pytest.fail("unexpected inference"),
    )
    return items


@pytest.fixture
def ask(tmp_path):
    return lambda q, thread="primary": chat.answer(tmp_path, thread, q, model="local")


@pytest.mark.parametrize(
    "question, expected, excluded",
    [
        ("How does that work?", "Scoring cardstock", "Inventory"),
        ("Why suggest this?", "I want my cardstock", "Woodcuts"),
        ("What should I try first?", "discarded cover", "online"),
        ("Where did this come from?", "Craft Lab", "Inventory"),
        ("Which sources did you check?", "Art School", "Guide"),
        ("What do my notes say?", "blunt tool", "Art School"),
        ("Will it work for me?", "I haven’t tried", "Woodcuts"),
    ],
)
def test_followup_on_both_surfaces(findings, ask, question, expected, excluded):
    project = findings[1]
    reply = week_reply.answer(project, question)
    assert expected in reply.answer and excluded not in reply.answer
    assert reply.sources == project.sources
    assert project.web.insight in ask("What did you find online for my lanterns?")
    assert ask(question) == reply.answer


def test_broad_request_lists_current_web_results_and_clears_focus(findings, ask):
    guide, project = findings
    findings.append(
        project.model_copy(
            update={
                "id": "other",
                "kind": "discovery",
                "summary": "Park outing",
                "web": None,
            }
        )
    )
    assert project.summary in ask("Tell me about paper lanterns")
    summary = ask("What did you find on the web?")
    assert project.web.insight in summary and guide.web.insight in summary
    assert project.web.next_step in summary
    assert guide.web.limit in summary and "Park outing" not in summary
    assert "Which finding" in ask("Which sources?")
    assert guide.web.insight in ask(
        "What second example did you find online for my exam?"
    )
    assert project.web.insight in ask("What did you find on the web about cardstock?")
    assert project.web.next_step in ask("What is the first step for my lanterns?")


def test_no_leak_to_new_thread_unrelated_topic_or_ambiguous_project(findings, ask):
    project = findings[1]
    assert project.summary in ask("What about the lanterns?")
    assert "Which finding" in ask("Which sources?", thread="other")
    assert "current finding" in ask("What did you find online about locksmiths?")
    assert "Which finding" in ask("Which sources?")
    assert project.summary in ask("Tell me about the lanterns.")
    assert "Which finding" in ask("How do I start a tomato garden?")
    assert "Which finding" in ask("What do my notes say?")
    findings.append(
        project.model_copy(
            update={"id": "other", "summary": "Cardstock dolls · use wire."}
        )
    )
    assert "Which finding" in ask("What did you find online about cardstock?")


def test_changes_to_project_reread_and_withdrawn(findings, ask):
    guide, project = findings
    assert project.web.insight in ask("What did you find online about my lanterns?")
    findings[1] = project.model_copy(
        update={"version": "b", "sources": [project.sources[0], *project.sources[2:]]}
    )
    assert "without a separate note" in ask("What do my notes say?")
    findings.pop()
    assert "no longer available" in ask("Which sources?")
    assert guide.web.limit in ask("What did you find on the web?")


def test_action_and_unknown_fact_do_not_supply_authority(findings, ask, monkeypatch):
    project = findings[1]
    assert "can’t make changes" in ask("Please book this for me")
    assert not week_reply.answer(project, "Save this to my calendar").sources

    def select(model, turns, schema, validate, **kw):
        assert model == "local"
        payload = json.loads(turns[1]["content"])
        assert "Woodcuts" not in str(payload)
        assert project.web.insight in payload["answers"]["technique"]
        return validate({"key": "unknown"})

    monkeypatch.setattr(week_reply.local, "structured_output", select)
    assert "can’t verify" in ask("Is this cardstock recyclable?")


def test_public_overview_rechecks_sources_even_when_revision_unchanged(
    findings, ask, monkeypatch
):
    read = morning.access

    def revoke(path):
        state = read(path)
        if len(findings) > 1:
            findings.pop()
        return state

    monkeypatch.setattr(morning, "access", revoke)
    result = ask("What did you find online?")
    assert "evidence changed" in result and "lanterns" not in result


def test_links_are_public_and_price_is_unavailable_without_guessing(findings, ask):
    item = findings[1]
    assert item.summary in ask("Tell me about paper lanterns.")
    assert "https://a.test" in ask("Show me the links")
    reply = week_reply.answer(item, "How much do cardstock lanterns cost?")
    assert "can’t verify" in reply.answer and not reply.sources


def test_study_only_keeps_the_generic_second_method_prompt(findings, ask):
    findings.pop()
    assert findings[0].web.insight in ask("What second method did you find online?")


def test_practice_stays_with_the_finding(findings, ask):
    project = findings[1]
    practice = Practice(
        start="Score one scrap.",
        check="Does the fold stay straight?",
        adjust="Use a shorter crease.",
    )
    findings[1] = project.model_copy(update={"practice": practice})
    assert project.summary in ask("Tell me about paper lanterns.")
    assert "booklet covers" in ask("What do I have?")
    for question, expected in [
        ("How do I start?", practice.start),
        ("How will I know it worked?", practice.check),
        ("What should I look for?", practice.check),
        ("What if that doesn't work?", practice.adjust),
        ("That didn't work, now what?", practice.adjust),
    ]:
        assert ask(question) == expected
        assert week_reply.answer(findings[1], question).answer == expected
    assert "Which finding" in ask("What if it fails?", "other")
    assert "Which finding" in ask("How can I fix my sink?")
    assert not week_reply.answer(project, "How can I tell?").sources


@pytest.mark.parametrize(
    "report, outcome, expected",
    [
        ("Can't use the press today.", "blocked", "available"),
        ("Can’t use the press today.", "blocked", "available"),
        ("hmm edges still split after that", "failure", "Decrease pressure"),
        ("Looks better and lines up, finally.", "success", "worked"),
        ("seems ok, is that enough?", "success", "Does it line up"),
        ("did the first part, not sure", "unclear", "Does it line up"),
        ("I want to leave it there", "stop", "leave it here"),
    ],
)
def test_report_uses_current_practice_without_claiming_to_inspect_it(
    findings, ask, monkeypatch, report, outcome, expected
):
    practice = Practice(
        start="Fold a cover.",
        check="Does it line up?",
        adjust="Decrease pressure.",
        criteria="Both edges meet.",
    )
    project = findings[1].model_copy(update={"practice": practice})
    findings[1] = project
    assert project.summary in ask("Tell me about paper lanterns.")

    def judge(model, turns, schema, validate, **kw):
        assert model == "local" and kw["tool_name"] == "trial_feedback"
        assert json.loads(turns[-1]["content"]) == {
            "trial": practice.start,
            "check": practice.criteria,
            "message": report,
        }
        return validate({"outcome": outcome})

    monkeypatch.setattr(week_reply.local, "structured_output", judge)
    reply = week_reply.answer(project, report, model="local")
    assert expected in reply.answer
    assert ask(report) == reply.answer
    assert reply.model_dump() == {"answer": reply.answer, "sources": []}
    assert "criteria" not in practice.model_dump()


@pytest.mark.parametrize(
    "result",
    [
        None,
        ["failure"],
        {"outcome": "success", "more": "untrusted"},
        {"outcome": "invented"},
    ],
)
def test_invalid_trial_feedback_does_not_indicate_success(
    findings, monkeypatch, result
):
    practice = Practice(start="Fold.", check="Straight?", adjust="Try again.")
    project = findings[1].model_copy(update={"practice": practice})
    monkeypatch.setattr(
        week_reply.local,
        "structured_output",
        lambda m, t, s, validate, **kw: validate(result),
    )
    reply = week_reply.answer(project, "I had a go just now.", model="local")
    assert "What happened" in reply.answer and not reply.sources


def test_brief_outcomes_do_not_infer_or_act(findings):
    practice = Practice(start="Fold.", check="Straight?", adjust="Try again.")
    project = findings[1].model_copy(update={"practice": practice})
    for report, expected in (
        ("That worked!", practice.success),
        ("I tried it", practice.check),
        ("That didn’t work.", practice.adjust),
    ):
        answer = week_reply.answer(project, report)
        assert answer.answer == expected and not answer.sources
    assert "can’t make changes" in week_reply.answer(project, "Save that draft").answer


@pytest.mark.parametrize(
    ("issue", "expected"),
    [
        ("unavailable", "Pause."),
        ("mismatch", "Recopy."),
        ("unchecked", "Compare."),
        ("none", "Confirmed."),
    ],
)
def test_later_problem_takes_precedence_over_partial_success(
    findings, monkeypatch, issue, expected
):
    trial = Practice(
        start="Copy.",
        check="Verify.",
        adjust="Recopy.",
        blocked="Pause.",
        success="Confirmed.",
        check_set=True,
        clarify="Compare.",
    )
    selected = findings[1].model_copy(update={"practice": trial})
    seen = []

    def pick(model, turns, schema, validate, **kw):
        seen.append(kw["tool_name"])
        return validate({"outcome": "success" if len(seen) == 1 else issue})

    monkeypatch.setattr(week_reply.local, "structured_output", pick)
    answer = week_reply.answer(
        selected, "First part looked fine until the drive stopped."
    )
    assert answer.answer == expected and answer.sources == []
    assert seen == ["trial_feedback", "trial_constraint"]


@pytest.mark.parametrize(
    ("choice", "expected"),
    [("more", "Make it larger."), ("less", "Make it smaller."), ("none", "Which way?")],
)
def test_opposite_adjustments_need_the_observed_symptom(
    findings, monkeypatch, choice, expected
):
    trial = Practice(
        start="Print.",
        check="Check the scale.",
        adjust="Adjust.",
        diagnose="Which way?",
        retries={
            "more": ("too small", "Make it larger."),
            "less": ("too large", "Make it smaller."),
        },
    )
    selected = findings[1].model_copy(update={"practice": trial})

    def pick(model, turns, schema, validate, **kw):
        if kw["tool_name"] == "trial_feedback":
            return validate({"outcome": "failure"})
        assert kw["tool_name"] == "trial_symptom"
        assert "Make it" not in str(turns)
        return validate({"outcome": choice})

    monkeypatch.setattr(week_reply.local, "structured_output", pick)
    assert (
        week_reply.answer(selected, "I tried that and it still looks wrong.").answer
        == expected
    )
    assert trial.model_dump() == {
        "start": "Print.",
        "check": "Check the scale.",
        "adjust": "Adjust.",
    }
