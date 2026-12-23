"""Deleting at the boundaries between the app DB, index, blobs and worker."""

import json
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from docling import chunking, document_converter
from test_delete_leaves_nothing import chat_saying
from test_erase_leaves_nothing import erase, memory, token, unit

from assistant import ingest, knowledge_view
from assistant.api import app as api
from assistant.app_view import NotFound
from assistant.conversations import distiller, harvest, record
from assistant.conversations import store as chats
from assistant.ingest import blobs, conflicts, documents, queue, resolution, worker
from assistant.knowledge import rag
from assistant.memory import store as memories
from assistant.memory.memory import WriteDecision
from assistant.models import gateway
from assistant.retrieval import sqlite as index
from assistant.storage import APP_DB_PATH
from assistant.tools import store as tools
from assistant.trace import recorder


@pytest.fixture
def files(tmp_path, monkeypatch):
    """Real shared scratch registry used by the worker. Local blobs and index."""
    monkeypatch.setattr(index, "DB_PATH", tmp_path / "rag.db")
    monkeypatch.setattr(index, "_local", threading.local())
    monkeypatch.setattr(blobs, "store", blobs.LocalBlobStore(tmp_path / "blobs"))
    monkeypatch.setattr(
        memories, "embed", lambda texts, *a, **k: [unit(0) for _ in texts]
    )
    ids = []

    def add(text, name="sample.md", thread=None):
        if thread:
            doc = ingest.ingest_text(
                text,
                display_name=name,
                origin="conversation",
                origin_ref=thread,
                detect=False,
            )
        else:
            upload = tmp_path / name
            upload.write_text(text)
            doc = ingest.ingest(upload)
        ids.append(doc.doc_id)
        return doc

    yield add
    for doc_id in ids:
        ingest.erase(doc_id)


def test_removing_one_copy_keeps_the_other_sources_and_same_bytes(files):
    text = token("shared")
    first = files(text, thread=token("chat"))
    second = files(text, thread=token("chat"))
    upload = files(text)
    assert files(text, "copy.md").doc_id == upload.doc_id
    assert len({first.doc_id, second.doc_id, upload.doc_id}) == 3
    assert ingest.erase(first.doc_id)
    for remaining in (second, upload):
        doc = documents.get(remaining.doc_id)
        assert blobs.store.get(doc.blob_key) == text.encode()


def test_removing_one_target_narrows_shared_memory_until_last_source(files):
    a = files(token("first"))
    b = files(token("second"))
    mid = memories.index_document(a.doc_id, token("title"))
    assert memories.extend_points_to(mid, [b.doc_id])
    assert ingest.erase(a.doc_id)
    kept = next(r for r in memories.list_memories() if r.id == mid)
    assert kept.points_to == [b.doc_id]
    assert ingest.erase(b.doc_id)
    assert not any(r.id == mid for r in memories.list_memories())


def test_cancel_removes_held_bytes_cache_and_task_but_keeps_original(files):
    old = files(token("old"))
    new = files(token("pending"))
    pending = documents.get(new.doc_id)
    documents.set_status(new.doc_id, "pending_review")
    documents.keep_text(new.doc_id, pending.blob_key, token("cached"))
    candidate = conflicts.ConflictCandidate(old.doc_id, 0.98, 2, 0, 0)
    conflicts.record(new.doc_id, candidate, 0.99)
    assert resolution.cancel(new.doc_id)
    assert documents.get(new.doc_id) is None
    assert documents.kept_text(new.doc_id, pending.blob_key) is None
    assert queue.get_task(new.task_id) is None
    assert not blobs.store.exists(pending.blob_key)
    assert queue.get_task(old.task_id) and documents.get(old.doc_id)


@pytest.mark.parametrize("action", ["erase", "replace", "finish"])
def test_passage_embedding_publishes_only_the_current_version(
    files, monkeypatch, action
):
    entry = files(token("secret"), thread=token("thread"))
    task = queue.get_task(entry.task_id)
    waiting, release = threading.Event(), threading.Event()

    def vectors(texts, *a, **k):
        waiting.set()
        assert release.wait(10)
        return np.ones((len(texts), index.EMBED_DIM), dtype=np.float32)

    monkeypatch.setattr(rag, "embed", vectors)
    monkeypatch.setattr(
        document_converter,
        "DocumentConverter",
        lambda: SimpleNamespace(
            convert=lambda p: SimpleNamespace(document=Path(p).read_text())
        ),
    )
    monkeypatch.setattr(
        chunking,
        "HybridChunker",
        lambda: SimpleNamespace(
            chunk=lambda text: [text], contextualize=lambda chunk: chunk
        ),
    )
    monkeypatch.setattr(worker.titling, "make_title", lambda text: "Synthetic")
    monkeypatch.setattr(worker.dating, "extract_date", lambda text: "")
    with ThreadPoolExecutor(max_workers=1) as pool:
        result = pool.submit(worker.process_one, task)
        try:
            assert waiting.wait(5)
            if action == "erase":
                assert ingest.erase(entry.doc_id)
            if action == "replace":
                current = files(
                    token("new"), thread=documents.get(entry.doc_id).origin_ref
                )
                assert current.doc_id == entry.doc_id
            assert not release.is_set()
        finally:
            release.set()
        result.result(timeout=5)

    if action == "finish":
        assert rag.chunks_for_source(entry.doc_id)
        assert len(rag.iter_vectors()) == 1
        assert queue.get_task(task.id).status == "done"
        assert any(entry.doc_id in m.points_to for m in memories.list_memories())
    else:
        assert not rag.chunks_for_source(entry.doc_id)
        assert not rag.iter_vectors()
        assert not any(entry.doc_id in m.points_to for m in memories.list_memories())
        if action == "erase":
            assert not queue.get_task(task.id)
        else:
            assert documents.get(entry.doc_id).title == ""


def test_erasing_during_title_embedding_cannot_recreate_a_pointer(files, monkeypatch):
    item = files(token("words"))
    title = token("title")
    documents.set_title(item.doc_id, title)

    def erase_while_embedding(*a, **k):
        assert ingest.erase(item.doc_id)
        return [unit(0)]

    monkeypatch.setattr(memories, "embed", erase_while_embedding)
    worker._index_in_memory(item.doc_id)
    assert not any(m.essence == title for m in memories.list_memories())


def test_late_distillation_cannot_restore_a_fact_or_its_write_up(
    files, tmp_path, monkeypatch
):
    db = tmp_path / "chats.db"
    # Real, user-authored evidence must reach the in-flight write boundary.
    fact = "I enjoy pottery"
    thread = chats.get_thread(chat_saying(db, fact), db_path=db)
    mid = memory(db, fact, f"thread:{thread.thread_id}")
    report = distiller.Distillation.model_validate(
        {
            "takeaways": [{"essence": fact, "evidence": fact, "subject": "user"}],
            "reference": {"markdown": fact},
        }
    )
    monkeypatch.setattr(distiller, "structured_output", lambda *a, **k: report)

    def decision(*a, **k):
        erase(db, mid)
        return WriteDecision(action="ADD")

    posted = []
    monkeypatch.setattr(memories, "decide_write", decision)
    monkeypatch.setattr(
        distiller,
        "ingest_text",
        lambda text, **k: posted.append(text) or SimpleNamespace(doc_id="doc"),
    )
    saved = distiller.distill_thread(
        thread, record.messages(thread.thread_id, db_path=db), path=db
    )
    assert not memories.list_memories(path=db)
    assert not posted
    assert saved["takeaways"] == 0 and saved["reference"] is None


@pytest.mark.parametrize("retry", ["manual", "sweep"])
def test_retry_after_model_log_error_keeps_only_unrelated_calls(
    tmp_path, monkeypatch, retry
):
    db = tmp_path / "app.db"
    thread_id = chat_saying(db, token("chat"))
    turn_id = record.entries(thread_id, db_path=db)[0].turn_id
    assert turn_id
    monkeypatch.setattr(gateway, "CALL_LOG_DIR", tmp_path / "calls")
    monkeypatch.setattr(recorder, "TRACE_DIR", tmp_path / "traces")
    for label in (turn_id, "unrelated"):
        gateway.log_call({"turn_id": label})
    with monkeypatch.context() as failed:

        def busy(*a):
            raise OSError("in use")

        failed.setattr(gateway, "erase_calls", busy)
        assert chats.delete_chat(thread_id, discard=True, db_path=db) == "leftovers"

    if retry == "manual":
        assert chats.delete_chat(thread_id, discard=True, db_path=db) == "missing"
    else:
        harvest.run_delete(db_path=db)
    [daily] = gateway.CALL_LOG_DIR.glob("*.jsonl")
    assert json.loads(daily.read_text()) == {"turn_id": "unrelated"}
    assert turn_id.encode() not in db.read_bytes()
    assert thread_id.encode() not in db.read_bytes()


@pytest.mark.parametrize("how", ["text", "original"])
def test_slow_read_finishing_after_erasure_returns_no_content(files, monkeypatch, how):
    item = files(token("words"))
    queue.mark_done(item.task_id, {})
    reader = knowledge_view.Knowledge()
    key = documents.get(item.doc_id).blob_key

    def during_read(_):
        assert ingest.erase(item.doc_id)
        return "late text" if how == "text" else b"late bytes"

    if how == "text":
        monkeypatch.setattr(knowledge_view, "read_text", during_read)
    else:
        monkeypatch.setattr(blobs.store, "get", during_read)
    with pytest.raises(NotFound):
        getattr(reader, how)(f"file-{item.doc_id}")
    assert documents.kept_text(item.doc_id, key) is None


def test_new_and_preexisting_text_caches_are_bounded(tmp_path):
    db = tmp_path / "cache.db"
    limit = knowledge_view.MOST_FILE_TEXT + 1
    text = "é" * limit + "tail"
    with sqlite3.connect(db) as conn:
        conn.execute(
            "CREATE TABLE document_texts (doc_id TEXT PRIMARY KEY, blob_key TEXT, text TEXT)"
        )
        conn.execute("INSERT INTO document_texts VALUES ('legacy', 'old', ?)", (text,))
    assert documents.kept_text("legacy", "old", db_path=db) == text[:limit]
    doc, _ = documents.get_or_create("new", "notes.md", db_path=db)
    assert documents.keep_text(doc.doc_id, "new", text, db_path=db)
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT length(text) FROM document_texts").fetchall() == [
            (limit,),
            (limit,),
        ]


def test_an_upload_can_match_a_write_up_once(files):
    text = token("notes")
    chat = files(text, thread=token("source"))
    upload = api._add_file(text.encode(), "notes.md", ".md")
    assert upload and upload != chat.doc_id
    try:
        assert api._add_file(text.encode(), "copy.md", ".md") is None
        assert ingest.erase(chat.doc_id)
        assert knowledge_view.Knowledge().original(f"file-{upload}") == (
            text.encode(),
            "notes.md",
        )
    finally:
        ingest.erase(upload)


def test_an_old_cross_source_conflict_cannot_replace_a_chat(files):
    chat = files(token("chat"), thread=token("source"))
    before = documents.get(chat.doc_id)
    upload = files(token("upload"))
    candidate = conflicts.ConflictCandidate(chat.doc_id, 0.99, 2, 0, 0)
    conflicts.record(upload.doc_id, candidate, 0.99)
    assert resolution.replace(upload.doc_id)
    assert documents.get(chat.doc_id) == before
    assert documents.get(upload.doc_id).origin == "upload"


def test_interrupted_unlink_retries_every_version_without_restoring_the_file(
    files, monkeypatch
):
    thread = token("source")
    old = files(token("old"), thread=thread)
    older_key = documents.get(old.doc_id).blob_key
    current = files(token("new"), thread=thread)
    key = documents.get(current.doc_id).blob_key
    assert current.doc_id == old.doc_id
    assert documents.keep_text(current.doc_id, key, token("cache"))
    with monkeypatch.context() as failed:

        def busy(_key):
            raise OSError("busy")

        failed.setattr(blobs.store, "delete", busy)
        with pytest.raises(OSError):
            ingest.erase(current.doc_id)

    assert documents.get(current.doc_id) is None
    assert current.doc_id in documents.pending_erasure()
    assert documents.kept_text(current.doc_id, key) is None
    queue.mark_failed(old.task_id, "late error")
    queue.mark_done(current.task_id, {})
    assert queue.get_task(old.task_id).status == "erasing"
    assert queue.get_task(current.task_id).status == "erasing"
    assert not queue.retry(old.task_id)
    # Run only the retry branch in the shared fixture, no other expiration.
    monkeypatch.setattr(harvest, "delete_expired", lambda *a, **k: [])
    monkeypatch.setattr(harvest, "expire_job_threads", lambda *a, **k: [])
    harvest.run_delete(db_path=APP_DB_PATH)
    assert not blobs.store.exists(older_key) and not blobs.store.exists(key)
    assert not queue.get_task(old.task_id) and not queue.get_task(current.task_id)
    assert current.doc_id not in documents.pending_erasure()


def test_erased_fact_cannot_become_a_person_note_while_embedding(
    files, tmp_path, monkeypatch
):
    db = tmp_path / "chats.db"
    # Real, user-authored evidence must reach the in-flight write boundary.
    fact = "Sam enjoys pottery"
    thread = chats.get_thread(chat_saying(db, fact), db_path=db)
    mid = memory(db, fact, f"thread:{thread.thread_id}")
    report = distiller.Distillation.model_validate(
        {"takeaways": [{"essence": fact, "evidence": fact, "subject": "Sam"}]}
    )
    monkeypatch.setattr(distiller, "structured_output", lambda *a, **k: report)
    floor = distiller.people_harvest

    def late_note(_):
        erase(db, mid)

    with tools.temporary_database():
        pid = floor.people.create_person("Sam")
        monkeypatch.setattr(floor, "decide_fact", lambda *a, **k: pid)
        monkeypatch.setattr(floor.people, "_embed_note", late_note)
        with pytest.raises(distiller.DistillationError):
            distiller.distill_thread(
                thread, record.messages(thread.thread_id, db_path=db), path=db
            )
        assert floor.people.note_count(pid) == 0
        key = floor.people.proposal_key(f"thread:{thread.thread_id}", fact, "Sam")
        assert floor.people.proposal_state(key) is None
