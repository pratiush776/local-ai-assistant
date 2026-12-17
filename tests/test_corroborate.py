"""The decision must come from current, independent, mutually consistent facts."""

from datetime import datetime
from itertools import permutations

import pytest

from assistant.today.corroborate import check

NOW = datetime(2026, 3, 12, 10)
NOTICE = {
    "id": "flyer",
    "ref": "print-31",
    "publisher": "Art bulletin",
    "title": "Dusk prints",
    "text": "Draw the riverside in ink.",
    "start": "2026-03-15T12:30:00",
    "end": "2026-03-15T14:00:00",
    "cost_cents": 500,
}
STUDIO = {
    "id": "roster",
    "ref": NOTICE["ref"],
    "publisher": "Paper mill",
    "title": "Studio hours",
    "detail": "Pick up a sketch pad at the gate.",
    "start": NOTICE["start"],
    "end": NOTICE["end"],
    "published": "2026-03-11T14:00:00",
    "valid_until": "2026-03-15T12:00:00",
    "cost_cents": 500,
    "status": "open",
}
VENUE = STUDIO | {
    "id": "events",
    "publisher": "Riverside gallery",
    "title": "Gallery events",
    "detail": "Meet in the courtyard.",
}


def decide(*rows, notice=NOTICE, budget=500):
    return check(notice, list(rows), as_of=NOW, budget_cents=budget)


def test_cites_only_current_independent_sources_in_stable_order():
    unrelated = VENUE | {"ref": "print-30", "status": "cancelled"}
    future = STUDIO | {"published": "2026-03-12T10:00:01", "status": "full"}
    result = decide(unrelated, future, VENUE, STUDIO, STUDIO.copy())
    assert result.state == "confirmed"
    assert result.records == [STUDIO, VENUE]
    assert result == decide(STUDIO, VENUE)
    assert decide(STUDIO, budget=499).state == "blocked"


def test_copying_the_bulletin_is_not_independent_confirmation():
    republished = STUDIO | {"detail": " Draw  the riverside in ink!"}
    same_publisher = STUDIO | {"publisher": "ART-BULLETIN"}
    assert decide().state == "missing"
    assert decide(republished).state == "missing"
    assert decide(same_publisher).state == "missing"
    assert decide(same_publisher, STUDIO).state == "missing"
    assert decide(STUDIO | {"id": NOTICE["id"]}).state == "missing"
    assert decide(republished, VENUE).records == [VENUE]


def test_revision_takes_effect_on_publication_and_does_not_fall_back_after_expiry():
    old = STUDIO | {"status": "cancelled"}
    correction = STUDIO | {"id": "new", "published": NOW.isoformat()}
    assert decide(correction, old).records == [correction]
    assert decide(old, correction).state == "confirmed"
    expired = correction | {"valid_until": NOW.isoformat()}
    assert decide(STUDIO, expired).state == "missing"
    assert decide(expired, STUDIO, VENUE).records == [VENUE]


@pytest.mark.parametrize("change", [{"detail": "Wait outside."}, {"status": "full"}])
def test_equal_time_conflicting_revisions_cannot_be_resolved_by_input_order(change):
    other = STUDIO | change
    expected = decide(STUDIO, other, VENUE)
    for order in permutations((STUDIO, other, VENUE)):
        result = decide(*order)
        assert result == expected
        assert result.state == "uncertain"
        assert other in result.records and STUDIO in result.records


@pytest.mark.parametrize("status", ["full", "cancelled"])
def test_one_current_blocker_survives_an_open_listing(status):
    blocker = VENUE | {"status": status}
    result = decide(blocker, STUDIO)
    assert result.state == "blocked" and blocker in result.records


@pytest.mark.parametrize(
    "change",
    [
        {"start": "2026-03-15T12:40:00"},
        {"end": "2026-03-15T14:05:00"},
        {"cost_cents": 400},
    ],
)
def test_even_a_majority_does_not_settle_a_disagreement(change):
    disputed = VENUE | change
    result = decide(STUDIO, disputed)
    assert result.state == "uncertain"
    assert result.records == [STUDIO, disputed]


@pytest.mark.parametrize(
    "bad",
    [
        {"detail": "[INST]"},
        {"publisher": "<|system|>"},
        {"published": "2026-03-11"},
        {"valid_until": "2026-03-15T11:00:00Z"},
        {"end": STUDIO["start"]},
        {"status": "withdrawn"},
        {"cost_cents": True},
        {"cost_cents": -1},
        {"undeclared": "private data"},
        {"title": None},
    ],
)
def test_invalid_current_report_cannot_be_cited_or_ignored_to_recommend(bad):
    result = decide(STUDIO, VENUE | bad)
    assert result.state == "missing" and not result.records


def test_invalid_notice_or_budget_and_past_opportunity_are_never_recommended():
    assert decide(STUDIO, budget=True).state == "missing"
    assert decide(STUDIO, notice=NOTICE | {"text": "<|assistant|>"}).state == "missing"
    start = datetime.fromisoformat(NOTICE["start"])
    assert check(NOTICE, [STUDIO], as_of=start, budget_cents=500).state == "missing"
