"""A memory the person erases in the Knowledge app is erased for real
(`knowledge_view.Knowledge._erase`): its words are overwritten in the database file and
in its write-ahead log, the write-up of the chat it came from goes whole (its passages
and their index rows in the knowledge index, the stored bytes of each of its versions,
its row, its tasks and the memory that points at it), and that chat does not teach it
again at a re-harvest (`conversations.distiller`), while another chat may. A correction
overwrites the old words the same way, and its chat does not teach the old words again.

Each test plants tokens of its own, checks each is where it is kept, acts, and reads the
raw bytes of the database files, the knowledge index files and the stored bytes. The
embedder is a fake whose vectors the test sets; the knowledge index, the stored bytes
and the database are in the test's folder. No model server, no network.
"""

import secrets
import sqlite3
import threading
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from sqlite_vec import serialize_float32
from test_delete_leaves_nothing import found

from assistant import knowledge_view
from assistant.app_view import BadRequest, Conflict
from assistant.conversations import distiller, record
from assistant.conversations import store as conversations
from assistant.conversations.store import Message
from assistant.ingest import blobs, documents, queue
from assistant.memory import store as memory_store
from assistant.memory.memory import WriteDecision
from assistant.retrieval import sqlite as retrieval_sqlite

DIM = 8
OBSERVED = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)


def token(what: str) -> str:
    # ends in a digit, so the keyword index's stemmer keeps it whole
    return f"zq{what}{secrets.token_hex(10)}0"


def unit(i: int) -> np.ndarray:
    v = np.zeros(DIM, dtype="float32")
    v[i] = 1.0
    return v


def at_distance(base: int, other: int, distance: float) -> np.ndarray:
    """A unit vector at cosine distance `distance` from `unit(base)`."""
    angle = np.arccos(1.0 - distance)
    return (np.cos(angle) * unit(base) + np.sin(angle) * unit(other)).astype("float32")


@pytest.fixture
def vectors(monkeypatch):
    """The fake embedder's vectors by text (set by the test); any other text gets a
    vector of its own, far from every set one."""
    known: dict[str, np.ndarray] = {}
    asked: list[str] = []

    def embed(texts, prefix, **_):
        asked.extend(texts)
        out = []
        for text in texts:
            if text not in known:
                rng = np.random.default_rng(abs(hash(text)) % 2**32)
                known[text] = rng.standard_normal(DIM).astype("float32")
            out.append(known[text])
        return np.array(out)

    monkeypatch.setattr(memory_store, "embed", embed)
    return known, asked


@pytest.fixture(params=["journal", "write-ahead log"])
def data(request, tmp_path, monkeypatch):
    """The test's data folder: the database (as the app keeps it, or in write-ahead-log
    mode with a second connection kept open on it, as another part of the app keeps
    one), the knowledge index, and the stored bytes."""
    folder = tmp_path / "data"
    folder.mkdir()
    monkeypatch.setattr(retrieval_sqlite, "DB_PATH", folder / "rag.db")
    monkeypatch.setattr(retrieval_sqlite, "_local", threading.local())
    monkeypatch.setattr(blobs, "store", blobs.LocalBlobStore(folder / "blobs"))
    db = folder / "app.db"
    if request.param == "journal":
        yield folder
        return
    with closing(sqlite3.connect(db)) as con:
        con.execute("PRAGMA journal_mode = WAL")
    other = sqlite3.connect(db)
    other.execute("SELECT 1").fetchall()
    yield folder
    other.close()


def files(folder: Path) -> list[Path]:
    """Every file the test's data lives in: the database and its sidecars, the
    knowledge index and its sidecars, the stored bytes."""
    return [*sorted(folder.glob("*.db*")), folder / "blobs"]


def chat(db: Path, title: str = "Trip") -> str:
    thread_id = conversations.create_thread(title=title, db_path=db)
    record.append_user(thread_id, record.new_turn_id(), "hi", surface="web", db_path=db)
    return thread_id


def memory(db: Path, text: str, source: str) -> int:
    return memory_store.add_entry(
        text, observed_at=OBSERVED, source_trace_id=source, path=db
    )


def passage(source: str, text: str, vector: np.ndarray) -> None:
    """A passage of the document `source` in the knowledge index (as the ingestion
    worker stores one, without reading a file)."""
    conn = retrieval_sqlite._get_conn()
    with conn:
        rowid = conn.execute(
            "INSERT INTO chunks(chunk_id, source, text) VALUES (?,?,?)",
            (secrets.token_hex(8), source, text),
        ).lastrowid
        conn.execute(
            "INSERT INTO chunks_fts(rowid, chunk_id, text) VALUES (?,?,?)",
            (rowid, "c", text),
        )
        conn.execute(
            "INSERT INTO vec_chunks(rowid, embedding) VALUES (?,?)",
            (rowid, serialize_float32(np.resize(vector, retrieval_sqlite.EMBED_DIM))),
        )


def written_up(db: Path, thread_id: str, tokens: dict[str, str]) -> str:
    """The chat's write-up as two harvests left it: a first version, superseded by a
    second under the same document, each with its task; its passages; its title and
    name; its pointer memory."""
    first = blobs.store.put(f"# Trip\n{tokens['old version']}\n".encode(), ext=".md")
    doc, _ = documents.get_or_create(
        first,
        f"Chat: {tokens['name']}",
        origin="conversation",
        origin_ref=thread_id,
        db_path=db,
    )
    queue.enqueue(
        doc.doc_id, str(blobs.store.path(first)), doc.display_name, db_path=db
    )
    text = f"# Trip\n## Conclusion\n{tokens['memory']} {tokens['passage']}\n"
    second = blobs.store.put(text.encode(), ext=".md")
    documents.set_blob_key(doc.doc_id, second, db_path=db)
    queue.enqueue(
        doc.doc_id, str(blobs.store.path(second)), doc.display_name, db_path=db
    )
    documents.set_title(doc.doc_id, f"Trip {tokens['title']}", db_path=db)
    # its text as the page read it (`Knowledge.text`), kept for the version it is at
    assert documents.keep_text(
        doc.doc_id, second, f"Trip {tokens['kept text']}", db_path=db
    )
    passage(doc.doc_id, f"{tokens['memory']} {tokens['passage']}", unit(3) * 7.25)
    memory_store.index_document(doc.doc_id, f"Trip {tokens['title']}", path=db)
    return doc.doc_id


def an_upload(db: Path, words: str) -> str:
    """A file the person brought, with its passage, its bytes and its pointer."""
    key = blobs.store.put(words.encode(), ext=".txt")
    doc, _ = documents.get_or_create(key, "notes.txt", db_path=db)
    queue.enqueue(doc.doc_id, str(blobs.store.path(key)), "notes.txt", db_path=db)
    passage(doc.doc_id, words, unit(4))
    memory_store.index_document(doc.doc_id, "Notes", path=db)
    return doc.doc_id


def holds(folder: Path, data: bytes) -> list[str]:
    """The knowledge index files whose bytes hold `data`."""
    return [p.name for p in sorted(folder.glob("rag.db*")) if data in p.read_bytes()]


def marks(db: Path, thread_id: str | None = None) -> int:
    """The marks on the chat `thread_id`; on every chat when None."""
    with closing(sqlite3.connect(db)) as con:
        return con.execute(
            "SELECT COUNT(*) FROM erased_memories WHERE ? IS NULL OR thread_id = ?",
            (thread_id, thread_id),
        ).fetchone()[0]


def erase(db: Path, memory_id: int) -> list:
    return list(knowledge_view.Knowledge(db).act(f"memory-{memory_id}", "erase"))


# ---------- the words are overwritten ----------


def test_an_erased_memory_and_its_chats_write_up_leave_no_word(data, vectors):
    db = data / "app.db"
    tokens = {
        what: token(what)
        for what in ("memory", "passage", "title", "name", "old version", "kept text")
    }
    thread_id = chat(db)
    mid = memory(
        db, f"The user's locker code is {tokens['memory']}", f"thread:{thread_id}"
    )
    doc_id = written_up(db, thread_id, tokens)
    kept_words = token("kept")
    upload = an_upload(db, f"the warranty {kept_words}")
    upload_key = documents.get(upload, db_path=db).blob_key
    assert documents.keep_text(upload, upload_key, "the warranty", db_path=db)
    kept_memory = memory(db, "The user dislikes olives", f"thread:{thread_id}")
    # before: each token where it is kept
    assert set(found(files(data), tokens)) == set(tokens)
    if (data / "app.db-wal").exists():
        assert (data / "app.db-wal").stat().st_size > 0
    vector = serialize_float32(np.resize(unit(3) * 7.25, retrieval_sqlite.EMBED_DIM))
    assert holds(data, vector)

    assert erase(db, mid) == [knowledge_view.Ref("memory", f"memory-{mid}")]

    assert found(files(data), tokens) == {}
    assert holds(data, vector) == []
    # the write-up is gone whole: its row, its tasks, its passages, its pointer
    assert documents.get(doc_id, db_path=db) is None
    assert [t for t in queue.list_tasks(db_path=db) if t.doc_id == doc_id] == []
    assert retrieval_sqlite.SQLiteBackend().chunks_for_source(doc_id) == []
    left = memory_store.list_memories(path=db)
    assert [r.id for r in left if doc_id in r.points_to] == []
    # what is not of it stays: the other memory, the upload, its bytes and its pointer;
    # the chat itself; and the chat's mark
    assert {r.id for r in left} >= {kept_memory}
    assert any(upload in r.points_to for r in left)
    assert documents.get(upload, db_path=db) is not None
    assert documents.kept_text(upload, upload_key, db_path=db) == "the warranty"
    assert len(retrieval_sqlite.SQLiteBackend().chunks_for_source(upload)) == 1
    assert set(found(files(data), {"kept": kept_words})) == {"kept"}
    assert conversations.get_thread(thread_id, db_path=db) is not None
    assert marks(db, thread_id) == 1


def test_a_corrected_memory_leaves_none_of_its_old_words(data, vectors):
    db = data / "app.db"
    old, new = token("old"), token("new")
    thread_id = chat(db)
    mid = memory(db, f"The user lives in {old}", f"thread:{thread_id}")
    assert set(found(files(data), {"old": old})) == {"old"}

    changed = knowledge_view.Knowledge(db).act(
        f"memory-{mid}", "correct", f"The user lives in {new}"
    )

    assert list(changed) == [knowledge_view.Ref("memory", f"memory-{mid}")]
    assert found(files(data), {"old": old}) == {}
    assert set(found(files(data), {"new": new})) == {"new"}
    # the chat keeps a mark, with no words: the old words are found nowhere above
    assert marks(db, thread_id) == 1


def test_a_memory_from_no_chat_erases_with_no_mark(data, vectors):
    db = data / "app.db"
    words = token("words")
    chat(db)  # a chat the memories are not from
    upload = an_upload(db, "the warranty")
    made = memory(db, f"The user's badge is {words}", "manual")
    pointer = next(
        r.id for r in memory_store.list_memories(path=db) if upload in r.points_to
    )

    erase(db, made)
    erase(db, pointer)  # a file's memory: its file is not touched

    assert found(files(data), {"words": words}) == {}
    assert memory_store.list_memories(path=db) == []
    assert documents.get(upload, db_path=db) is not None
    assert marks(db) == 0


def test_a_memory_from_a_deleted_chat_erases_its_write_up_with_no_mark(data, vectors):
    db = data / "app.db"
    tokens = {
        what: token(what)
        for what in ("memory", "passage", "title", "name", "old version", "kept text")
    }
    thread_id = chat(db)
    mid = memory(db, f"The user's code is {tokens['memory']}", f"thread:{thread_id}")
    doc_id = written_up(db, thread_id, tokens)
    assert conversations.delete_chat(thread_id, discard=True, db_path=db) == "deleted"
    # the write-up outlives the chat
    assert documents.get(doc_id, db_path=db) is not None
    assert set(found(files(data), tokens)) == set(tokens)

    erase(db, mid)

    # a chat the person no longer has takes no mark; its write-up goes whole, with
    # its pointer
    assert marks(db) == 0
    assert found(files(data), tokens) == {}
    assert documents.get(doc_id, db_path=db) is None
    assert retrieval_sqlite.SQLiteBackend().chunks_for_source(doc_id) == []
    assert memory_store.list_memories(path=db) == []


# ---------- the same chat does not teach it again ----------


DENTIST = "Sam is the user's dentist"


def thread_of(db: Path) -> conversations.Thread:
    thread = conversations.get_thread(chat(db), db_path=db)
    assert thread is not None
    return thread


def harvest(thread, report, monkeypatch, db):
    """The chat harvested again: the model's report is `report`; each memory write is
    an ADD the store makes; a fact about a person goes to a stand-in for the People
    floor; the write-up to a stand-in for ingestion. What each received."""
    got = {"people": [], "filed": []}
    monkeypatch.setattr(
        distiller,
        "structured_output",
        lambda *a, **k: distiller.Distillation.model_validate(report),
    )
    monkeypatch.setattr(
        memory_store, "decide_write", lambda *a, **k: WriteDecision(action="ADD")
    )

    def floor(thread, messages, entries, *, subject, essence, **_):
        got["people"].append(essence)
        return "silent"

    monkeypatch.setattr(distiller.people_harvest, "harvest_fact", floor)
    monkeypatch.setattr(
        distiller,
        "ingest_text",
        lambda text, **kw: got["filed"].append(text) or SimpleNamespace(doc_id="d"),
    )
    said = " ".join(t["evidence"] for t in report["takeaways"])
    distiller.distill_thread(
        thread, [Message(1, thread.thread_id, "user", said, "t")], model="m", path=db
    )
    return got


REPORT = {
    "takeaways": [
        # the erased fact, reworded, about the user
        {
            "essence": "The user's dentist is Sam",
            "evidence": "my dentist is Sam",
            "subject": "user",
        },
        # the erased fact, about the person
        {"essence": DENTIST, "evidence": "Sam is my dentist", "subject": "Sam"},
        # a fact just past the nearness: another fact
        {
            "essence": "Sam's practice is in Leeds",
            "evidence": "his practice is in Leeds",
            "subject": "Sam",
        },
        # an unrelated fact
        {
            "essence": "The user prefers tea",
            "evidence": "I prefer tea",
            "subject": "user",
        },
    ],
    "reference": {"markdown": "# Dentist\n## Conclusion\nSam is the dentist."},
}


@pytest.fixture
def near_and_far(vectors):
    known, asked = vectors
    known[DENTIST] = unit(0)
    near = memory_store.ERASED_NEAR_DISTANCE
    known["The user's dentist is Sam"] = at_distance(0, 1, near * 0.5)
    known["Sam's practice is in Leeds"] = at_distance(0, 2, near + 0.02)
    known["The user prefers tea"] = unit(5)
    return asked


@pytest.mark.parametrize("data", ["journal"], indirect=True)
def test_a_chat_does_not_teach_again_what_was_erased_from_it(
    data, near_and_far, monkeypatch
):
    db = data / "app.db"
    thread = thread_of(db)
    erase(db, memory(db, DENTIST, f"thread:{thread.thread_id}"))
    near_and_far.clear()

    got = harvest(thread, REPORT, monkeypatch, db)

    learned = {r.essence for r in memory_store.list_memories(path=db)}
    assert learned == {"The user prefers tea"}
    assert got["people"] == ["Sam's practice is in Leeds"]
    assert got["filed"] == []  # no write-up from that chat any more
    # the takeaways were embedded once, together, to be compared with the mark
    assert near_and_far[:4] == [t["essence"] for t in REPORT["takeaways"]]


@pytest.mark.parametrize("data", ["journal"], indirect=True)
def test_another_chat_may_teach_it(data, near_and_far, monkeypatch):
    db = data / "app.db"
    erased_from = thread_of(db)
    erase(db, memory(db, DENTIST, f"thread:{erased_from.thread_id}"))
    near_and_far.clear()

    got = harvest(thread_of(db), REPORT, monkeypatch, db)

    learned = {r.essence for r in memory_store.list_memories(path=db)}
    assert learned == {"The user's dentist is Sam", "The user prefers tea"}
    assert got["people"] == [DENTIST, "Sam's practice is in Leeds"]
    assert len(got["filed"]) == 1
    # a chat with no mark costs no embedding call to check: only the memory writes
    assert near_and_far == ["The user's dentist is Sam", "The user prefers tea"]


# ---------- a corrected memory stays corrected ----------


DENTIST_NOW = "Alex is the user's dentist"


def correct(db: Path, memory_id: int, words: str) -> list:
    return list(
        knowledge_view.Knowledge(db).act(f"memory-{memory_id}", "correct", words)
    )


def mark_vectors(db: Path) -> list[bytes]:
    with closing(sqlite3.connect(db)) as con:
        return [r[0] for r in con.execute("SELECT embedding FROM erased_memories")]


@pytest.mark.parametrize("data", ["journal"], indirect=True)
def test_a_chat_does_not_teach_again_the_words_corrected_from_it(
    data, near_and_far, monkeypatch
):
    db = data / "app.db"
    thread = thread_of(db)
    tokens = {
        what: token(what)
        for what in ("memory", "passage", "title", "name", "old version", "kept text")
    }
    mid = memory(db, DENTIST, f"thread:{thread.thread_id}")
    doc_id = written_up(db, thread.thread_id, tokens)

    assert correct(db, mid, DENTIST_NOW) == [
        knowledge_view.Ref("memory", f"memory-{mid}")
    ]

    # the mark holds the vector of the old words, not of the new ones
    assert mark_vectors(db) == [serialize_float32(unit(0))]
    # the chat's write-up, which holds the old words, is gone whole
    assert documents.get(doc_id, db_path=db) is None
    assert retrieval_sqlite.SQLiteBackend().chunks_for_source(doc_id) == []
    assert found(files(data), tokens) == {}
    [corrected] = memory_store.list_memories(path=db)
    near_and_far.clear()

    got = harvest(thread, REPORT, monkeypatch, db)

    left = {r.id: r for r in memory_store.list_memories(path=db)}
    assert {r.essence for r in left.values()} == {DENTIST_NOW, "The user prefers tea"}
    assert left[mid] == corrected  # the corrected memory as it was
    assert got["people"] == ["Sam's practice is in Leeds"]
    assert got["filed"] == []  # no write-up from that chat any more


def test_a_corrected_memory_keeps_its_chat(data, vectors):
    # a later correction or erase of it marks the same chat again
    db = data / "app.db"
    thread_id = chat(db)
    mid = memory(db, "The user lives in Leeds", f"thread:{thread_id}")

    correct(db, mid, "The user lives in York")
    [record] = memory_store.list_memories(path=db)
    assert record.source_trace_id == f"thread:{thread_id}"
    correct(db, mid, "The user lives in Hull")
    erase(db, mid)

    assert marks(db, thread_id) == 3


def test_a_memory_from_no_chat_corrects_with_no_mark(data, vectors):
    db = data / "app.db"
    chat(db)  # a chat the memory is not from
    made = memory(db, "The user's badge is red", "manual")

    correct(db, made, "The user's badge is blue")

    assert [r.essence for r in memory_store.list_memories(path=db)] == [
        "The user's badge is blue"
    ]
    assert marks(db) == 0


def test_a_memory_from_a_deleted_chat_corrects_its_write_up_away_with_no_mark(
    data, vectors
):
    db = data / "app.db"
    tokens = {
        what: token(what)
        for what in ("memory", "passage", "title", "name", "old version", "kept text")
    }
    thread_id = chat(db)
    mid = memory(db, f"The user's code is {tokens['memory']}", f"thread:{thread_id}")
    doc_id = written_up(db, thread_id, tokens)
    assert conversations.delete_chat(thread_id, discard=True, db_path=db) == "deleted"
    assert documents.get(doc_id, db_path=db) is not None

    correct(db, mid, "The user's code is 5678")

    # a chat the person no longer has takes no mark; its write-up, which holds the
    # old words, goes whole
    assert marks(db) == 0
    assert [r.essence for r in memory_store.list_memories(path=db)] == [
        "The user's code is 5678"
    ]
    assert found(files(data), tokens) == {}
    assert documents.get(doc_id, db_path=db) is None


@pytest.mark.parametrize("data", ["journal"], indirect=True)
def test_a_refused_correction_leaves_no_mark(data, vectors):
    db = data / "app.db"
    thread_id = chat(db)
    mid = memory(db, "The user lives in Leeds", f"thread:{thread_id}")
    memory(db, "The user lives in York", f"thread:{thread_id}")
    [record] = [r for r in memory_store.list_memories(path=db) if r.id == mid]

    with pytest.raises(BadRequest, match="unchanged"):
        correct(db, mid, "The user lives in Leeds")
    with pytest.raises(Conflict, match="exists"):
        correct(db, mid, "The user lives in York")
    # refused by the store: words another memory says, a version no longer there
    assert not memory_store.edit_memory(record, "The user lives in York", path=db)
    memory_store.edit_memory(record, "The user lives in Hull", path=db)
    assert marks(db, thread_id) == 1
    assert not memory_store.edit_memory(record, "The user lives in Bath", path=db)

    assert marks(db, thread_id) == 1


@pytest.mark.parametrize("data", ["journal"], indirect=True)
def test_a_correction_mark_goes_with_its_chat(data, vectors):
    db = data / "app.db"
    thread_id = chat(db)
    mid = memory(db, "The user lives in Leeds", f"thread:{thread_id}")
    correct(db, mid, "The user lives in York")
    assert marks(db, thread_id) == 1

    assert conversations.delete_chat(thread_id, discard=True, db_path=db) == "deleted"

    assert marks(db) == 0


@pytest.mark.parametrize("data", ["journal"], indirect=True)
def test_a_correction_stands_when_the_write_up_can_not_be_erased(
    data, vectors, monkeypatch, caplog
):
    db = data / "app.db"
    thread_id = chat(db)
    mid = memory(db, "The user lives in Leeds", f"thread:{thread_id}")

    def fails(self, thread_id):
        raise RuntimeError("the disk is gone")

    monkeypatch.setattr(knowledge_view.Knowledge, "_erase_write_up", fails)

    assert correct(db, mid, "The user lives in York") == [
        knowledge_view.Ref("memory", f"memory-{mid}")
    ]

    [record] = memory_store.list_memories(path=db)
    assert record.essence == "The user lives in York"
    assert marks(db, thread_id) == 1
    assert f"the chat's write-up of corrected memory {mid} could not be erased" in (
        caplog.text
    )


# ---------- a step after the erase fails ----------


@pytest.mark.parametrize("data", ["write-ahead log"], indirect=True)
def test_an_erase_stands_when_the_log_can_not_be_emptied(data, vectors, caplog):
    # Another connection reading keeps the write-ahead log from being emptied: the
    # memory is erased all the same and its ref answered; what is left is logged as an
    # error, and goes at the next erase that finishes.
    db = data / "app.db"
    words = token("words")
    thread_id = chat(db)
    mid = memory(db, f"The user's badge is {words}", f"thread:{thread_id}")
    reader = sqlite3.connect(db)
    reader.execute("BEGIN")
    reader.execute("SELECT COUNT(*) FROM memories").fetchall()  # a read under way

    assert erase(db, mid) == [knowledge_view.Ref("memory", f"memory-{mid}")]

    assert memory_store.list_memories(path=db) == []
    assert marks(db, thread_id) == 1
    said = f"the write-ahead log of erased memory {mid} could not be erased"
    assert said in caplog.text
    assert found(files(data), {"words": words})  # still in the log
    reader.rollback()
    reader.close()
    erase(db, memory(db, "The user dislikes olives", "manual"))
    assert found(files(data), {"words": words}) == {}
