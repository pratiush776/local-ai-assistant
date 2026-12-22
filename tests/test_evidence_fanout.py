"""C2: memory is the second fuzzy source behind the one retrieval layer.

Deterministic — the two sources are stubbed, so nothing touches a model, the retrieval
backend or the memory DB. We assert the layer's contract: memory maps to uniform
Evidence (ids namespaced `memory:<row>`), each source keeps its own kept-policy, and
retrieve_all fans out so the caller never picks a source.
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
    # People is the third fuzzy source now; stub it empty so the files+memory contract tests
    # below stay hermetic. The people source has its own test.
    monkeypatch.setattr(people, "search_notes", lambda *a, **k: [])


def _match(row: int, text: str, distance: float) -> MemoryMatch:
    return MemoryMatch(
        id=row,
        essence=text,
        observed_at=_OBSERVED,
        source_trace_id="t1",
        distance=distance,
    )


def test_memory_source_maps_to_namespaced_evidence(monkeypatch):
    monkeypatch.setattr(
        store,
        "rank_memories",
        lambda q, **_: [_match(12, "The user's copay is $35", 0.20)],
    )
    ev = evidence.retrieve("copay", source="memory")

    assert len(ev) == 1
    (fact,) = ev
    assert fact.source == "memory"
    assert fact.id == "memory:12"  # row id kept in the id, for trace / update / delete
    assert fact.text == "The user's copay is $35"  # the user-facing citation text
    assert fact.id.split(":", 1)[1] == "12"  # recoverable back to the row


def test_memory_keeps_only_within_recall_distance(monkeypatch):
    # one inside the cutoff, one beyond it — memory's own kept-policy must drop the far one.
    near, far = 0.10, store.RECALL_MAX_DISTANCE + 0.10
    monkeypatch.setattr(
        store,
        "rank_memories",
        lambda q, **_: [_match(1, "near", near), _match(2, "far", far)],
    )
    ids = [e.id for e in evidence.retrieve("q", source="memory")]
    assert ids == ["memory:1"]


def test_retrieve_all_fans_out_files_then_memory(monkeypatch):
    # files source (real rag.kept gate; scores above RERANK_THRESHOLD are kept)
    monkeypatch.setattr(
        rag, "rag_retrieve", lambda q, scope=None: [("c1", "a file passage", 0.9)]
    )
    monkeypatch.setattr(
        store, "rank_memories", lambda q, **_: [_match(7, "a remembered fact", 0.15)]
    )

    ev = evidence.retrieve_all("q")

    assert [(e.source, e.id) for e in ev] == [
        ("files", "c1"),  # files first…
        ("memory", "memory:7"),  # …then memory, each tagged by source
    ]


def test_scope_reaches_the_files_source_but_not_memory(monkeypatch):
    # K3: a scope narrows the files search; memory (the routing layer) ignores it.
    seen: dict[str, object] = {}

    def fake_rag_retrieve(q, scope=None):
        seen["scope"] = scope
        return [("c1", "a file passage", 0.9)]

    monkeypatch.setattr(rag, "rag_retrieve", fake_rag_retrieve)
    memory_calls: list[str] = []
    monkeypatch.setattr(
        store,
        "rank_memories",
        lambda q, **_: memory_calls.append(q) or [_match(7, "fact", 0.15)],
    )

    scope = {"docA", "docB"}
    ev = evidence.retrieve_all("q", scope=scope)

    assert seen["scope"] == scope  # the files search was handed the scope
    assert memory_calls == ["q"]  # memory still ran, by query alone (no scope arg)
    assert [e.source for e in ev] == ["files", "memory"]


def test_people_source_maps_to_named_note_keyed_evidence(monkeypatch):
    # The people fuzzy source: each hit is one NOTE (id keyed on the note), the text NAMES
    # the person, and it is tagged source="people" — trusted own data beside documents.
    monkeypatch.setattr(
        people, "search_notes", lambda q, **_: [(3, 17, "Restores old boats", 0.5)]
    )
    monkeypatch.setattr(
        people, "display_name", lambda pid: "Dana" if pid == 3 else None
    )

    (hit,) = evidence.retrieve("boats", source="people")
    assert hit.source == "people"
    assert hit.id == "person:3:note:17"  # keyed on the note (two notes stay distinct)
    assert hit.text == "Dana (#3): Restores old boats"  # names the person

    # and retrieve_all fans it out beside files and memory, in registry order.
    monkeypatch.setattr(rag, "rag_retrieve", lambda q, scope=None: [("c1", "f", 0.9)])
    monkeypatch.setattr(
        store, "rank_memories", lambda q, **_: [_match(7, "a fact", 0.15)]
    )
    assert [e.source for e in evidence.retrieve_all("q")] == [
        "files",
        "memory",
        "people",
    ]


def test_unknown_source_is_an_explicit_error():
    try:
        evidence.retrieve("q", source="web")
    except ValueError as exc:
        assert "web" in str(exc)
    else:  # pragma: no cover
        raise AssertionError(
            "an unwired source must raise, not silently return nothing"
        )
