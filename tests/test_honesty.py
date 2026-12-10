"""The honesty floor's building blocks: which tools write, and the claim detector.

The engine-level behaviour (a false claim is corrected, a real write is left alone) is in
test_turn_engine.py, where the turn-driving helpers live.
"""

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
        "current_time",
        "web_search",
        "web_fetch",
        "list_reminders",
        "find_emails",
        "read_email",
        "screen",
        "list_drafts",
        "find_people",
        "recent_people_notes",
    }
)


def test_writes_classifies_every_registry_tool():
    for name in registry.names():
        assert honesty.writes(name) is (name not in READS), name


def test_writes_covers_the_ungated_draft():
    # draft_email neither asks for approval nor destroys, yet it writes.
    assert honesty.writes("draft_email") is True


def test_claims_a_write_reads_first_person_completion_claims():
    assert honesty.claims_a_write("Done, I've added the reminder.")
    assert honesty.claims_a_write("I've set a reminder to submit the receipt.")
    assert honesty.claims_a_write("All set! It's on your calendar now.")


def test_claims_a_write_ignores_offers_and_negations():
    assert not honesty.claims_a_write("I can add that reminder if you'd like.")
    assert not honesty.claims_a_write("I haven't added anything yet.")
    assert not honesty.claims_a_write("You have the dentist at 10 and a review at 2.")


def test_claims_a_write_ignores_a_description_of_an_events_timing():
    # The live false positive: a read-answer describing when an event is, not a claim.
    assert not honesty.claims_a_write(
        "The hiking trip is scheduled for Saturday the 18th at the island trailhead."
    )
    assert not honesty.claims_a_write("Your meeting is set for 3pm on Thursday.")
