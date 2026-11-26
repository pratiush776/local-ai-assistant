"""Resolving a held document conflict (KC step 3) — the human's three terminal
choices, mapping onto memory's ADD / UPDATE / NOOP:

  keep_both  (ADD)   the held upload is a distinct sibling -> commit it under its own
                     doc_id; both live. (Works because chunk ids are doc-scoped.)
  replace    (UPDATE) it's a new version -> re-ingest the new blob under the MATCHED
                     doc's doc_id (its old chunks are swept, memory pointers stay valid);
                     drop the provisional pending doc.
  cancel     (NOOP)  discard the held upload; the existing doc is untouched.

Each action finalises the conflict and enqueues the (detection-skipped) commit on the
dedicated worker, so the UI never blocks. Re-ingest reads the stored blob — the user is
never asked for the file again.
"""

from . import blobs, conflicts, documents, queue


def _blob_path(doc: documents.Document) -> str:
    return str(blobs.store.path(doc.blob_key))


def keep_both(conflict_id: int) -> bool:
    """The held upload is a legitimate distinct document — commit it as-is."""
    c = conflicts.get(conflict_id)
    if c is None or c.status != "open":
        return False
    pend = documents.get(c.pending_doc_id)
    if pend is None:
        return conflicts.resolve(conflict_id)
    documents.set_status(pend.doc_id, "active")
    queue.enqueue(pend.doc_id, _blob_path(pend), pend.display_name, detect=False)
    return conflicts.resolve(conflict_id)


def replace(conflict_id: int) -> bool:
    """The held upload is a new version — re-version the matched doc under its own
    doc_id with the new content, and discard the provisional pending doc."""
    c = conflicts.get(conflict_id)
    if c is None or c.status != "open":
        return False
    pend = documents.get(c.pending_doc_id)
    matched = documents.get(c.matched_doc_id)
    if pend is None or matched is None:
        return conflicts.resolve(conflict_id)
    # the matched document adopts the new blob (its old chunks get swept on re-ingest,
    # because the stale-sweep keys on the matched doc_id)
    documents.set_blob_key(matched.doc_id, pend.blob_key)
    queue.enqueue(matched.doc_id, _blob_path(pend), matched.display_name, detect=False)
    documents.delete(pend.doc_id)  # the provisional upload is redundant now
    return conflicts.resolve(conflict_id)


def cancel(conflict_id: int) -> bool:
    """Discard the held upload; the existing document is left exactly as it was."""
    c = conflicts.get(conflict_id)
    if c is None or c.status != "open":
        return False
    documents.delete(c.pending_doc_id)
    return conflicts.resolve(conflict_id)
