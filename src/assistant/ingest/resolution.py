"""Resolving a held document conflict (KC step 3) — the human's three terminal
choices, mapping onto memory's ADD / UPDATE / NOOP. A held upload can resemble several
existing docs at once (prior versions / shared template), so each choice acts on the
whole GROUP of a pending doc's open conflicts — never one pair in isolation, or a Replace
could leave a stale sibling live (the very hazard this pass closes):

  keep_both  (ADD)    the held upload is a distinct sibling -> commit it under its own
                      doc_id; every matched doc stays. (Works because chunk ids are
                      doc-scoped.)
  replace    (UPDATE) it's the current version -> re-ingest the new blob under the
                      PRIMARY (strongest) matched doc's doc_id (its old chunks are swept,
                      memory pointers stay valid); every OTHER matched doc is an older
                      copy the upload supersedes, so it is forgotten outright; the
                      provisional pending doc is dropped.
  cancel     (NOOP)   discard the held upload; the existing docs are untouched.

Each action finalises the group's conflicts and enqueues the (detection-skipped) commit
on the dedicated worker, so the UI never blocks. Re-ingest reads the stored blob — the
user is never asked for the file again.
"""

from ..knowledge import rag
from ..storage import APP_DB_PATH, empty_write_ahead_log
from . import blobs, conflicts, documents, queue
from .lifecycle import publication


def _blob_path(doc: documents.Document) -> str:
    return str(blobs.store.path(doc.blob_key))


def _remove(doc_id: str) -> None:
    from . import release_content

    doc = documents.get(doc_id)
    if doc is not None:
        documents.set_status(doc_id, "erasing")
        release_content(doc)
        documents.delete(doc_id)


@publication()
def keep_both(pending_doc_id: str) -> bool:
    """The held upload is a legitimate distinct document — commit it as-is, leaving every
    doc it resembled in place."""
    if not conflicts.open_for_pending(pending_doc_id):
        return False  # nothing open -> already resolved
    pend = documents.get(pending_doc_id)
    if pend is not None:
        documents.set_status(pend.doc_id, "active")
        queue.enqueue(pend.doc_id, _blob_path(pend), pend.display_name, detect=False)
    conflicts.resolve_pending(pending_doc_id)
    return True


@publication()
def replace(pending_doc_id: str) -> bool:
    """The held upload is the current version — re-version the primary matched doc under
    its stable doc_id with the new content, supersede every other copy it matched, and
    discard the provisional pending doc."""
    group = conflicts.open_for_pending(pending_doc_id)  # strongest overlap first
    if not group:
        return False
    pend = documents.get(pending_doc_id)
    if pend is None:
        conflicts.resolve_pending(pending_doc_id)
        return True
    # An older review group could include chat write-ups. A replacement
    # cannot adopt another source's identity or supersede independent copies.
    matches = [
        doc
        for pair in group
        if (doc := documents.get(pair.matched_doc_id)) is not None
        and (doc.origin, doc.origin_ref) == (pend.origin, pend.origin_ref)
    ]
    if not matches:
        return keep_both(pending_doc_id)
    primary = matches[0]
    # the primary matched doc adopts the new blob (its old chunks get swept on re-ingest,
    # because the stale-sweep keys on the matched doc_id -> identity + pointers survive)
    documents.set_blob_key(primary.doc_id, pend.blob_key)
    queue.enqueue(primary.doc_id, _blob_path(pend), primary.display_name, detect=False)
    # every other flagged doc is an older copy the new upload supersedes -> remove it
    # outright (chunks forgotten, registry row dropped) so no stale version stays live
    for other in matches[1:]:
        rag.forget(other.doc_id)
        _remove(other.doc_id)
    _remove(pend.doc_id)  # the provisional upload is redundant now
    conflicts.resolve_pending(pending_doc_id)
    if len(matches) > 1:
        rag.checkpoint()
    empty_write_ahead_log(APP_DB_PATH)
    return True


@publication()
def cancel(pending_doc_id: str) -> bool:
    """Discard the held upload; every existing document is left exactly as it was."""
    if not conflicts.open_for_pending(pending_doc_id):
        return False
    _remove(pending_doc_id)
    conflicts.resolve_pending(pending_doc_id)
    empty_write_ahead_log(APP_DB_PATH)
    return True
