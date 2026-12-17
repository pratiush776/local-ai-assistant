"""The dedicated ingestion worker (K0.1).

A background worker whose whole job is to drain the ingestion queue — decoupled from
the C8 timed-job scheduler (APScheduler is for cron-like jobs, not work-queue
draining). One in-process thread today, but it coordinates ONLY through the durable
queue + the DBs, so it can later become a separate process or N replicas with no
rewrite (the parallel-agents / cloud path).

Because ingestion is off the critical path, the worker optimises for *accuracy, not
latency*: the immediate chat answer absorbs the wait; the worker takes its time.
"""

import logging
import threading
from contextlib import ExitStack
from pathlib import Path

import numpy as np

from ..agent import security
from ..knowledge import rag
from ..models import gateway
from . import conflicts, contextual, dating, documents, queue, titling
from .lifecycle import publication

log = logging.getLogger(__name__)


def _title_similarity(a: str, b: str) -> float | None:
    """Cosine between two document titles (the verify signal); None if either is blank."""
    if not a or not b:
        return None
    va, vb = rag.embed([a, b], "search_document", lane="background")
    va, vb = va / np.linalg.norm(va), vb / np.linalg.norm(vb)
    return float(va @ vb)


_POLL_SECONDS = 1.0  # idle sleep between queue checks


def process_one(task: queue.IngestionTask) -> None:
    """Ingest one claimed task, reporting progress and surfacing any failure.

    A failure marks the task 'failed' (with the error) rather than raising — one bad
    file must never kill the worker thread. A task whose model call gave the model to a
    person's call (`gateway.Preempted`) is no failure: it is given back to the queue as
    if it had not been claimed (`queue.release`), with nothing of it written."""

    def on_progress(stage: str, done: int, total: int) -> None:
        queue.update_progress(task.id, stage, done, total)

    facets: dict[str, str] = {"title": ""}

    def contextualize(passages: list[str]) -> list[str]:
        # After chunk, before embed: derive the doc-level facets (title + primary date)
        # from the full text, and hand the TITLE back as each passage's context label so
        # it rides into the embedding + keyword index (K2). Set for every task (incl.
        # detect=False commits) so a re-versioned doc re-derives its facets from the new
        # content. Title is stashed in `facets` for the conflict step below to reuse.
        # Both model calls are made before either facet is written, so a call that
        # gives the model to a person's call leaves the document as it was.
        doc_text = "\n\n".join(passages)
        title = titling.make_title(doc_text)
        content_date = dating.extract_date(doc_text)
        facets["title"] = title
        facets["date"] = content_date
        return contextual.labels_for(passages, title=title)

    def on_prepared(prepared) -> bool:
        # Between embed and store: detect conflicts. A flagged upload is HELD (return
        # False -> nothing stored, doc -> pending_review), so a stale version can never
        # go live behind the user's back.
        title = facets["title"]
        matches = []
        if task.detect:
            candidates = conflicts.detect(
                prepared.vecs, task.doc_id, rag.iter_vectors()
            )
            for cand in candidates:
                matched = documents.get(cand.matched_doc_id)
                if matched is not None:
                    matches.append((cand, _title_similarity(title, matched.title)))

        # Erasing during the expensive part is allowed. Acquire only now and
        # stay locked through the backend's actual commit, even on an exception.
        publishing.enter_context(publication())
        doc = documents.get(task.doc_id)
        if doc is None or doc.blob_key != Path(task.blob_path).name.partition(".")[0]:
            return False
        documents.set_title(task.doc_id, title)
        documents.set_content_date(task.doc_id, facets["date"])
        matches = [
            (c, sim)
            for c, sim in matches
            if (other := documents.get(c.matched_doc_id)) is not None
            and (other.origin, other.origin_ref) == (doc.origin, doc.origin_ref)
        ]
        if not matches:
            return True
        for cand, title_sim in matches:
            conflicts.record(task.doc_id, cand, title_sim)
        documents.set_status(task.doc_id, "pending_review")
        top = matches[0][0]
        log.info(
            "held %s for review: resembles %d doc(s); top %s "
            "(exact=%d near=%d centroid=%.3f)",
            task.doc_id,
            len(matches),
            top.matched_doc_id,
            top.exact,
            top.near,
            top.centroid_sim,
        )
        return False  # HOLD

    try:
        # Read the bytes from the content-addressed blob; label chunks with the stable
        # doc_id (so chunk ids are doc-scoped and the display name stays renamable).
        with ExitStack() as publishing:
            result = rag.ingest(
                task.blob_path,
                source_label=task.doc_id,
                on_progress=on_progress,
                on_prepared=on_prepared,
                contextualize=contextualize,
                # C9 write-side hardening: neutralise injection scaffolding in every chunk
                # before it becomes retrievable knowledge. The original bytes stay in the blob.
                sanitize=security.sanitize_ingested,
            )
        queue.mark_done(task.id, result)
        log.info("ingested task %s (%s): %s", task.id, task.display_name, result)
        if not result.get("held"):
            _index_in_memory(task.doc_id)
    except gateway.Preempted:
        queue.release(task.id)
        log.info(
            "ingestion task %s (%s) gave the model to a person; queued again",
            task.id,
            task.display_name,
        )
    except Exception as e:
        queue.mark_failed(task.id, f"{type(e).__name__}: {e}")
        log.exception("ingestion task %s (%s) failed", task.id, task.display_name)


def _index_in_memory(doc_id: str) -> None:
    """After a document goes live, index it in memory as an L2 pointer (essence=title,
    scope={doc_id}). A held (pending_review) doc isn't live yet, so it gets no pointer.
    Lazy import avoids an ingest<->memory cycle; a failure here never fails the ingest."""
    try:
        from ..memory import store as memory_store

        doc = documents.get(doc_id)
        if doc is None or doc.status == "pending_review":
            return
        memory_store.index_document(
            doc_id, doc.title, date=doc.content_date or None, expected_blob=doc.blob_key
        )
    except Exception:
        log.exception("indexing document %s in memory failed", doc_id)


class IngestionWorker:
    """A single background thread that claims and processes queued tasks. It claims
    none while a person's call has the model (`gateway.wanted`): a task started then
    would only give the model back at its first model call."""

    def __init__(self, poll_seconds: float = _POLL_SECONDS) -> None:
        self._poll = poll_seconds
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def _run(self) -> None:
        while not self._stop.is_set():
            if gateway.wanted():
                self._stop.wait(self._poll)  # the model is a person's: claim later
                continue
            task = queue.claim_next()
            if task is None:
                self._stop.wait(self._poll)  # idle: sleep, but wake early on stop
                continue
            process_one(task)

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        # A fresh process has no live 'processing' work, so any such row is a claim a crash
        # orphaned — requeue it before draining so a stuck upload recovers on restart.
        reclaimed = queue.reclaim_orphaned()
        if reclaimed:
            log.info("reclaimed %d orphaned ingestion claim(s) on start", reclaimed)
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run, name="ingestion-worker", daemon=True
        )
        self._thread.start()
        log.info("ingestion worker started")

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout)
        log.info("ingestion worker stopped")


# One process-wide worker the app starts in main() and stops at exit.
_worker = IngestionWorker()


def start_worker() -> None:
    _worker.start()


def stop_worker() -> None:
    _worker.stop()
