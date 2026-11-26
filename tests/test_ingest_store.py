"""K0.2: the blob seam (content-addressed originals) + the documents registry
(stable doc_id, renamable display name, whole-file dedup) + the `ingest()` contract.

Blobs/documents hit tmp storage. The `ingest()` orchestration is checked with spies,
so it stays model-free and doesn't touch the real app DB.
"""

from assistant.ingest import blobs, documents, titling


# ---- blob seam ----
def test_blob_is_content_addressed_and_idempotent(tmp_path):
    store = blobs.LocalBlobStore(tmp_path / "blobs")
    k1 = store.put(b"hello", ext=".txt")
    k2 = store.put(b"hello", ext=".txt")  # identical bytes
    assert k1 == k2 == blobs.sha256_bytes(b"hello")
    assert store.exists(k1)
    assert store.get(k1) == b"hello"
    assert store.path(k1).suffix == ".txt"
    # only one file on disk for identical content
    assert len(list((tmp_path / "blobs").iterdir())) == 1


def test_different_bytes_are_different_blobs(tmp_path):
    store = blobs.LocalBlobStore(tmp_path / "blobs")
    assert store.put(b"one") != store.put(b"two")


# ---- documents registry ----
def test_identical_content_is_one_document_regardless_of_name(tmp_path):
    db = tmp_path / "app.db"
    key = "sha-abc"
    a, created_a = documents.get_or_create(key, "invoice.pdf", db_path=db)
    b, created_b = documents.get_or_create(key, "invoice_copy.pdf", db_path=db)
    assert created_a is True
    assert created_b is False  # same content -> same document
    assert a.doc_id == b.doc_id
    assert b.display_name == "invoice.pdf"  # first-seen name wins
    assert len(documents.list_documents(db_path=db)) == 1


def test_different_content_is_a_new_document(tmp_path):
    db = tmp_path / "app.db"
    a, _ = documents.get_or_create("sha-1", "a.pdf", db_path=db)
    b, created = documents.get_or_create("sha-2", "b.pdf", db_path=db)
    assert created is True
    assert a.doc_id != b.doc_id


def test_display_name_resolves_doc_id_and_falls_back_to_basename(tmp_path):
    db = tmp_path / "app.db"
    doc, _ = documents.get_or_create("sha-9", "policy.pdf", db_path=db)
    assert documents.display_name(doc.doc_id, db_path=db) == "policy.pdf"
    # an un-registered source (a CLI/eval corpus filename) falls back to its basename
    assert (
        documents.display_name("data/assets/persona/cats.md", db_path=db) == "cats.md"
    )


def test_rename_and_status(tmp_path):
    db = tmp_path / "app.db"
    doc, _ = documents.get_or_create("sha-r", "scan_001.pdf", db_path=db)
    assert documents.rename(doc.doc_id, "Car Insurance 2024", db_path=db) is True
    assert documents.display_name(doc.doc_id, db_path=db) == "Car Insurance 2024"
    assert doc.status == "active"
    assert documents.set_status(doc.doc_id, "superseded", db_path=db) is True
    assert documents.get(doc.doc_id, db_path=db).status == "superseded"


# ---- title (KC verify signal) ----
def test_set_title_roundtrips(tmp_path):
    db = tmp_path / "app.db"
    doc, _ = documents.get_or_create("sha-t", "scan.pdf", db_path=db)
    assert doc.title == ""  # minted empty; the worker fills it at ingest
    assert documents.set_title(
        doc.doc_id, "Geico auto insurance policy 2024", db_path=db
    )
    assert (
        documents.get(doc.doc_id, db_path=db).title
        == "Geico auto insurance policy 2024"
    )


def test_make_title_cleans_the_model_output(monkeypatch):
    monkeypatch.setattr(
        "assistant.ingest.titling.ask_without_stream",
        lambda *a, **k: '  "Resume — Jane Doe, engineer."\nextra line\n',
    )
    # strips quotes, trailing period, and keeps only the first line
    assert titling.make_title("some document text") == "Resume — Jane Doe, engineer"


def test_make_title_empty_text_skips_the_model(monkeypatch):
    called = {"n": 0}
    monkeypatch.setattr(
        "assistant.ingest.titling.ask_without_stream",
        lambda *a, **k: called.update(n=called["n"] + 1) or "x",
    )
    assert titling.make_title("   ") == ""
    assert called["n"] == 0  # no model call on empty text


def test_make_title_never_raises_on_model_error(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("ollama down")

    monkeypatch.setattr("assistant.ingest.titling.ask_without_stream", boom)
    assert titling.make_title("text") == ""  # titling must never fail an ingest


# ---- K1 facets: content_date + user_label ----
def test_content_date_and_user_label_roundtrip(tmp_path):
    db = tmp_path / "app.db"
    # a human-given label is carried in at create; it is authoritative, not guessed
    doc, _ = documents.get_or_create(
        "sha-k1", "scan.pdf", user_label="auto insurance", db_path=db
    )
    assert doc.user_label == "auto insurance"
    assert doc.content_date == ""  # minted empty; the worker fills the date at ingest
    assert documents.set_content_date(doc.doc_id, "2024-06-01", db_path=db)
    got = documents.get(doc.doc_id, db_path=db)
    assert got.content_date == "2024-06-01"
    assert got.user_label == "auto insurance"
    assert documents.set_user_label(doc.doc_id, "car policy", db_path=db)
    assert documents.get(doc.doc_id, db_path=db).user_label == "car policy"


def test_user_label_defaults_empty(tmp_path):
    db = tmp_path / "app.db"
    doc, _ = documents.get_or_create("sha-nolabel", "x.pdf", db_path=db)
    assert doc.user_label == ""
    assert doc.content_date == ""


# ---- the ingest() contract (orchestration, spied) ----
class _FakeStore:
    def __init__(self):
        self.data = {}

    def put(self, data, *, ext=""):
        key = blobs.sha256_bytes(data)
        self.data[key] = data
        return key

    def path(self, key):
        from pathlib import Path

        return Path(f"/blobs/{key}{'.txt'}")


def _wire(monkeypatch, *, existing_doc=None, inflight=None, done=None):
    import assistant.ingest as ingest_pkg

    monkeypatch.setattr(ingest_pkg.blobs, "store", _FakeStore())
    created_flag = existing_doc is None

    def fake_get_or_create(blob_key, display_name, *, user_label=""):
        doc = existing_doc or documents.Document(
            "doc-new", display_name, blob_key, "active", "", "", user_label, "t", "t"
        )
        return doc, created_flag

    monkeypatch.setattr(ingest_pkg.documents, "get_or_create", fake_get_or_create)

    calls = {"enqueued": []}

    def fake_task_for_doc(doc_id, *, statuses, db_path=None):
        if statuses == ("queued", "processing"):
            return inflight
        if statuses == ("done",):
            return done
        return None

    monkeypatch.setattr(ingest_pkg.queue, "task_for_doc", fake_task_for_doc)
    monkeypatch.setattr(
        ingest_pkg.queue,
        "enqueue",
        lambda doc_id, blob_path, name: (
            calls["enqueued"].append((doc_id, blob_path)) or 99
        ),
    )
    return calls


def test_ingest_new_document_enqueues_work(tmp_path, monkeypatch):
    import assistant.ingest as ingest_pkg

    calls = _wire(monkeypatch)
    f = tmp_path / "new.txt"
    f.write_bytes(b"fresh content")
    handle = ingest_pkg.ingest(f)
    assert handle.created is True
    assert handle.task_id == 99
    assert len(calls["enqueued"]) == 1  # new doc -> work queued


def test_ingest_already_done_is_a_noop(tmp_path, monkeypatch):
    import assistant.ingest as ingest_pkg

    seen_doc = documents.Document(
        "doc-old", "old.txt", "k", "active", "", "", "", "t", "t"
    )
    done = object()
    calls = _wire(monkeypatch, existing_doc=seen_doc, done=done)
    f = tmp_path / "dup.txt"
    f.write_bytes(b"same content")
    handle = ingest_pkg.ingest(f)
    assert handle.doc_id == "doc-old"
    assert handle.task_id is None  # already ingested -> no new work
    assert calls["enqueued"] == []


def test_ingest_in_flight_returns_existing_task(tmp_path, monkeypatch):
    import assistant.ingest as ingest_pkg

    seen_doc = documents.Document(
        "doc-wip", "wip.txt", "k", "active", "", "", "", "t", "t"
    )
    inflight = type("T", (), {"id": 42})()
    calls = _wire(monkeypatch, existing_doc=seen_doc, inflight=inflight)
    f = tmp_path / "again.txt"
    f.write_bytes(b"content")
    handle = ingest_pkg.ingest(f)
    assert handle.task_id == 42  # joins the in-flight task, no second enqueue
    assert calls["enqueued"] == []
