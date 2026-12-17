"""Recognition can offer a review. A separate authorized change applies it."""

from unittest.mock import Mock

import pytest

from assistant.models import gateway
from assistant.today import update_review as review
from assistant.today.findings import Finding, Source


@pytest.fixture
def record():
    return Finding(
        id="ledger",
        kind="investigation",
        record="answer",
        version="one",
        summary="Ledger · “The last column is still open.”",
        sources=[
            Source(title="Goal", text="Did I check the entire ledger?"),
            Source(title="Desk", text="The last column is still open."),
        ],
        expires_at="2026-12-17T10:00:00",
    )


@pytest.mark.parametrize(
    "message",
    [
        "What if I checked the ledger today?",
        "I checked it. Please send the ledger.",
        "I checked the ledger. Don't keep this.",
        "I will check the ledger tomorrow.",
        "I checked five. I still have to check the rest.",
        "I checked the ledger. Off the record.",
        "The last column is still open.",
        "x" * 301,
    ],
)
def test_no_review_for_unsupported_messages(record, message, monkeypatch):
    pick = Mock(side_effect=AssertionError)
    monkeypatch.setattr(review.investigation_feedback, "_pick", pick)
    assert not review.eligible(record, message, model="local-test")
    pick.assert_not_called()


def test_context_before_an_update_is_kept_intact(record, monkeypatch):
    pick = Mock(side_effect=["yes", "yes", "yes", "no"])
    monkeypatch.setattr(review.investigation_feedback, "_pick", pick)
    message = "What a shift. We checked the entire ledger tonight."
    assert review.eligible(record, message, model="local-test")
    assert pick.call_args.args[3]["new_message"] == message
    assert not review.eligible(record, message, model="local-test")
    pick.side_effect = gateway.Preempted("day_question")
    assert not review.eligible(record, message, model="local-test")
    pick.side_effect = AssertionError
    link = Source(title="Site", text="Text", url="https://example.test")
    assert not review.eligible(
        record.model_copy(update={"sources": [link]}), message, model="local-test"
    )


def test_new_choice_compares_the_question_without_anchoring_on_old_answer(
    record, monkeypatch
):
    question = "Which hall did we choose for the reading?"
    report = "We chose the south hall for the reading."
    choice = record.model_copy(
        update={
            "sources": [
                Source(title="Goal", text="I have a stack of tickets. " + question)
            ],
            "summary": "Reading · “North hall.”",
        }
    )
    pick = Mock(side_effect=["yes", "no"])
    monkeypatch.setattr(review.investigation_feedback, "_pick", pick)
    assert review.eligible(choice, report, model="local-test")
    assert pick.call_args.args[3] == {"question": question, "message": report}
    assert not review.eligible(choice, report, model="local-test")


def test_confirmation_is_specific_to_profile_revision_text_and_task(
    tmp_path, record, monkeypatch
):
    path = tmp_path / "one.db"
    message = "I checked the ledger."
    proof = review.token(path, 3, record, message)
    assert review.matches(path, 3, record, message, proof)
    assert not review.matches(tmp_path / "two.db", 3, record, message, proof)
    assert not review.matches(path, 4, record, message, proof)
    assert not review.matches(path, 3, record, message + " Really.", proof)
    for change in ({"id": "another"}, {"version": "two"}):
        assert not review.matches(
            path, 3, record.model_copy(update=change), message, proof
        )
    monkeypatch.setattr(review, "_SESSION", b"different session")
    assert not review.matches(path, 3, record, message, proof)
