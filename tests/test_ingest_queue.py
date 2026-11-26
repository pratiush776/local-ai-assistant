"""K0.1: the async ingestion spine — a durable queue (claim/lease, dedup,
lifecycle, surfaced errors) + a worker that drains it crash-safely.

The queue tests hit a real tmp SQLite DB (no model). The worker tests spy the queue
+ fake `rag.ingest`, so the control flow is checked without Docling/Ollama.
"""

from assistant.ingest import queue
from assistant.ingest.worker import process_one


def _mkfile(tmp_path, name="doc.pdf", content=b"hello world"):
    p = tmp_path / name
    p.write_bytes(content)
    return p


def test_enqueue_returns_a_queued_task(tmp_path):
    db = tmp_path / "app.db"
    f = _mkfile(tmp_path)
    tid = queue.enqueue_file(f, db_path=db)
    t = queue.get_task(tid, db_path=db)
    assert t.status == "queued"
    assert t.display_name == "doc.pdf"
    assert t.source_ref == str(f)
    assert t.progress_total == 0


def test_identical_content_dedups_to_one_task(tmp_path):
    db = tmp_path / "app.db"
    f = _mkfile(tmp_path, content=b"same bytes")
    a = queue.enqueue_file(f, db_path=db)
    b = queue.enqueue_file(f, db_path=db)  # re-drop the same file
    assert a == b
    assert len(queue.list_tasks(db_path=db)) == 1


def test_changed_content_is_a_new_task(tmp_path):
    db = tmp_path / "app.db"
    a = queue.enqueue_file(_mkfile(tmp_path, "v.pdf", b"one"), db_path=db)
    b = queue.enqueue_file(_mkfile(tmp_path, "v.pdf", b"TWO"), db_path=db)  # edited
    assert a != b
    assert len(queue.list_tasks(db_path=db)) == 2


def test_claim_leases_once_then_queue_is_empty(tmp_path):
    db = tmp_path / "app.db"
    tid = queue.enqueue_file(_mkfile(tmp_path), db_path=db)

    claimed = queue.claim_next(db_path=db)
    assert claimed.id == tid
    assert claimed.status == "processing"
    assert claimed.attempts == 1
    # nothing left to claim: the row is 'processing', not 'queued'
    assert queue.claim_next(db_path=db) is None


def test_crash_after_claim_is_not_re_offered(tmp_path):
    # Claim but never finalise (simulate a crash mid-ingest). The task stays
    # 'processing' and is NOT handed back out -> the un-undoable work can't silently
    # re-run. Recovery is a deliberate follow-up (not a re-claim).
    db = tmp_path / "app.db"
    queue.enqueue_file(_mkfile(tmp_path), db_path=db)
    queue.claim_next(db_path=db)
    assert queue.claim_next(db_path=db) is None
    assert queue.list_tasks(statuses=("processing",), db_path=db)


def test_full_lifecycle_to_done(tmp_path):
    db = tmp_path / "app.db"
    tid = queue.enqueue_file(_mkfile(tmp_path), db_path=db)
    queue.claim_next(db_path=db)
    queue.update_progress(tid, "embedding", 0, 4, db_path=db)
    queue.mark_done(tid, {"inserted": 4, "deleted": 0, "total": 4}, db_path=db)

    t = queue.get_task(tid, db_path=db)
    assert t.status == "done"
    assert t.stage == "done"
    assert t.result == {"inserted": 4, "deleted": 0, "total": 4}
    assert t.progress_done == t.progress_total == 4
    assert t.finished_at is not None


def test_failure_is_surfaced_then_retryable(tmp_path):
    db = tmp_path / "app.db"
    tid = queue.enqueue_file(_mkfile(tmp_path), db_path=db)
    queue.claim_next(db_path=db)
    queue.mark_failed(tid, "ValueError: bad pdf", db_path=db)

    t = queue.get_task(tid, db_path=db)
    assert t.status == "failed"
    assert "bad pdf" in t.error

    assert queue.retry(tid, db_path=db) is True  # failed -> queued
    assert queue.get_task(tid, db_path=db).status == "queued"
    assert queue.retry(tid, db_path=db) is False  # not failed anymore


# ---- worker control flow (spies; no model) ----
def _task():
    return queue.IngestionTask(
        id=7,
        source_kind="file",
        source_ref="/x/doc.pdf",
        display_name="doc.pdf",
        dedup_key="k",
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


def test_process_one_ingests_then_marks_done(monkeypatch):
    seen = {}
    monkeypatch.setattr(
        "assistant.ingest.worker.rag.ingest",
        lambda ref, on_progress=None: (
            on_progress and on_progress("embedding", 0, 2),
            {"inserted": 2, "deleted": 0, "total": 2},
        )[1],
    )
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
    assert seen["done"] == (7, {"inserted": 2, "deleted": 0, "total": 2})
    assert "failed" not in seen
    assert seen["progress"][1:] == ("embedding", 0, 2)


def test_process_one_isolates_a_failure(monkeypatch):
    seen = {}

    def boom(ref, on_progress=None):
        raise ValueError("corrupt pdf")

    monkeypatch.setattr("assistant.ingest.worker.rag.ingest", boom)
    monkeypatch.setattr(
        "assistant.ingest.worker.queue.mark_done",
        lambda *a, **k: seen.update(done=a),
    )
    monkeypatch.setattr(
        "assistant.ingest.worker.queue.mark_failed",
        lambda tid, err, **k: seen.update(failed=(tid, err)),
    )

    process_one(_task())  # must NOT raise — a bad file can't kill the worker
    assert "done" not in seen
    assert seen["failed"][0] == 7
    assert "corrupt pdf" in seen["failed"][1]
