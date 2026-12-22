"""Step 4: the knowledge-layer router — L2 is the front door, L3 is depth behind it.

Deterministic: the two sources (memory L2, files L3) are stubbed, so nothing touches
a model, the retrieval backend or the memory DB. We assert the router's contract:
  - a self-contained card answers from its essence alone — no L3 search runs;
  - a pointer card is WALKED into a scoped L3 search of only the documents it names;
  - several pointer cards union their scopes into one scoped search;
  - an empty L2 is `lean` (the honest "I don't have that"), never a blind sweep;
  - deep_search is the unscoped brute-force escape hatch.
"""

from datetime import UTC, datetime

import pytest

from assistant.knowledge import evidence, rag
from assistant.memory import store
from assistant.memory.store import MemoryMatch
from assistant.people import store as people

_OBSERVED = datetime(2024, 5, 10, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _no_people(monkeypatch):
    # consult now also consults the People source (fork a); stub it empty so these router
    # tests stay hermetic and assert the memory/document contract alone. A dedicated test
    # below covers people surfacing.
    monkeypatch.setattr(people, "search_notes", lambda *a, **k: [])


def _match(row: int, text: str, distance: float, points_to=None) -> MemoryMatch:
    return MemoryMatch(
        id=row,
        essence=text,
        observed_at=_OBSERVED,
        source_trace_id="t1",
        distance=distance,
        points_to=points_to or [],
    )


def test_self_contained_card_answers_without_touching_L3(monkeypatch):
    # A card with no pointer is the answer itself — the detail store is never searched.
    monkeypatch.setattr(
        store, "rank_memories", lambda q, **_: [_match(5, "allergic to peanuts", 0.1)]
    )
    called = {"files": False}

    def fake_rag_retrieve(q, scope=None):
        called["files"] = True
        return []

    monkeypatch.setattr(rag, "rag_retrieve", fake_rag_retrieve)

    result = evidence.consult("any allergies?")

    assert called["files"] is False  # no L3 search for a self-contained hit
    assert [e.id for e in result.evidence] == ["memory:5"]
    assert result.lean is False
    assert result.followed == ()


def test_pointer_card_is_walked_into_a_scoped_L3_search(monkeypatch):
    # A pointer card names document "doc-14": we follow it and scope L3 to only that doc.
    monkeypatch.setattr(
        store,
        "rank_memories",
        lambda q, **_: [
            _match(9, "catalytic converter was the fault", 0.1, ["doc-14"])
        ],
    )
    seen = {}

    def fake_rag_retrieve(q, scope=None):
        seen["scope"] = scope
        return [("doc-14#c0", "the converter clogged at 90k miles", 0.9)]

    monkeypatch.setattr(rag, "rag_retrieve", fake_rag_retrieve)

    result = evidence.consult("why did the car fail?")

    assert seen["scope"] == {"doc-14"}  # the hard wall carried the pointer's scope
    # essence first (the conclusion), then the scoped chunk (the detail)
    assert [e.id for e in result.evidence] == ["memory:9", "doc-14#c0"]
    assert result.followed == ("doc-14",)
    assert result.lean is False


def test_many_pointer_cards_union_their_scopes(monkeypatch):
    monkeypatch.setattr(
        store,
        "rank_memories",
        lambda q, **_: [
            _match(1, "conclusion A", 0.1, ["doc-1"]),
            _match(2, "conclusion B", 0.1, ["doc-2", "doc-3"]),
        ],
    )
    seen = {}

    def fake_rag_retrieve(q, scope=None):
        seen["scope"] = scope
        return []

    monkeypatch.setattr(rag, "rag_retrieve", fake_rag_retrieve)

    result = evidence.consult("q")

    assert seen["scope"] == {"doc-1", "doc-2", "doc-3"}  # unioned, one scoped search
    assert result.followed == ("doc-1", "doc-2", "doc-3")


def test_empty_L2_is_lean_and_never_sweeps_the_library(monkeypatch):
    monkeypatch.setattr(store, "rank_memories", lambda q, **_: [])
    called = {"files": False}
    monkeypatch.setattr(
        rag,
        "rag_retrieve",
        lambda q, scope=None: called.__setitem__("files", True) or [],
    )

    result = evidence.consult("something we don't know")

    assert result.lean is True
    assert result.evidence == []
    assert called["files"] is False  # a lean L2 does NOT fall through to a blind sweep


def test_people_surface_beside_documents_but_do_not_flip_lean(monkeypatch):
    # fork (a): a document/memory search also surfaces a relevant person. Memory finds
    # nothing here, so `lean` stays True (defined by memory alone — a people hit must not
    # claim the index found the topic), yet the person still shows as evidence.
    monkeypatch.setattr(store, "rank_memories", lambda q, **_: [])
    monkeypatch.setattr(rag, "rag_retrieve", lambda q, scope=None: [])
    monkeypatch.setattr(
        people, "search_notes", lambda *a, **k: [(3, 17, "Restores old boats", 0.5)]
    )
    monkeypatch.setattr(
        people, "display_name", lambda pid: "Dana" if pid == 3 else None
    )

    result = evidence.consult("who restores boats")

    assert [e.source for e in result.evidence] == ["people"]
    (ev,) = result.evidence
    assert ev.id == "person:3:note:17"  # keyed on the note, not the person
    assert ev.text == "Dana (#3): Restores old boats"  # names the person, not a bare id
    assert (
        result.lean is True
    )  # memory found nothing — the honest "I don't have that" holds


def test_deep_search_is_the_unscoped_brute_force(monkeypatch):
    # The escape hatch reads the whole detail store (no scope) AND all of memory.
    seen = {}

    def fake_rag_retrieve(q, scope=None):
        seen["scope"] = scope
        return [("c1", "a passage from anywhere", 0.9)]

    monkeypatch.setattr(rag, "rag_retrieve", fake_rag_retrieve)
    monkeypatch.setattr(
        store, "rank_memories", lambda q, **_: [_match(3, "a remembered fact", 0.1)]
    )

    ev = evidence.deep_search("dig for it")

    assert seen["scope"] is None  # unscoped: the whole library
    assert [(e.source, e.id) for e in ev] == [("files", "c1"), ("memory", "memory:3")]
