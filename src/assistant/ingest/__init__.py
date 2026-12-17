"""Ingestion subsystem (K0): one contract, async + crash-safe, content-addressed.

`ingest(source)` is the single door. It (1) stores the original bytes in the blob
store, (2) resolves identical content to one document via the registry (whole-file
dedup), and (3) enqueues the chunk/embed/store work for the dedicated worker — then
returns the stable `doc_id` without blocking. Every caller (chat handler, a UI
control, a scheduled job, optionally an agent tool) goes through this one contract.

K0.1 built the async spine; K0.2 adds the blob seam + the documents registry +
stable doc_ids + doc-scoped chunk ids. Still to come: the immediate answer-from-raw-
file path (K0.3) and the swappable model seam (K0.4).
"""

from dataclasses import dataclass
from pathlib import Path

from ..knowledge import rag
from ..storage import APP_DB_PATH
from . import blobs, conflicts, documents, queue, resolution
from .documents import Document
from .lifecycle import publication
from .queue import IngestionTask, get_task, list_tasks, retry
from .worker import process_one, start_worker, stop_worker

MAX_UPLOAD_BYTES = 25 * 1024 * 1024  # 25 MiB: a personal document, not a data dump


@dataclass
class IngestHandle:
    doc_id: str  # the stable document identity
    task_id: int | None  # the ingestion task to poll for progress (None if deduped)
    created: bool  # False => identical content was already known (no new work)


def ingest(
    source: str | Path, *, origin: str = "upload", origin_ref: str = ""
) -> IngestHandle:
    """The one ingestion contract: capture `source`, dedup, and enqueue — without
    blocking. Returns a handle carrying the stable doc_id (+ the task to poll).
    `origin`/`origin_ref` record provenance (an upload by default; a harvested
    conversation passes 'conversation' + its thread id in Step 3.2).

    K0.2 handles files; inline text and images land in later slices."""
    p = Path(source)
    # Cap the upload BEFORE reading it whole into memory: the contract reads all bytes at
    # once, so an unbounded file is an unbounded allocation. The GUI also caps at the server
    # (demo.launch max_file_size); this guards every other caller too.
    size = p.stat().st_size
    if size > MAX_UPLOAD_BYTES:
        raise ValueError(
            f"file is {size / 1_048_576:.1f} MiB, over the "
            f"{MAX_UPLOAD_BYTES // (1024 * 1024)} MiB upload limit"
        )
    return _file(p, p.read_bytes(), origin, origin_ref)


@publication()
def _file(p: Path, data: bytes, origin: str, origin_ref: str) -> IngestHandle:
    blob_key = blobs.store.put(data, ext=p.suffix)
    doc, created = documents.get_or_create(
        blob_key, display_name=p.name, origin=origin, origin_ref=origin_ref
    )

    # Dedup: an in-flight or already-done task for this document means no new work.
    inflight = queue.task_for_doc(doc.doc_id, statuses=("queued", "processing"))
    if inflight is not None:
        return IngestHandle(doc_id=doc.doc_id, task_id=inflight.id, created=created)
    if queue.task_for_doc(doc.doc_id, statuses=("done",)) is not None:
        return IngestHandle(doc_id=doc.doc_id, task_id=None, created=False)

    # New document, or a prior attempt failed -> enqueue the work.
    blob_path = str(blobs.store.path(blob_key))
    task_id = queue.enqueue(doc.doc_id, blob_path, doc.display_name)
    return IngestHandle(doc_id=doc.doc_id, task_id=task_id, created=created)


def ingest_text(
    text: str,
    *,
    display_name: str,
    origin: str,
    origin_ref: str = "",
    detect: bool = True,
    db_path: Path = APP_DB_PATH,
) -> IngestHandle:
    """Ingest an in-memory text body as a document — the 'inline text' slice the file
    front door reserved. Used by the Step 3.2 distiller to file a conversation's
    structured write-up (origin='conversation', origin_ref=thread id). If a document
    already exists for this `origin_ref`, the write-up **supersedes** it: the new blob
    re-versions it under its stable doc_id (old chunks swept on re-ingest, its memory
    pointer stays valid), reusing the Replace path — so a re-harvest never duplicates."""
    with publication(db_path):
        return _text(text, display_name, origin, origin_ref, detect, db_path)


def _text(
    text: str,
    display_name: str,
    origin: str,
    origin_ref: str,
    detect: bool,
    db_path: Path,
) -> IngestHandle:
    blob_key = blobs.store.put(text.encode("utf-8"), ext=".md")
    blob_path = str(blobs.store.path(blob_key))

    prior = (
        documents.for_origin_ref(origin_ref, origin=origin, db_path=db_path)
        if origin_ref
        else None
    )
    if prior is not None:
        documents.set_blob_key(prior.doc_id, blob_key, db_path=db_path)
        task_id = queue.enqueue(
            prior.doc_id, blob_path, prior.display_name, detect=detect, db_path=db_path
        )
        return IngestHandle(doc_id=prior.doc_id, task_id=task_id, created=False)

    doc, created = documents.get_or_create(
        blob_key,
        display_name=display_name,
        origin=origin,
        origin_ref=origin_ref,
        db_path=db_path,
    )
    task_id = queue.enqueue(
        doc.doc_id, blob_path, doc.display_name, detect=detect, db_path=db_path
    )
    return IngestHandle(doc_id=doc.doc_id, task_id=task_id, created=created)


def _blob_key(blob_path: str) -> str:
    """The content key a task's blob path names (``<key>.<ext>``, as
    `blobs.LocalBlobStore` names its files)."""
    return Path(blob_path).name.partition(".")[0]


def erase(doc_id: str, *, db_path: Path = APP_DB_PATH) -> bool:
    """Remove a document whole, leaving no word of it: its passages and their keyword
    and vector index rows (`rag.forget`, overwritten), every task of it (a queued one is
    never read), its row, the memory that points at it alone
    (`memory.store.forget_pointers`), and the stored bytes of each of its versions that
    no other document or task names; then the index's write-ahead log is emptied. What
    goes from the database is overwritten in its file; a write-ahead log the database
    keeps is the caller's to empty (`storage.empty_write_ahead_log`). False when there
    is no such document. A step that fails raises, and the steps after it are not
    taken."""
    with publication(db_path):
        doc = documents.get(doc_id, db_path=db_path, include_erasing=True)
        if doc is None:
            return False
        # Hide the source from readers and workers first. Its registry row and
        # version paths remain available for retry until cleanup has succeeded.
        documents.set_status(doc_id, "erasing", db_path=db_path)
        rag.forget(doc_id)
        rag.checkpoint()
        release_content(doc, db_path=db_path)
        documents.delete(doc_id, db_path=db_path)
        return True


def release_content(doc: Document, *, db_path: Path = APP_DB_PATH) -> None:
    """Release resources of a hidden registry row under publication().
    A conflict resolution can hand its bytes to another document first."""
    from ..memory import store as memory_store  # lazy: avoids an ingest<->memory cycle

    memory_store.forget_pointers(doc.doc_id, path=db_path)
    versions = {doc.blob_key}
    named = {other.blob_key for other in documents.list_documents(db_path=db_path)}
    for task in queue.list_tasks(db_path=db_path):
        keys = versions if task.doc_id == doc.doc_id else named
        keys.add(_blob_key(task.blob_path))
    for key in versions - named:
        blobs.store.delete(key)
    queue.forget_doc(doc.doc_id, db_path=db_path)


__all__ = [
    "Document",
    "IngestHandle",
    "IngestionTask",
    "blobs",
    "conflicts",
    "documents",
    "erase",
    "get_task",
    "ingest",
    "ingest_text",
    "list_tasks",
    "process_one",
    "queue",
    "resolution",
    "retry",
    "start_worker",
    "stop_worker",
]
