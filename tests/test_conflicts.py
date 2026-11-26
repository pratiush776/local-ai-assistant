"""KC step 2: document-conflict detection (embedding tripwire) + the review queue.

Detection is pure numpy over vectors, so these use crafted unit vectors — no model.
"""

import numpy as np

from assistant.ingest import conflicts


def _e(i: int, dim: int = 8) -> np.ndarray:
    v = np.zeros(dim, dtype=np.float32)
    v[i] = 1.0
    return v


# existing document "A": three orthogonal chunk vectors
A = [("docA", "a0", _e(0)), ("docA", "a1", _e(1)), ("docA", "a2", _e(2))]


def test_detect_flags_a_near_duplicate_update():
    # New doc = two identical chunks (e0,e1) + one NEAR chunk (changed value near e2).
    near_e2 = np.array([0, 0, 0.97, 0.24, 0, 0, 0, 0], dtype=np.float32)
    new = np.vstack([_e(0), _e(1), near_e2])
    found = conflicts.detect(new, "docNEW", A)
    assert len(found) == 1
    c = found[0]
    assert c.matched_doc_id == "docA"
    assert c.exact == 2  # e0, e1 identical
    assert c.near == 1  # the changed chunk — the dangerous case
    assert c.novel == 0
    assert c.centroid_sim > 0.9


def test_detect_ignores_an_unrelated_document():
    new = np.vstack([_e(4), _e(5), _e(6)])  # orthogonal to A
    assert conflicts.detect(new, "docNEW", A) == []


def test_detect_excludes_the_doc_from_itself():
    # On a retry, existing may already contain the new doc's own chunks — never self-match.
    same = [("docNEW", "x", _e(0)), ("docNEW", "y", _e(1))]
    assert conflicts.detect(np.vstack([_e(0), _e(1)]), "docNEW", same) == []


def test_detect_empty_corpus_is_no_conflict():
    assert conflicts.detect(np.vstack([_e(0)]), "docNEW", []) == []


# ---- the review queue ----
def test_conflict_queue_roundtrip(tmp_path):
    db = tmp_path / "app.db"
    cand = conflicts.ConflictCandidate("docA", 0.97, exact=2, near=1, novel=0)
    cid = conflicts.record("docNEW", cand, title_sim=0.95, db_path=db)

    openc = conflicts.list_open(db_path=db)
    assert len(openc) == 1
    c = openc[0]
    assert (c.pending_doc_id, c.matched_doc_id) == ("docNEW", "docA")
    assert (c.exact, c.near, c.novel) == (2, 1, 0)
    assert c.title_sim == 0.95
    assert conflicts.get(cid, db_path=db).status == "open"

    assert conflicts.resolve(cid, db_path=db) is True
    assert conflicts.list_open(db_path=db) == []
    assert conflicts.resolve(cid, db_path=db) is False  # can't resolve twice


def test_group_helpers_handle_a_doc_matching_several(tmp_path):
    # one held upload trips against TWO existing docs (prior copies / shared template)
    db = tmp_path / "app.db"
    conflicts.record(
        "docNEW",
        conflicts.ConflictCandidate("docA", 0.9, exact=1, near=1, novel=0),
        title_sim=0.8,
        db_path=db,
    )
    conflicts.record(
        "docNEW",
        conflicts.ConflictCandidate("docB", 0.95, exact=4, near=0, novel=0),
        title_sim=0.9,
        db_path=db,
    )
    # the panel sees the held doc ONCE, not once per match
    assert conflicts.open_pending_ids(db_path=db) == ["docNEW"]
    group = conflicts.open_for_pending("docNEW", db_path=db)
    assert [c.matched_doc_id for c in group] == [
        "docB",
        "docA",
    ]  # strongest overlap first
    # resolving the group closes both in one shot
    assert conflicts.resolve_pending("docNEW", db_path=db) == 2
    assert conflicts.open_for_pending("docNEW", db_path=db) == []
    assert conflicts.open_pending_ids(db_path=db) == []
