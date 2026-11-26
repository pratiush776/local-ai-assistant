"""KC step 3: resolving a held conflict — keep_both (ADD) / replace (UPDATE) /
cancel (NOOP). The store ops hit a tmp DB; the commit enqueue is spied so no model runs.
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
    cid = conflicts.record(pending.doc_id, cand, 0.98, db_path=db)

    enq = []
    monkeypatch.setattr(
        resolution.queue,
        "enqueue",
        lambda doc_id, blob_path, name, *, detect=True: (
            enq.append((doc_id, detect)) or 1
        ),
    )
    monkeypatch.setattr(resolution.blobs.store, "path", lambda key: f"/blobs/{key}")
    # route resolution's default-path store calls to the tmp DB
    for mod_fn in ("get", "resolve"):
        orig = getattr(conflicts, mod_fn)
        monkeypatch.setattr(
            conflicts, mod_fn, lambda *a, _o=orig, **k: _o(*a, db_path=db, **k)
        )
    for mod_fn in ("get", "set_status", "set_blob_key", "delete"):
        orig = getattr(documents, mod_fn)
        monkeypatch.setattr(
            documents, mod_fn, lambda *a, _o=orig, **k: _o(*a, db_path=db, **k)
        )
    return db, matched, pending, cid, enq


def test_keep_both_commits_pending_under_its_own_id(scene):
    _db, matched, pending, cid, enq = scene
    assert resolution.keep_both(cid) is True
    assert documents.get(pending.doc_id).status == "active"
    assert enq == [(pending.doc_id, False)]  # commit the pending doc, no detection
    assert conflicts.get(cid).status == "resolved"
    assert documents.get(matched.doc_id) is not None  # matched untouched


def test_replace_reversions_matched_and_drops_pending(scene):
    _db, matched, pending, cid, enq = scene
    assert resolution.replace(cid) is True
    # the matched doc adopts the new blob, under its OWN (stable) doc_id
    assert documents.get(matched.doc_id).blob_key == "blob-new"
    assert enq == [(matched.doc_id, False)]  # re-ingest under matched id, no detection
    assert documents.get(pending.doc_id) is None  # provisional pending removed
    assert conflicts.get(cid).status == "resolved"


def test_cancel_discards_pending_and_leaves_matched(scene):
    _db, matched, pending, cid, enq = scene
    assert resolution.cancel(cid) is True
    assert documents.get(pending.doc_id) is None
    assert documents.get(matched.doc_id).blob_key == "blob-old"  # untouched
    assert enq == []  # nothing committed
    assert conflicts.get(cid).status == "resolved"


def test_actions_are_idempotent_on_a_resolved_conflict(scene):
    _db, _matched, _pending, cid, _enq = scene
    assert resolution.cancel(cid) is True
    assert resolution.replace(cid) is False  # already resolved
    assert resolution.keep_both(cid) is False
