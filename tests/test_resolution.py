"""KC step 3: resolving a held conflict — keep_both (ADD) / replace (UPDATE) /
cancel (NOOP), keyed on the held (pending) doc so a doc matching SEVERAL existing docs
is resolved as one group (no stale copy left live). Store ops hit a tmp DB; the commit
enqueue and the chunk-forget are spied so no model/retrieval backend runs.
"""

import pytest

from assistant.ingest import conflicts, documents, resolution


@pytest.fixture
def scene(tmp_path, monkeypatch):
    """A held pending doc that resembles an existing matched doc, + its open conflict."""
    db = tmp_path / "app.db"
    matched, _ = documents.get_or_create("blob-old", "policy-jan.md", db_path=db)
    pending, _ = documents.get_or_create("blob-new", "policy-feb.md", db_path=db)
    documents.set_status(pending.doc_id, "pending_review", db_path=db)
    cand = conflicts.ConflictCandidate(matched.doc_id, 0.99, exact=4, near=0, novel=0)
    conflicts.record(pending.doc_id, cand, 0.98, db_path=db)

    enq: list[tuple[str, bool]] = []
    forgotten: list[str] = []
    monkeypatch.setattr(
        resolution.queue,
        "enqueue",
        lambda doc_id, blob_path, name, *, detect=True: (
            enq.append((doc_id, detect)) or 1
        ),
    )
    monkeypatch.setattr(resolution.blobs.store, "path", lambda key: f"/blobs/{key}")
    monkeypatch.setattr(
        resolution.rag, "forget", lambda source: forgotten.append(source) or 1
    )
    # route resolution's default-path store calls to the tmp DB
    for fn in ("open_for_pending", "resolve_pending"):
        orig = getattr(conflicts, fn)
        monkeypatch.setattr(
            conflicts, fn, lambda *a, _o=orig, **k: _o(*a, db_path=db, **k)
        )
    for fn in ("get", "set_status", "set_blob_key", "delete"):
        orig = getattr(documents, fn)
        monkeypatch.setattr(
            documents, fn, lambda *a, _o=orig, **k: _o(*a, db_path=db, **k)
        )
    return db, matched, pending, enq, forgotten


def _add_second_match(db, pending, *, exact):
    """A second existing doc the same upload also resembles (weaker overlap)."""
    other, _ = documents.get_or_create("blob-other", "policy-dec.md", db_path=db)
    cand = conflicts.ConflictCandidate(other.doc_id, 0.95, exact=exact, near=0, novel=0)
    conflicts.record(pending.doc_id, cand, 0.9, db_path=db)
    return other


def test_keep_both_commits_pending_and_leaves_matches(scene):
    _db, matched, pending, enq, forgotten = scene
    assert resolution.keep_both(pending.doc_id) is True
    assert documents.get(pending.doc_id).status == "active"
    assert enq == [(pending.doc_id, False)]  # commit the pending doc, no detection
    assert forgotten == []  # keep-both never removes anything
    assert documents.get(matched.doc_id) is not None  # matched untouched
    assert conflicts.open_for_pending(pending.doc_id) == []  # group resolved


def test_replace_reversions_matched_and_drops_pending(scene):
    _db, matched, pending, enq, forgotten = scene
    assert resolution.replace(pending.doc_id) is True
    # the matched doc adopts the new blob, under its OWN (stable) doc_id
    assert documents.get(matched.doc_id).blob_key == "blob-new"
    assert enq == [(matched.doc_id, False)]  # re-ingest under matched id, no detection
    assert forgotten == []  # single match -> nothing extra to supersede
    assert documents.get(pending.doc_id) is None  # provisional pending removed
    assert conflicts.open_for_pending(pending.doc_id) == []


def test_replace_supersedes_every_other_matched_doc(scene):
    # the dangerous case: the upload is a newer version of TWO prior copies
    db, matched, pending, enq, forgotten = scene
    other = _add_second_match(db, pending, exact=2)  # weaker overlap than `matched`
    assert resolution.replace(pending.doc_id) is True
    # primary (strongest overlap) is re-versioned in place under its stable id...
    assert documents.get(matched.doc_id).blob_key == "blob-new"
    assert enq == [(matched.doc_id, False)]
    # ...and the weaker copy is superseded outright: chunks forgotten + row dropped
    assert forgotten == [other.doc_id]
    assert documents.get(other.doc_id) is None
    assert documents.get(pending.doc_id) is None
    assert conflicts.open_for_pending(pending.doc_id) == []  # whole group resolved


def test_cancel_discards_pending_and_leaves_matched(scene):
    _db, matched, pending, enq, forgotten = scene
    assert resolution.cancel(pending.doc_id) is True
    assert documents.get(pending.doc_id) is None
    assert documents.get(matched.doc_id).blob_key == "blob-old"  # untouched
    assert enq == []  # nothing committed
    assert forgotten == []
    assert conflicts.open_for_pending(pending.doc_id) == []


def test_actions_are_idempotent_on_a_resolved_group(scene):
    _db, _matched, pending, _enq, _forgotten = scene
    assert resolution.cancel(pending.doc_id) is True
    assert resolution.replace(pending.doc_id) is False  # already resolved
    assert resolution.keep_both(pending.doc_id) is False
