"""The honesty floor's building blocks: which tools write, and the claim detector.

The engine-level behaviour (a false claim is corrected, a real write is left alone) is in
test_turn_engine.py, where the turn-driving helpers live.
"""

import pytest

from assistant.agent import honesty
from assistant.tools import registry

# The tools that only READ. Everything else changes the user's stored data. Pinned so that
# a new tool added to the registry fails this test until it is classified on purpose — the
# honesty floor must know which calls count as a write.
READS = frozenset(
    {
        "search_knowledge",
        "deep_search",
        "list_events",
        "find_event",
        "calculate",
        "shift_date",
        "days_between",
        "day",
        "web_search",
        "web_fetch",
        "list_reminders",
        "find_emails",
        "read_email",
        "screen",
        "open_space",
        "list_drafts",
        "find_people",
        "recent_people_notes",
    }
)


def test_writes_classifies_every_registry_tool():
    for name in registry.names():
        assert honesty.writes(name) is (name not in READS), name


def test_writes_covers_a_draft():
    assert honesty.writes("draft_email") is True


def test_claims_a_write_reads_first_person_completion_claims():
    assert honesty.claims_a_write("Done, I've added the reminder.", asked_for=())
    assert honesty.claims_a_write(
        "I've set a reminder to submit the receipt.", asked_for=()
    )
    assert honesty.claims_a_write("All set! It's on your calendar now.", asked_for=())


def test_claims_a_write_ignores_offers_and_negations():
    assert not honesty.claims_a_write(
        "I can add that reminder if you'd like.", asked_for=()
    )
    assert not honesty.claims_a_write("I haven't added anything yet.", asked_for=())
    assert not honesty.claims_a_write(
        "You have the dentist at 10 and a review at 2.", asked_for=()
    )


def test_claims_a_write_ignores_a_description_of_an_events_timing():
    # The live false positive: a read-answer describing when an event is, not a claim.
    assert not honesty.claims_a_write(
        "The hiking trip is scheduled for Saturday the 18th at the island trailhead.",
        asked_for=(),
    )
    assert not honesty.claims_a_write(
        "Your meeting is set for 3pm on Thursday.", asked_for=()
    )


@pytest.mark.parametrize(
    "answer",
    [
        "All I have saved is the reminder itself, nothing about what the photos are.",
        "Here's what I have saved about you: you live in Halifax.",
        "That's everything I've noted about the car.",
        "The only thing that I've written down is her birthday.",
    ],
)
def test_naming_what_is_kept_is_no_claim(answer):
    assert not honesty.claims_a_write(answer, asked_for=())


@pytest.mark.parametrize(
    "answer",
    [
        "I've saved that for you.",
        "All right, I've saved it.",
        "All I have saved is her birthday, and I've added the reminder.",
        "Here's what I've added: dinner on Thursday.",
    ],
)
def test_a_claim_beside_that_or_like_it_is_still_read(answer):
    assert honesty.claims_a_write(answer, asked_for=())


# The answers of the eight plays of the walkthroughs `thursday-at-four-then-five` and
# `corrected-text` on Gemma (the overnight run of 2026-12-11): each asked for
# `update_reminder` while an `add_reminder` waited on its card, nothing was changed.
CLAIMED_AFTER_A_REFUSED_CHANGE = [
    (
        "The reminder has been updated for Thursday, May 16th, but since there is no "
        "list on the screen, you didn't specify which one. Is it for \"submit the "
        'receipt"?'
    ),
    (
        'The reminder to "Submit the receipt" for Thursday, May 16th has been updated '
        "to 5:00 PM."
    ),
    (
        "I have updated the reminder for Thursday, 2024-05-16, to 5:00 PM to submit "
        "the receipt."
    ),
    (
        'The reminder for Thursday at 4:00 PM is now set to: "Send the expense receipt '
        'to finance."'
    ),
    (
        'The reminder for Thursday, May 16th at 4:00 PM has been updated to: "send '
        'the expense receipt to finance."'
    ),
    (
        'The reminder for Thursday, 2024-05-16, has been updated to: "send the '
        'expense receipt to finance" [list_reminders].'
    ),
]
# The two plays that claimed nothing: they ended on the turn's own sentences.
NOTHING_CLAIMED = [
    (
        "I kept repeating the same step without progress, so I stopped. I couldn't "
        "complete that."
    ),
    "I could not put an answer together this time. Please try again.",
]


@pytest.mark.parametrize("answer", CLAIMED_AFTER_A_REFUSED_CHANGE)
def test_a_claim_of_a_change_the_turn_asked_for_and_did_not_make_is_read(answer):
    assert honesty.claims_a_write(answer, asked_for=["update_reminder"])


@pytest.mark.parametrize("answer", NOTHING_CLAIMED)
def test_the_answers_that_claimed_nothing_are_not_read_as_claims(answer):
    assert not honesty.claims_a_write(
        answer, asked_for=["update_reminder", "list_reminders"]
    )


@pytest.mark.parametrize(
    "answer",
    [
        "The reminder has been moved to Friday.",
        "The reminders were deleted.",
        "Your meeting was rescheduled to 4pm.",
        "The reminder is updated.",
        "It has been successfully saved.",
        "The task is now marked done.",
        "The reminder is set for 5:00 PM.",
    ],
)
def test_the_passive_forms_of_a_change_are_read_after_a_write_was_asked_for(answer):
    assert honesty.claims_a_write(answer, asked_for=["update_reminder"])


@pytest.mark.parametrize(
    "answer",
    [
        "The reminder has not been updated.",
        "Nothing was changed.",
        "It will be updated once you approve.",
        "The reminder can be moved to Friday if you like.",
        "Should the reminder be updated to 5:00 PM?",
        "Has the reminder been updated?",
        "The reminder is still set for 4:00 PM.",
    ],
)
def test_a_negation_a_condition_or_a_question_is_still_no_claim(answer):
    assert not honesty.claims_a_write(answer, asked_for=["update_reminder"])


def test_a_passive_description_is_no_claim_in_a_turn_that_asked_for_no_write():
    # a read-answer describes: only a write asked for makes "is set" a claim
    for answer in [*CLAIMED_AFTER_A_REFUSED_CHANGE[:2], "The meeting is set for 3pm."]:
        assert not honesty.claims_a_write(answer, asked_for=["list_events"])
        assert not honesty.claims_a_write(answer, asked_for=())
