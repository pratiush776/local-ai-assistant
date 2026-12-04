"""People — Phase 3, increment 3: the evidence budget.

A person's card costs the model the same whether their profile holds 5 notes or 800: the
card shows a bounded window of the most-recent notes, each capped in length, and summarises
the rest as "+N earlier". The builder's result_cap is the outer belt; this keeps the card
clean and whole-noted well under it.

Deterministic: the embedder is stubbed so hundreds of writes stay fast, a fresh in-memory
database per test.
"""

import numpy as np
import pytest

from assistant.knowledge import rag
from assistant.people import store as people
from assistant.tools import registry, store
from assistant.tools.people import NOTES_SHOWN


@pytest.fixture
def db(monkeypatch):
    # This test is about the card budget, not the vectors — a fast deterministic stub.
    monkeypatch.setattr(rag, "embed", lambda texts, *a, **k: np.zeros((len(texts), 4)))
    with store.temporary_database() as conn:
        yield conn


def run(tool, **args):
    out = registry.run(tool, args)
    return str(out), out.failed


def test_a_card_costs_the_same_whether_a_profile_has_5_notes_or_800(db):
    few = people.create_person("Few")
    for i in range(5):
        people.add_note(few, f"fact number {i}")
    many = people.create_person("Many")
    for i in range(800):
        people.add_note(many, f"fact number {i}")

    card_few = run("find_people", query="Few")[0]
    card_many = run("find_people", query="Many")[0]

    assert len(card_many) < 4000  # bounded to a ceiling independent of note count
    assert f"(+{800 - NOTES_SHOWN} earlier notes" in card_many  # the rest summarised
    assert "earlier notes" not in card_few  # a small profile is shown whole
    assert "fact number 799" in card_many  # the most-recent notes survive
    assert "fact number 0" not in card_many  # the oldest are beyond the window


def test_an_old_fact_on_a_large_profile_is_reachable_by_search(db):
    # The budget bounds the CARD, so an old fact must stay reachable another way: by search,
    # which ranks by relevance so position doesn't matter (the gap the review caught).
    sam = people.create_person("Sam")
    people.add_note(sam, "likes hiking")
    people.add_note(sam, "lives in Boston")
    people.add_note(sam, "allergic to shellfish")  # the answering fact, soon buried
    for i in range(800):
        people.add_note(sam, f"filler fact {i}")

    card = run("find_people", query="Sam")[0]
    assert "shellfish" not in card  # off the recent window on the card...
    assert "earlier notes not shown" in card  # ...and the card points at topic search

    # ...which reaches it — across everyone, scoped to Sam, and via find_people by topic.
    assert any("shellfish" in t for *_, t, _s in people.search_notes("shellfish"))
    scoped = people.search_notes("shellfish", person_id=sam)
    assert [t for _p, _n, t, _s in scoped] == ["allergic to shellfish"]
    assert "Sam" in run("find_people", query="shellfish allergy")[0]


def test_one_oversized_note_cannot_dominate_a_card(db):
    verbose = people.create_person("Verbose")
    people.add_note(verbose, "x" * 5000)  # one enormous paragraph
    card = run("find_people", query="Verbose")[0]
    assert len(card) < 600  # the note is capped, not dumped whole
    assert "…" in card  # and marked as truncated
