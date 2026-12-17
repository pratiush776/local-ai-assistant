"""Local answers project the authorized source without turning it into an action."""

import json
from unittest.mock import Mock

import pytest
import test_imani_profile as profile

from assistant.today import (
    initiative_chat,
    investigation,
    morning,
    week_reply,
)
from assistant.today import (
    investigation_decision as policy,
)
from assistant.today.findings import Correction, Source
from assistant.tools import store

owner = profile.owner


@pytest.fixture
def decide(monkeypatch):
    mock = Mock(return_value=policy.Decision("local", evidence=(2,)))
    monkeypatch.setattr(policy, "decide", mock)
    monkeypatch.setattr(
        investigation.public_study, "read_topic", Mock(side_effect=AssertionError)
    )
    return mock


def finding(path):
    return next((f for f in morning.access(path).morning.findings if f.record), None)


def test_local_visibility_is_explicit_and_readers_use_only_current_sources(
    owner, decide, monkeypatch
):
    assert investigation.prepare(owner) == "local"
    assert not finding(owner)
    with pytest.raises(ValueError):
        investigation.prepare(owner, publish_local=True, allow_public_search=True)
    assert investigation.prepare(owner, publish_local=True) == "local"
    f = finding(owner)
    reply = week_reply.answer(f, "What changed?")
    assert "Screening log" in reply.answer and "Atlas Room" in reply.answer
    assert not any(s.url for s in reply.sources)
    assert "notes only" in week_reply.answer(f, "Show me the links").answer
    assert "haven’t checked" in week_reply.answer(f, "Did you test it?").answer
    assert "can’t make changes" in week_reply.answer(f, "Move the screening").answer
    assert week_reply.answer(f, "stop").clear_focus
    assert decide.call_count == 2
    monkeypatch.setattr(week_reply.local, "structured_output", lambda *a, **k: "update")
    assert "haven’t changed" in week_reply.answer(f, "That moved to the hall.").answer
    assert finding(owner) == f
    assert investigation.prepare(owner, forget_only=True) == "forgotten"
    assert not finding(owner)


def test_question_is_not_a_success_or_a_public_lookup(owner, decide):
    decide.return_value = policy.Decision("ask", question="Which room did you book?")
    assert investigation.prepare(owner, publish_local=True) == "ask"
    f = finding(owner)
    assert f.record == "question" and f.summary.endswith("Which room did you book?")
    assert len(f.sources) == 1 and not f.practice and not f.web
    assert "no matching entry" in week_reply.answer(f, "What can’t you verify?").answer
    assert (
        week_reply.answer(f, "What did I decide?").answer == "Which room did you book?"
    )


def test_conversation_explains_a_check_without_becoming_progress(owner, decide):
    investigation.prepare(owner, publish_local=True)
    f = finding(owner)
    assert "You asked" in week_reply.answer(f, "Why this?").answer
    check = Source(title="Progress check", text="Did I book the screening room?")
    quote = Source(title="Your conversation", text="I promised to book a room.")
    entry = f.sources[1]
    f = f.model_copy(update={"sources": [check, entry, quote]})
    why = week_reply.answer(f, "Why this?")
    assert quote.text in why.answer and "You asked" not in why.answer
    assert "conversation" in week_reply.answer(f, "Show me the links").answer
    for prompt in ("What changed?", "Show me the sources", "What do my notes say?"):
        reply = week_reply.answer(f, prompt)
        assert entry.text in reply.answer and quote.text not in reply.answer
        assert reply.sources == [check, entry, quote]
    corrected = f.model_copy(
        update={
            "correction": Correction(text="Moved to Room 3.", at="2026-12-16T08:30:00")
        }
    )
    material = week_reply.answer(corrected, "Show me the sources").answer
    assert (
        "Room 3" in material and entry.text in material and quote.text not in material
    )
    assert quote.text in week_reply.answer(corrected, "Why this?").answer


def test_conversation_without_a_note_leaves_progress_open(owner, decide):
    decide.return_value = policy.Decision("ask", question="Which room did you book?")
    investigation.prepare(owner, publish_local=True)
    check = Source(title="Progress check", text="Did I book the screening room?")
    quote = Source(title="Your conversation", text="I promised to book a room.")
    f = finding(owner).model_copy(update={"sources": [check, quote]})
    for prompt in ("What can’t you verify?", "Show me the sources"):
        reply = week_reply.answer(f, prompt)
        assert (
            "matching progress entry" in reply.answer and quote.text not in reply.answer
        )
    assert quote.text in week_reply.answer(f, "Why this?").answer
    assert week_reply.answer(f, "What changed?").answer == "Which room did you book?"
    missing = f.model_copy(update={"record": "answer"})
    assert (
        "don’t have a current entry"
        in week_reply.answer(missing, "What changed?").answer
    )


@pytest.mark.parametrize(
    "invalid",
    [
        policy.Decision("ask", question="Make a change"),
        policy.Decision("ask", question="Which one? When?"),
        policy.Decision("local", evidence=(-1,)),
        policy.Decision("local", evidence=(0, 1)),
        policy.Decision("local", evidence=()),
    ],
)
def test_unusable_decisions_stay_hidden(owner, decide, invalid):
    decide.return_value = invalid
    assert investigation.prepare(owner, publish_local=True) == "skip"
    assert not finding(owner)


def test_dismissal_and_permission_changes_hide_answers(owner, decide):
    investigation.prepare(owner, publish_local=True)
    f = finding(owner)
    morning.access(
        owner,
        morning.ChangeMorning(
            revision=morning.access(owner).morning.revision,
            action="dismiss_finding",
            finding_id=f.id,
            version=f.version,
        ),
    )
    assert not finding(owner)
    assert investigation.prepare(owner, publish_local=True) == "skip"
    profile.step(owner, "reset")
    investigation.prepare(owner, publish_local=True)
    assert finding(owner)
    with store.connect() as db:
        db.execute("UPDATE decision_notes SET approved=0 WHERE id='atlas'")
    assert not finding(owner)
    assert investigation.prepare(owner, publish_local=True) == "skip"


def test_changed_during_model_call_discards_the_answer(owner, decide):
    def revoke(*args, **kwargs):
        with store.connect() as db:
            db.execute("UPDATE decision_notes SET approved=0 WHERE id='atlas'")
        return policy.Decision("local", evidence=(2,))

    decide.side_effect = revoke
    assert investigation.prepare(owner, publish_local=True) == "changed"
    assert not finding(owner)


def test_stale_corrupt_or_oversized_records_are_never_silently_clipped(owner, decide):
    investigation.prepare(owner, publish_local=True)
    with store.connect() as db:
        _, scope = investigation._snapshot(db)
        db.execute(
            "UPDATE week_work SET result=? WHERE kind='investigation'",
            (json.dumps({"support": [98], "record": "answer", "question": None}),),
        )
    assert not finding(owner)
    scope.notes[2]["text"] = "We compared the results. " * 9 + "One still differs."
    cached = investigation.LocalReview(record="answer", support=[2], question=None)
    f = cached.finding(scope)
    assert "See the entry" in f.summary and "One still differs." in f.sources[1].text


def test_stale_thread_cannot_apply_an_old_report(owner, decide):
    investigation.prepare(owner, publish_local=True)

    def send(question):
        return initiative_chat.answer(owner, "current-film", question)

    assert "Atlas Room" in send("Tell me about Thursday’s film screening")
    profile.step(owner, "next_day")
    investigation.prepare(owner, publish_local=True)
    assert "entry changed" in send("That worked")


def test_latest_report_is_separate_from_recorded_evidence(owner, decide, monkeypatch):
    investigation.prepare(owner, publish_local=True)
    f = finding(owner)

    def refuse(*args, **kwargs):
        return "unknown"

    monkeypatch.setattr(week_reply.local, "structured_output", refuse)
    change = week_reply.answer(f, "Actually I changed the venue for the film.")
    assert change.record_reply == "update" and not change.sources
    assert (
        week_reply.answer(f, "What if I changed the venue for the film?").record_reply
        is None
    )
    assert (
        week_reply.answer(f, "I changed the poster for a bake sale.").record_reply
        is None
    )
    assert week_reply.answer(f, "Stop.").record_reply == "stop"
    recall = week_reply.answer(f, "What changed?")
    assert recall.record_reply == "recall" and recall.sources == f.sources
    assert finding(owner) == f
