"""The brief can be quiet even after several successful investigations."""

from datetime import datetime, timedelta

import pytest

from assistant.today.findings import Comparison, Finding, Observation, Research, Source
from assistant.today.judgment import choose

NOW = datetime(2027, 3, 8, 9)
TOMORROW = NOW + timedelta(days=1)
DUE = NOW + timedelta(days=2)
SOURCES = [
    Source(title="Test guide", text="Explain both examples."),
    Source(title="Language notes", text="Two examples from practice."),
]


def event(at=DUE, title="Spanish test"):
    return {
        "title": title,
        "start": at.isoformat(),
        "end": (at + timedelta(hours=1)).isoformat(),
    }


def item(kind, **extra):
    return Finding(
        kind=kind,
        id=kind,
        summary="A finding.",
        version="current",
        expires_at=DUE.isoformat(),
        sources=SOURCES,
        **extra,
    )


def compare(
    *, first=True, second=False, motivation="I'm practising for my Spanish test."
):
    rows = [
        Observation(
            option=option,
            condition="12 hours" if matches else "2 hours",
            score=score,
            total=10,
            comparable=matches,
        )
        for option, score, matches in [
            ("Dictation", 8, first),
            ("Flash cards", 9, second),
        ]
    ]
    trial = Comparison(
        question="Which method helps me remember?",
        motivation=Source(title="Conversation", text=motivation)
        if motivation
        else None,
        as_of=NOW.date().isoformat(),
        condition="12 hours",
        state="limited" if first and second else "gap",
        rows=rows,
        explanation="The timing matters.",
        steps=[],
    )
    return item("comparison", comparison=trial)


def opportunity(*, start=TOMORROW, decision="confirmed", checked=NOW):
    return item(
        "discovery",
        research=Research(
            starts_at=start.isoformat() if start else None,
            decision=decision,
            why="It brings together trails and photography.",
            check="Venue status",
            checked_on=checked.date().isoformat(),
            next_step=None,
        ),
    )


def surfaced(rows):
    return [item.id for item in rows if item.initiative.surface == "brief"]


def test_all_updates_but_only_one_elective_lead_across_input_orderings():
    change = item("update")
    guide = item("study")
    question = compare()
    other = change.model_copy(update={"id": "other"})
    for candidates in (
        [guide, change, question, other],
        [question, change, guide, other],
    ):
        arranged = choose(candidates, NOW, [event()])
        assert surfaced(arranged) == ["update", "other", "comparison"]
        assert arranged[-1].initiative.surface == "context"
        reply = arranged[2].initiative
        assert "Spanish test" in reply.reason and "Wednesday" in reply.reason
        assert reply.question == "Do you have a score for flash cards after 12 hours?"
        assert sum(bool(row.initiative.question) for row in arranged) == 1
        assert (
            arranged[2].sources == question.sources
            and arranged[2].version == question.version
        )
        assert all(row.initiative is None for row in candidates)


@pytest.mark.parametrize(
    "calendar",
    [
        [],
        [event(title="Test")],
        [event(title="Spanish")],
        [event(title="History test")],
        [event(title="Spanish tests")],
        [event(NOW)],
        [event(DUE + timedelta(days=1))],
        [event(), event(TOMORROW)],
        [event() | {"end": "invalid"}],
    ],
)
def test_a_weak_ambiguous_or_distant_commitment_does_not_earn_a_question(calendar):
    rows = choose([compare()], NOW, calendar)
    assert rows[0].initiative.surface == "context"
    assert rows[0].initiative.question is None


def test_context_survives_quiet_and_previous_findings_do_not_repeat():
    quiet = choose(
        [compare(), opportunity(), item("update")], NOW, [event()], quiet=True
    )
    assert surfaced(quiet) == ["update"] and len(quiet) == 3
    assert not any(f.initiative.question for f in quiet)
    earlier = [
        row.model_copy(update={"carried": True}) for row in (compare(), opportunity())
    ]
    result = choose(earlier, NOW, [event()])
    assert not surfaced(result) and all(f.carried for f in result)


def test_ask_only_for_the_one_measurement_that_would_close_the_gap():
    both_missing = compare(first=False)
    for candidate in (
        both_missing,
        compare(motivation=None),
        compare().model_copy(update={"sources": SOURCES[:1]}),
    ):
        assert not surfaced(choose([candidate], NOW, [event()]))
    reversed_case = choose([compare(first=False, second=True)], NOW, [event(TOMORROW)])
    assert "dictation" in reversed_case[0].initiative.question
    assert "tomorrow" in reversed_case[0].initiative.reason
    matched = choose([compare(second=True)], NOW, [event()])
    assert surfaced(matched) == ["comparison"]
    assert matched[0].initiative.question is None


@pytest.mark.parametrize("decision", ["blocked", "uncertain"])
def test_correction_beats_new_question_and_never_turns_into_an_offer(decision):
    result = choose(
        [compare(), opportunity(start=DUE, decision=decision)], NOW, [event()]
    )
    assert surfaced(result) == ["discovery"]
    assert "no longer reliable" in result[0].initiative.reason
    assert all(row.initiative.question is None for row in result)
    assert result[0].research.decision == decision and result[0].idea_id is None


def test_report_expiry_does_not_manufacture_urgency():
    early = opportunity(start=DUE).model_copy(
        update={"expires_at": (NOW + timedelta(minutes=10)).isoformat()}
    )
    assert not surfaced(choose([early], NOW, []))
    assert choose([early], NOW + timedelta(minutes=10), []) == []
    for stale in (
        opportunity(start=None),
        opportunity(start=NOW),
        opportunity(checked=NOW - timedelta(days=1)),
    ):
        assert not surfaced(choose([stale], NOW, []))
    current = choose([item("study"), opportunity()], NOW, [event()])
    assert surfaced(current) == ["discovery"]
    assert "tomorrow" in current[0].initiative.reason


def test_guide_requires_the_current_linked_commitment():
    guide = item("study")
    assert surfaced(choose([guide], NOW, [event()])) == ["study"]
    assert not surfaced(choose([guide], NOW, [event(TOMORROW)]))
    assert not surfaced(choose([guide], NOW, [event(title="Family lunch")]))


def test_a_repeated_finding_never_produces_two_prompts():
    repeated = compare()
    result = choose([repeated, repeated], NOW, [event()])
    assert surfaced(result) == ["comparison"]
    assert sum(bool(f.initiative.question) for f in result) == 1


def test_malformed_timing_cannot_create_an_urgent_lead():
    dubious = opportunity()
    invalid = dubious.model_copy(
        update={
            "research": dubious.research.model_copy(update={"starts_at": "yesterday"})
        }
    )
    expired = compare().model_copy(update={"expires_at": "unknown"})
    assert not surfaced(choose([invalid, expired], NOW, [event()]))
