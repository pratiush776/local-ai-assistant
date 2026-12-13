"""K0.1/K0.2: the ingestion work queue — claim/lease, lifecycle, surfaced errors —
and the worker that drains it crash-safely.

Queue tests hit a real tmp SQLite DB (no model). Worker tests spy the queue + fake
`rag.ingest`, so the control flow is checked without Docling/Ollama.
"""

import logging
import threading
from types import SimpleNamespace

import pytest

from assistant import ingest as ingest_pkg
from assistant.ingest import queue, worker
from assistant.ingest.worker import process_one
from assistant.models import gateway


def _enqueue(db, doc_id="doc-a", name="doc.pdf"):
    return queue.enqueue(doc_id, f"/blobs/{doc_id}.pdf", name, db_path=db)


def test_enqueue_returns_a_queued_task(tmp_path):
    db = tmp_path / "app.db"
    tid = _enqueue(db)
    t = queue.get_task(tid, db_path=db)
    assert t.status == "queued"
    assert t.doc_id == "doc-a"
    assert t.blob_path == "/blobs/doc-a.pdf"
    assert t.display_name == "doc.pdf"


def test_claim_leases_once_then_queue_is_empty(tmp_path):
    db = tmp_path / "app.db"
    tid = _enqueue(db)
    claimed = queue.claim_next(db_path=db)
    assert claimed.id == tid
    assert claimed.status == "processing"
    assert claimed.attempts == 1
    assert queue.claim_next(db_path=db) is None  # nothing left to claim


def test_crash_after_claim_is_not_re_offered(tmp_path):
    # Claim but never finalise (crash mid-ingest): the task stays 'processing' and is
    # NOT re-offered, so the work can't silently re-run.
    db = tmp_path / "app.db"
    _enqueue(db)
    queue.claim_next(db_path=db)
    assert queue.claim_next(db_path=db) is None
    assert queue.list_tasks(statuses=("processing",), db_path=db)


def test_full_lifecycle_to_done(tmp_path):
    db = tmp_path / "app.db"
    tid = _enqueue(db)
    queue.claim_next(db_path=db)
    queue.update_progress(tid, "embedding", 0, 4, db_path=db)
    queue.mark_done(tid, {"inserted": 4, "deleted": 0, "total": 4}, db_path=db)
    t = queue.get_task(tid, db_path=db)
    assert t.status == "done"
    assert t.result == {"inserted": 4, "deleted": 0, "total": 4}
    assert t.progress_done == t.progress_total == 4
    assert t.finished_at is not None


def test_failure_is_surfaced_then_retryable(tmp_path):
    db = tmp_path / "app.db"
    tid = _enqueue(db)
    queue.claim_next(db_path=db)
    queue.mark_failed(tid, "ValueError: bad pdf", db_path=db)
    t = queue.get_task(tid, db_path=db)
    assert t.status == "failed"
    assert "bad pdf" in t.error
    assert queue.retry(tid, db_path=db) is True
    assert queue.get_task(tid, db_path=db).status == "queued"
    assert queue.retry(tid, db_path=db) is False  # not failed anymore


def test_task_for_doc_matches_inflight_and_done_not_failed(tmp_path):
    # Dedup lookup: in-flight or done counts; a failed attempt does not (so re-dropping
    # a file whose last attempt failed enqueues a retry).
    db = tmp_path / "app.db"
    tid = queue.enqueue("doc-x", "/blobs/x.pdf", "x.pdf", db_path=db)
    assert queue.task_for_doc("doc-x", statuses=("queued", "processing"), db_path=db)
    queue.claim_next(db_path=db)
    queue.mark_failed(tid, "boom", db_path=db)
    assert (
        queue.task_for_doc("doc-x", statuses=("queued", "processing"), db_path=db)
        is None
    )
    assert queue.task_for_doc("doc-x", statuses=("done",), db_path=db) is None


def test_reclaim_orphaned_requeues_a_crashed_claim(tmp_path):
    # A hard crash leaves a row 'processing' forever (dedup returns it, retry refuses it).
    # Worker start reclaims it for another attempt.
    db = tmp_path / "app.db"
    tid = _enqueue(db)
    queue.claim_next(db_path=db)  # -> processing
    assert queue.get_task(tid, db_path=db).status == "processing"

    assert queue.reclaim_orphaned(db_path=db) == 1
    t = queue.get_task(tid, db_path=db)
    assert t.status == "queued" and t.started_at is None
    assert queue.claim_next(db_path=db).id == tid  # claimable again


def test_reclaim_abandons_a_task_that_keeps_crashing(tmp_path):
    # A file that reliably crashes the worker can't loop forever: once it has burned the
    # attempt budget, reclaim abandons it as 'failed' instead of re-queuing.
    db = tmp_path / "app.db"
    tid = _enqueue(db)
    statuses = []
    for _ in range(queue.MAX_ATTEMPTS):
        queue.claim_next(db_path=db)  # attempts += 1
        queue.reclaim_orphaned(db_path=db)
        statuses.append(queue.get_task(tid, db_path=db).status)
    assert statuses == ["queued", "queued", "failed"]
    assert "abandoned" in queue.get_task(tid, db_path=db).error


def test_a_released_task_is_queued_as_if_it_had_never_been_claimed(tmp_path):
    db = tmp_path / "app.db"
    tid = _enqueue(db)
    queue.claim_next(db_path=db)
    queue.update_progress(tid, "embedding", 1, 4, db_path=db)

    assert queue.release(tid, db_path=db) is True
    t = queue.get_task(tid, db_path=db)
    assert (t.status, t.attempts, t.stage, t.started_at) == ("queued", 0, None, None)
    assert (t.progress_done, t.progress_total, t.error) == (0, 0, None)
    assert queue.release(tid, db_path=db) is False  # only a claimed task is given back
    assert queue.claim_next(db_path=db).attempts == 1


def test_ingest_rejects_an_oversized_file_before_reading_it(tmp_path, monkeypatch):
    # The contract reads the whole file into memory, so an unbounded upload is an unbounded
    # allocation — cap it before read_bytes, for every caller (not just the GUI server cap).
    monkeypatch.setattr(ingest_pkg, "MAX_UPLOAD_BYTES", 10)
    big = tmp_path / "big.txt"
    big.write_bytes(b"x" * 64)
    with pytest.raises(ValueError, match="upload limit"):
        ingest_pkg.ingest(big)


# ---- worker control flow (spies; no model) ----
def _task():
    return queue.IngestionTask(
        id=7,
        doc_id="doc-7",
        blob_path="/blobs/doc-7.pdf",
        display_name="doc.pdf",
        status="processing",
        stage=None,
        progress_done=0,
        progress_total=0,
        attempts=1,
        error=None,
        result=None,
        created_at="t",
        started_at="t",
        finished_at=None,
    )


def test_process_one_reads_blob_labels_with_doc_id_then_marks_done(monkeypatch):
    seen = {}

    def fake_ingest(
        path,
        source_label=None,
        on_progress=None,
        on_prepared=None,
        contextualize=None,
        sanitize=None,
    ):
        seen["ingest_args"] = (path, source_label)
        seen["sanitize"] = (
            sanitize  # the worker must inject the injection-scaffolding scrub
        )
        if on_progress:
            on_progress("embedding", 0, 2)
        return {"inserted": 2, "deleted": 0, "total": 2}

    monkeypatch.setattr("assistant.ingest.worker.rag.ingest", fake_ingest)
    monkeypatch.setattr(
        "assistant.ingest.worker.queue.update_progress",
        lambda *a, **k: seen.setdefault("progress", a),
    )
    monkeypatch.setattr(
        "assistant.ingest.worker.queue.mark_done",
        lambda tid, result, **k: seen.update(done=(tid, result)),
    )
    monkeypatch.setattr(
        "assistant.ingest.worker.queue.mark_failed",
        lambda *a, **k: seen.update(failed=a),
    )

    process_one(_task())
    # reads the BLOB path, labels chunks with the DOC_ID (not the filename)
    assert seen["ingest_args"] == ("/blobs/doc-7.pdf", "doc-7")
    assert seen["done"] == (7, {"inserted": 2, "deleted": 0, "total": 2})
    assert "failed" not in seen
    # C9: the worker injects the per-chunk injection-scaffolding scrub
    from assistant.agent import security

    assert seen["sanitize"] is security.sanitize_ingested


def test_process_one_isolates_a_failure(monkeypatch):
    seen = {}

    def boom(
        path,
        source_label=None,
        on_progress=None,
        on_prepared=None,
        contextualize=None,
        sanitize=None,
    ):
        raise ValueError("corrupt pdf")

    monkeypatch.setattr("assistant.ingest.worker.rag.ingest", boom)
    monkeypatch.setattr(
        "assistant.ingest.worker.queue.mark_done", lambda *a, **k: seen.update(done=a)
    )
    monkeypatch.setattr(
        "assistant.ingest.worker.queue.mark_failed",
        lambda tid, err, **k: seen.update(failed=(tid, err)),
    )

    process_one(_task())  # must NOT raise — a bad file can't kill the worker
    assert "done" not in seen
    assert seen["failed"][0] == 7
    assert "corrupt pdf" in seen["failed"][1]


@pytest.mark.parametrize("stopped", ["ingest_title", "ingest_date"])
def test_a_task_whose_model_call_gave_way_is_given_back_with_nothing_written(
    monkeypatch, caplog, stopped
):
    # The title's call or the date's call gives the model to a person's call: no facet
    # is written (not the empty title or date a failed call gets), the task is neither
    # done nor failed, and it goes back to the queue whole.
    seen: dict = {"written": []}

    def chat(messages, *, purpose, **kwargs):
        if purpose == stopped:
            raise gateway.Preempted(purpose)
        return SimpleNamespace(content="Boiler service, 2026-03-03")

    def fake_ingest(path, source_label=None, contextualize=None, **kwargs):
        contextualize(["the boiler service, 3 March 2026"])
        return {"inserted": 1, "deleted": 0, "total": 1}

    monkeypatch.setattr(gateway, "chat", chat)
    monkeypatch.setattr(worker.rag, "ingest", fake_ingest)
    monkeypatch.setattr(
        worker.documents, "set_title", lambda *a: seen["written"].append(a)
    )
    monkeypatch.setattr(
        worker.documents, "set_content_date", lambda *a: seen["written"].append(a)
    )
    for outcome in ("mark_done", "mark_failed", "release"):
        monkeypatch.setattr(
            worker.queue,
            outcome,
            lambda tid, *a, outcome=outcome, **k: seen.setdefault(outcome, tid),
        )

    with caplog.at_level(logging.WARNING):
        process_one(_task())

    assert seen["release"] == 7
    assert "mark_done" not in seen and "mark_failed" not in seen
    assert seen["written"] == []
    assert caplog.records == []


def test_the_worker_claims_no_task_while_a_person_s_call_has_the_model(monkeypatch):
    claims: list[int] = []
    waits: list[float] = []
    monkeypatch.setattr(gateway, "wanted", lambda model=None: True)
    monkeypatch.setattr(worker.queue, "claim_next", lambda: claims.append(1))

    class OnePoll(threading.Event):
        def wait(self, timeout=None):
            waits.append(timeout)
            self.set()  # one turn of the loop, then stop
            return True

    drainer = worker.IngestionWorker(poll_seconds=0.5)
    drainer._stop = OnePoll()
    drainer._run()

    assert claims == [] and waits == [0.5]
