"""Step 2 — the unified knowledge shape (essence · date · points_to?).

Hermetic: a temp app DB and a fake embedder (no model server). Proves a memory entry can be
self-contained or a pointer, that a pointer's scope is surfaced on recall and carried
onto Evidence, that scopes merge rather than replace, and that a pre-Step-2 DB migrates
in place (text -> essence, date backfilled, points_to added).
"""

import sqlite3
from contextlib import closing
from datetime import UTC, datetime

import numpy as np
import pytest
import sqlite_vec

from assistant.knowledge import evidence
from assistant.memory import store
from assistant.memory.store import MemoryMatch

OBSERVED = datetime(2026, 11, 27, tzinfo=UTC)
DIM = 768


@pytest.fixture
def db(tmp_path, monkeypatch):
    vec = np.ones(DIM, dtype="float32")
    monkeypatch.setattr(
        store, "embed", lambda texts, prefix, **_: np.array([vec for _ in texts])
    )
    return tmp_path / "app.db"


def test_self_contained_entry_has_no_pointer(db):
    rid = store.add_entry(
        "The user owns a 2019 Civic",
        observed_at=OBSERVED,
        source_trace_id="t1",
        path=db,
    )
    (rec,) = store.list_memories(path=db)
    assert rec.id == rid
    assert rec.essence == "The user owns a 2019 Civic"
    assert rec.points_to == []  # self-contained — no detail below
    assert rec.date is not None  # defaulted to the observed date


def test_unindexed_notes_are_visible_but_cannot_displace_real_matches(db, monkeypatch):
    zero = sqlite_vec.serialize_float32([0.0] * DIM)
    vector = sqlite_vec.serialize_float32([1.0] * DIM)
    for index in range(store.MATCH_LIMIT + 1):
        store._save(db, f"Note {index}", zero, OBSERVED, "unindexed", None)
    assert len(store.list_memories(path=db)) == store.MATCH_LIMIT + 1
    with monkeypatch.context() as patch:
        patch.setattr(store, "embed", lambda *_: pytest.fail("No indexed notes"))
        assert store.recall("my notes", path=db) == []
    assert store._shortlist(db, vector) == []

    indexed = store.add_entry(
        "Bring the key", observed_at=OBSERVED, source_trace_id="chat", path=db
    )
    assert store.recall("key", path=db) == ["Bring the key"]
    assert [row.id for row in store._shortlist(db, vector)] == [indexed]


def test_pointer_entry_carries_its_scope_through_recall(db):
    store.add_entry(
        "Insurance — Aetna Gold PPO policy",
        points_to={"docA", "docB"},
        date="2026-11-01",
        observed_at=OBSERVED,
        source_trace_id="t1",
        path=db,
    )
    (rec,) = store.list_memories(path=db)
    assert set(rec.points_to) == {"docA", "docB"}
    assert rec.date == "2026-11-01"  # a pointer can take the document's date
    # recall surfaces the same stable scope
    (match,) = store.rank_memories("insurance", path=db)
    assert set(match.points_to) == {"docA", "docB"}


def test_scopes_merge_not_replace(db):
    rid = store.add_entry(
        "Insurance docs",
        points_to={"docA"},
        observed_at=OBSERVED,
        source_trace_id="t1",
        path=db,
    )
    assert store.extend_points_to(rid, {"docB", "docA"}, path=db) is True
    (rec,) = store.list_memories(path=db)
    assert set(rec.points_to) == {"docA", "docB"}  # union, docA not duplicated
    assert store.extend_points_to(9999, {"x"}, path=db) is False  # no such row


def test_extending_a_self_contained_entry_makes_it_a_pointer(db):
    rid = store.add_entry(
        "Conclusion: the catalytic converter is failing",
        observed_at=OBSERVED,
        source_trace_id="t1",
        path=db,
    )
    assert store.list_memories(path=db)[0].points_to == []
    store.extend_points_to(rid, {"carDoc"}, path=db)  # reasoning now lives in carDoc
    assert store.list_memories(path=db)[0].points_to == ["carDoc"]


def test_duplicate_essence_is_ignored(db):
    first = store.add_entry(
        "same fact", observed_at=OBSERVED, source_trace_id="t1", path=db
    )
    again = store.add_entry(
        "same fact", observed_at=OBSERVED, source_trace_id="t2", path=db
    )
    assert first is not None and again is None  # the unique-essence backstop holds
    assert len(store.list_memories(path=db)) == 1


def test_index_document_writes_a_pointer_to_it(db):
    # the shared 'a document is filed -> memory indexes it' step (pointer-on-ingest)
    rid = store.index_document(
        "doc_abc", "Aetna Gold PPO policy", date="2026-11-01", path=db
    )
    (rec,) = store.list_memories(path=db)
    assert rec.id == rid
    assert rec.essence == "Aetna Gold PPO policy"  # the document's title is the essence
    assert rec.points_to == ["doc_abc"]  # pointer at the stable document id
    assert rec.date == "2026-11-01"
    # a document with no derived title yet is simply not indexed
    assert store.index_document("doc_blank", "   ", path=db) is None
    assert len(store.list_memories(path=db)) == 1


def test_evidence_carries_a_memory_pointers_scope(monkeypatch):
    monkeypatch.setattr(
        store,
        "rank_memories",
        lambda q, **_: [
            MemoryMatch(
                id=5,
                essence="Insurance — Aetna",
                observed_at=OBSERVED,
                source_trace_id="t1",
                distance=0.1,
                points_to=["docA", "docB"],
            )
        ],
    )
    (ev,) = evidence.retrieve("insurance", source="memory")
    assert ev.text == "Insurance — Aetna"
    assert ev.points_to == ("docA", "docB")  # the read surface carries the scope


def test_migration_from_pre_step2_schema(tmp_path):
    path = tmp_path / "app.db"
    # a pre-Step-2 memories table: a `text` column, no date / points_to
    with closing(sqlite3.connect(path)) as cx:
        cx.enable_load_extension(True)
        sqlite_vec.load(cx)
        cx.enable_load_extension(False)
        cx.execute(
            "CREATE TABLE memories (id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "text TEXT NOT NULL UNIQUE, embedding BLOB NOT NULL, created_at TEXT "
            "NOT NULL, updated_at TEXT NOT NULL, observed_at TEXT NOT NULL, "
            "source_trace_id TEXT NOT NULL)"
        )
        cx.execute(
            "INSERT INTO memories (text, embedding, created_at, updated_at, "
            "observed_at, source_trace_id) VALUES (?,?,?,?,?,?)",
            (
                "legacy fact",
                sqlite_vec.serialize_float32([0.0] * DIM),
                "c",
                "u",
                "2025-01-01T00:00:00+00:00",
                "t0",
            ),
        )
        cx.commit()

    # opening through the store runs the additive migration in place
    (rec,) = store.list_memories(path=path)
    assert rec.essence == "legacy fact"  # text -> essence
    assert rec.points_to == []  # new column, self-contained
    assert rec.date == "2025-01-01T00:00:00+00:00"  # backfilled from observed_at
