"""Practical questions use the current finding, not a keyword or old thread text."""

import json
from types import SimpleNamespace

import pytest

from assistant.today import initiative_chat as chat
from assistant.today import morning, week_reply
from assistant.today.findings import Finding, Initiative, Logistics, Source


@pytest.fixture
def findings(monkeypatch):
    def finding(kind, summary, title, **kwargs):
        return Finding(
            id=kind,
            kind=kind,
            version="v1",
            summary=summary,
            expires_at="2026-12-17T10:30:00",
            sources=[Source(title=title, text="Original notice.")],
            initiative=Initiative(surface="brief", reason="Time changed."),
            **kwargs,
        )

    need = finding(
        "logistics",
        "Try Grove by noon for boxed lunches.",
        "Grove",
        logistics=Logistics(
            state="fallback",
            reason="The original cutoff passed.",
            next_step="You have ten minutes at 10 AM to submit.",
            question=None,
            subject="boxed lunches",
            event_title="Holiday picnic",
            primary="Bo's Kitchen",
            providers=["Bo's Kitchen", "Grove"],
        ),
    )
    study = finding("study", "Read the guide.", "Exam guide")
    discovery = finding("discovery", "A jazz event is on tonight.", "Concert listings")
    items = [need, study, discovery]
    monkeypatch.setattr(
        morning,
        "access",
        lambda path: SimpleNamespace(
            morning=SimpleNamespace(revision=1, findings=items.copy())
        ),
    )
    monkeypatch.setattr(
        week_reply.local,
        "structured_output",
        lambda *a, **kw: pytest.fail("unexpected inference"),
    )
    return items


def test_names_beat_generic_event_and_calendar_words(tmp_path, findings):
    assert "doesn’t confirm a deadline" in chat.answer(
        tmp_path, "one", "What about the exam deadline?"
    )
    for text in [
        "What about the Holiday picnic event?",
        "Tell me about Grove.",
        "What about boxed lunches?",
    ]:
        assert chat.answer(tmp_path, "one", text) == findings[0].summary
    assert chat._topics(findings, "What changed at Grove on my calendar?") == [
        findings[0]
    ]
    assert chat._topics(findings, "Tell me about the jazz event.") == [findings[2]]


def test_deadline_needs_subject_match_even_if_previous_topic_was_logistics(
    tmp_path, findings
):
    assert chat._topics(findings, "What about the exam deadline?") == [findings[1]]
    assert chat.answer(tmp_path, "one", "What about Grove?") == findings[0].summary
    reply = chat.answer(tmp_path, "one", "What about the rent deadline?")
    assert "don’t have a current finding" in reply
    assert chat._topics(findings, "What about Groveland?") == []


def test_timing_then_next_step_are_informational(tmp_path, findings, monkeypatch):
    seen = []

    def step(model, turns, schema, validate, **kwargs):
        payload = json.loads(turns[1]["content"])
        assert payload["subject"] == findings[0].logistics.subject
        assert "step" in schema["properties"]["key"]["enum"]
        seen.append(payload["question"])
        return validate({"key": "step"})

    monkeypatch.setattr(week_reply.local, "structured_output", step)
    questions = ["When can I submit?", "What should I do next?"]
    for text in questions:
        assert "10 AM" in chat.answer(tmp_path, "one", text)
    assert seen == questions
    assert "Which finding" in chat.answer(tmp_path, "another", questions[-1])


def test_provider_question_and_followup_use_current_evidence_only(
    tmp_path, findings, monkeypatch
):
    seen = []

    def choose(model, turns, schema, validate, **kwargs):
        payload = json.loads(turns[1]["content"])
        assert payload["providers"] == findings[0].logistics.providers
        assert payload["decision"].startswith(findings[0].summary)
        assert "Original notice." not in turns[1]["content"]
        seen.append(payload)
        return validate({"key": "decision"})

    monkeypatch.setattr(week_reply.local, "structured_output", choose)
    first = chat.answer(tmp_path, "one", "Why can't I use Bo's Kitchen?")
    assert "cutoff passed" in first
    findings[0] = findings[0].model_copy(
        update={"summary": "Try Grove by 11 AM.", "version": "v2"}
    )
    second = chat.answer(tmp_path, "one", "What's the updated deadline?")
    assert "11 AM" in second and "noon" not in second
    assert len(seen) == 2 and "noon" not in str(seen[1])
    findings.pop(0)
    assert "no longer available" in chat.answer(
        tmp_path, "one", "What should I do next?"
    )


def test_qualified_introduction_goes_through_evidence_check(
    tmp_path, findings, monkeypatch
):
    monkeypatch.setattr(
        week_reply.local, "structured_output", lambda *a, **kw: "unknown"
    )
    answer = chat.answer(tmp_path, "one", "What about pricing at Grove?")
    assert "can’t verify" in answer and findings[0].summary not in answer


@pytest.mark.parametrize(
    "text",
    [
        "Order it for me.",
        "Could you please place an order?",
        "I’d like you to submit it.",
        "Go ahead and reserve that.",
        "Please send the files to Grove.",
        "Can you pay for it?",
    ],
)
def test_actions_declined_in_both_entry_points(tmp_path, findings, text):
    assert "can’t make changes" in chat.answer(tmp_path, "one", text)
    response = week_reply.answer(findings[0], text)
    assert "can’t place an order" in response.answer
    assert response.sources == []
