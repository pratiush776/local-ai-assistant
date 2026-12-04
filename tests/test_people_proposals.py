"""People — Phase 5 inc 1: the harvest-consent ledger.

Every assistant-initiated person write is bound to a durable row keyed on the SOURCE
thread + the subject's name + the verbatim evidence quote — never the model's essence
(reworded between harvests) and never the resolved person id (gone after a delete). The
three cases the key must survive, from the advisor's review: a reworded re-harvest, a
deleted person re-harvested, and one sentence naming two people. Deterministic; a fresh
in-memory database per test, the embedder stubbed so note writes stay fast.
"""

import numpy as np
import pytest

from assistant.knowledge import rag
from assistant.people import store as people
from assistant.tools import store


@pytest.fixture
def db(monkeypatch):
    monkeypatch.setattr(rag, "embed", lambda texts, *a, **k: np.zeros((len(texts), 4)))
    with store.temporary_database() as conn:
        yield conn


# ---------- the key ----------


def test_key_folds_source_subject_evidence_and_ignores_wording_and_id():
    # The same whatever the fact is WORDED like (essence is not in the key) and whoever it
    # resolves to (no person id in the key); only source + subject + evidence set it, each
    # whitespace-folded and the subject case-folded.
    k = people.proposal_key("thread:1", "we hired Sam as our dentist", subject="Sam")
    assert k == people.proposal_key(
        " thread:1 ", "we  hired   Sam as our dentist", subject=" sam "
    )
    assert k != people.proposal_key(
        "thread:1", "we hired Sam as our dentist", subject="Mark"
    )
    assert k != people.proposal_key(
        "thread:2", "we hired Sam as our dentist", subject="Sam"
    )


# ---------- idempotent record ----------


def test_record_is_idempotent_a_replay_does_not_act(db):
    first = people.record_proposal(
        source="thread:1", evidence="E", kind="note", subject="Sam"
    )
    assert first["new"] is True and first["state"] == "pending"
    again = people.record_proposal(
        source="thread:1", evidence="E", kind="note", subject="Sam"
    )
    assert again["new"] is False  # the caller does NOT act on a replay
    assert again["id"] == first["id"] and again["state"] == "pending"


def test_a_reworded_reharvest_lands_on_the_same_row(db):
    # Same source + subject + verbatim quote; the essence (the note wording) differs. The
    # reworded re-harvest must neither re-ask nor dupe.
    a = people.record_proposal(
        source="t:1",
        evidence="Sam does my teeth",
        kind="note",
        subject="Sam",
        payload={"note": "Sam is my dentist"},
    )
    b = people.record_proposal(
        source="t:1",
        evidence="Sam does my teeth",
        kind="note",
        subject="Sam",
        payload={"note": "my dentist is Sam"},
    )
    assert a["new"] is True and b["new"] is False
    assert a["id"] == b["id"]


def test_two_people_in_one_sentence_are_two_rows(db):
    # One evidence sentence, two subjects -> two distinct keys, both recorded (dropping
    # one would silently lose a real fact).
    sentence = "Sam is my dentist and Mark is my lawyer"
    a = people.record_proposal(
        source="t:1", evidence=sentence, kind="note", subject="Sam"
    )
    b = people.record_proposal(
        source="t:1", evidence=sentence, kind="note", subject="Mark"
    )
    assert a["new"] is True and b["new"] is True
    assert a["id"] != b["id"]


# ---------- the deleted-person tombstone ----------


def test_a_deleted_persons_fact_is_not_re_offered_on_reharvest(db):
    pid = people.create_person("Sam")
    rec = people.record_proposal(
        source="t:1",
        evidence="Sam does my teeth",
        kind="note",
        subject="Sam",
        person_id=pid,
    )
    assert rec["new"] is True

    people.delete_person(pid)  # voids the pending ask bound to Sam
    assert people.proposal_state(rec["id"])["state"] == "void"

    # Re-harvest the same thread: same source + subject + verbatim quote, but Sam — and
    # Sam's id — are gone, so the fact resolves to nobody. The key still finds its
    # tombstone (the id was never in the key), so nothing is re-offered.
    again = people.record_proposal(
        source="t:1",
        evidence="Sam does my teeth",
        kind="note",
        subject="Sam",
        person_id=None,
    )
    assert again["new"] is False


# ---------- resolve / void ----------


def test_resolve_moves_only_a_pending_row(db):
    rec = people.record_proposal(source="t:1", evidence="E", kind="note", subject="Sam")
    assert people.resolve_proposal(rec["id"], state="declined") is True
    assert people.proposal_state(rec["id"])["state"] == "declined"
    # A decided row is immutable here, so a late or repeated decision is a no-op.
    assert people.resolve_proposal(rec["id"], state="accepted") is False
    assert people.proposal_state(rec["id"])["state"] == "declined"


def test_void_tombstones_pending_but_spares_decided(db):
    pid = people.create_person("Sam")
    pend = people.record_proposal(
        source="t:1", evidence="E1", kind="note", subject="Sam", person_id=pid
    )
    silent = people.record_proposal(
        source="t:2",
        evidence="E2",
        kind="note",
        subject="Sam",
        person_id=pid,
        state="accepted",
    )
    assert people.void_proposals_for(pid) == 1  # only the pending one moved
    assert people.proposal_state(pend["id"])["state"] == "void"
    # A silent write's accepted row stays — it already blocks a replay by its key.
    assert people.proposal_state(silent["id"])["state"] == "accepted"


def test_delete_person_voids_the_pending_ask(db):
    pid = people.create_person("Sam")
    rec = people.record_proposal(
        source="t:1", evidence="E", kind="note", subject="Sam", person_id=pid
    )
    people.delete_person(pid)
    assert people.proposal_state(rec["id"])["state"] == "void"


# ---------- listing + transaction enlistment ----------


def test_proposals_filter_by_state_and_person(db):
    a = people.create_person("A")
    b = people.create_person("B")
    people.record_proposal(
        source="t:1",
        evidence="E1",
        kind="note",
        subject="A",
        person_id=a,
        state="accepted",
    )
    people.record_proposal(
        source="t:2", evidence="E2", kind="note", subject="B", person_id=b
    )
    assert len(people.proposals(state="accepted")) == 1
    assert len(people.proposals(person_id=b)) == 1
    assert len(people.proposals()) == 2


def test_record_enlists_in_a_caller_transaction(db):
    # The silent path writes the ledger row and the note on one connection so a crash can
    # leave neither; passing `conn` threads the write through it, visible at once.
    rec = people.record_proposal(
        source="t:1", evidence="E", kind="note", subject="Sam", conn=db
    )
    assert rec["new"] is True
    assert people.proposal_state(rec["id"])["state"] == "pending"
