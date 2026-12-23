"""Thread-safety of the SQLite backend's thread-local connection cache.

Hermetic: a temp DB, fake embeddings (no model server), seeded without Docling. Proves
each thread gets its own connection, concurrent reads are safe, and reads+writes
overlap without 'database is locked' (WAL + busy_timeout).
"""

import threading

import numpy as np
import pytest
from docling import chunking, document_converter
from sqlite_vec import serialize_float32

from assistant.retrieval import sqlite as sq

DIM = sq.EMBED_DIM


def _unit_vec(i: int) -> list[float]:
    v = [0.0] * DIM
    v[i % DIM] = 1.0
    return v


def _seed(conn, n: int = 6) -> None:
    for i in range(n):
        cur = conn.execute(
            "INSERT INTO chunks(chunk_id, source, text) VALUES (?,?,?)",
            (f"c{i}", f"file{i % 2}.txt", f"chunk {i} about vacation and dentist"),
        )
        rid = cur.lastrowid
        conn.execute(
            "INSERT INTO chunks_fts(rowid, chunk_id, text) VALUES (?,?,?)",
            (rid, f"c{i}", f"chunk {i} about vacation and dentist"),
        )
        conn.execute(
            "INSERT INTO vec_chunks(rowid, embedding) VALUES (?,?)",
            (rid, serialize_float32(_unit_vec(i))),
        )
    conn.commit()


@pytest.fixture
def backend(tmp_path, monkeypatch):
    # isolate: temp DB file + a fresh thread-local store so nothing touches data/rag.db
    monkeypatch.setattr(sq, "DB_PATH", tmp_path / "rag.db")
    monkeypatch.setattr(sq, "_local", threading.local())
    # fake embed so hybrid_retrieve never calls a model
    from assistant.knowledge import rag

    qv = np.array(_unit_vec(0), dtype="float32")
    monkeypatch.setattr(
        rag, "embed", lambda texts, prefix, **_: np.array([qv for _ in texts])
    )
    _seed(sq._get_conn())
    return sq.SQLiteBackend()


def test_thread_local_gives_each_thread_its_own_connection(backend):
    seen: dict[int, int] = {}

    def grab():
        seen[threading.get_ident()] = id(sq._get_conn())

    threads = [threading.Thread(target=grab) for _ in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    # distinct connection object per thread...
    assert len(set(seen.values())) == 5
    # ...and the same connection is reused within one thread
    assert id(sq._get_conn()) == id(sq._get_conn())


class _FakeChunk:
    def __init__(self, text: str) -> None:
        self.text = text


class _FakeChunker:
    def __init__(self, texts: list[str]) -> None:
        self._texts = texts

    def chunk(self, doc):
        return [_FakeChunk(t) for t in doc]

    def contextualize(self, chunk):
        return chunk.text


class _FakeConverter:
    def __init__(self, texts: list[str]) -> None:
        self._texts = texts

    def convert(self, path):
        return type("R", (), {"document": self._texts})()


def _reads(monkeypatch, texts: list[str]) -> None:
    """Every file has these passages."""
    monkeypatch.setattr(
        document_converter, "DocumentConverter", lambda: _FakeConverter(texts)
    )
    monkeypatch.setattr(chunking, "HybridChunker", lambda: _FakeChunker(texts))


def test_context_label_rides_the_search_index_not_the_shown_text(backend, monkeypatch):
    # fake the parser/splitter so no Docling runs; two passages whose bodies never say
    # "Aetna" — only the context label does.
    bodies = ["primary care visit copay thirty", "emergency room copay two fifty"]
    _reads(monkeypatch, bodies)
    from assistant.knowledge import rag

    qv = np.array(_unit_vec(0), dtype="float32")
    embedded: dict[str, list[str]] = {}
    lanes: list[str | None] = []

    def fake_embed(texts, prefix, **labels):
        embedded["texts"] = list(texts)
        lanes.append(labels.get("lane"))
        return np.array([qv for _ in texts])

    monkeypatch.setattr(rag, "embed", fake_embed)

    backend.ingest(
        "fake.pdf",
        source_label="docAetna",
        contextualize=lambda passages: ["Aetna Gold PPO policy"] * len(passages),
    )

    conn = sq._get_conn()
    stored = conn.execute(
        "SELECT text, context FROM chunks WHERE source='docAetna'"
    ).fetchall()
    assert len(stored) == 2
    # the SHOWN/cited text is the untouched passage — the label is NOT in it
    assert all("Aetna" not in text for text, _ in stored)
    assert all(ctx == "Aetna Gold PPO policy" for _, ctx in stored)
    # the EMBEDDED text carried the label (prefixed)
    assert all(t.startswith("Aetna Gold PPO policy") for t in embedded["texts"])
    # ...and ingestion says nobody is waiting on that embedding call
    assert lanes == ["background"]
    # ...and so does the keyword index: a search for a label-only word finds both
    hits = conn.execute(
        "SELECT count(*) FROM chunks_fts WHERE chunks_fts MATCH 'Aetna'"
    ).fetchone()[0]
    assert hits == 2


def _counts(conn) -> tuple[int, int, int]:
    return tuple(
        conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
        for t in ("chunks", "chunks_fts", "vec_chunks")
    )


def test_index_write_is_atomic_across_the_three_tables(tmp_path, monkeypatch):
    # A failure during the vector insert must roll the WHOLE document back — never leave
    # text/keyword rows with no vector — AND leave the reused connection clean, so the next
    # ingest (failed-then-retried) lands exactly one complete document in all three indexes.
    monkeypatch.setattr(sq, "DB_PATH", tmp_path / "rag.db")
    monkeypatch.setattr(sq, "_local", threading.local())
    _reads(monkeypatch, ["alpha", "beta"])
    from assistant.knowledge import rag

    qv = np.array(_unit_vec(0), dtype="float32")
    monkeypatch.setattr(
        rag, "embed", lambda texts, prefix, **_: np.array([qv for _ in texts])
    )
    backend = sq.SQLiteBackend()

    # first ingest: vector serialisation blows up mid-write (the embedding-dim failure)
    boom = {"fire": True}
    real = sq.serialize_float32
    monkeypatch.setattr(
        sq,
        "serialize_float32",
        lambda v: (
            (_ for _ in ()).throw(ValueError("dim mismatch"))
            if boom["fire"]
            else real(v)
        ),
    )
    with pytest.raises(ValueError):
        backend.ingest("a.pdf", source_label="docA")

    conn = sq._get_conn()
    assert _counts(conn) == (0, 0, 0)  # rolled back whole — no partial rows anywhere

    # the connection is clean, so a later successful ingest commits one complete document
    boom["fire"] = False
    backend.ingest("b.pdf", source_label="docB")
    assert _counts(conn) == (2, 2, 2)  # text == keyword == vector, no orphans


def test_scope_hard_wall_restricts_the_search_to_those_documents(backend):
    # _seed splits 6 chunks across file0.txt (c0,c2,c4) and file1.txt (c1,c3,c5).
    f0 = {f"c{i}" for i in range(6) if i % 2 == 0}
    f1 = {f"c{i}" for i in range(6) if i % 2 == 1}

    # no scope -> the search sees both documents
    all_cids = {cid for cid, _, _ in backend.hybrid_retrieve("vacation dentist", 10)}
    assert all_cids & f0 and all_cids & f1

    # scope to one document -> only that document's passages can come back
    scoped = {
        cid
        for cid, _, _ in backend.hybrid_retrieve("vacation dentist", 10, {"file0.txt"})
    }
    assert scoped and scoped <= f0

    scoped1 = {
        cid
        for cid, _, _ in backend.hybrid_retrieve("vacation dentist", 10, {"file1.txt"})
    }
    assert scoped1 and scoped1 <= f1

    # a scope with no matching documents, or an empty scope, searches nothing
    assert backend.hybrid_retrieve("vacation dentist", 10, {"ghost.txt"}) == []
    assert backend.hybrid_retrieve("vacation dentist", 10, set()) == []


def test_scope_to_a_single_passage_document(backend):
    # regression: a scope resolving to ONE passage (one rowid) must still work — a
    # single-id rowid filter needs the vector lane's `k = ?` form, not LIMIT.
    conn = sq._get_conn()
    cur = conn.execute(
        "INSERT INTO chunks(chunk_id, source, text) VALUES (?,?,?)",
        ("solo", "solo.txt", "a lone passage about vacation"),
    )
    rid = cur.lastrowid
    conn.execute(
        "INSERT INTO chunks_fts(rowid, chunk_id, text) VALUES (?,?,?)",
        (rid, "solo", "a lone passage about vacation"),
    )
    conn.execute(
        "INSERT INTO vec_chunks(rowid, embedding) VALUES (?,?)",
        (rid, serialize_float32(_unit_vec(2))),
    )
    conn.commit()
    hits = backend.hybrid_retrieve("vacation", 10, {"solo.txt"})
    assert {cid for cid, _, _ in hits} == {"solo"}


def test_forget_removes_only_that_sources_chunks(backend):
    # _seed writes 6 chunks split across file0.txt (c0,c2,c4) and file1.txt (c1,c3,c5)
    assert backend.forget("file0.txt") == 3  # returns how many it removed
    conn = sq._get_conn()
    remaining = {s for (s,) in conn.execute("SELECT DISTINCT source FROM chunks")}
    assert remaining == {"file1.txt"}  # the other document is untouched
    # the parallel fts + vec rows went with them (no orphans left behind)
    assert conn.execute("SELECT count(*) FROM chunks").fetchone()[0] == 3
    assert conn.execute("SELECT count(*) FROM chunks_fts").fetchone()[0] == 3
    assert conn.execute("SELECT count(*) FROM vec_chunks").fetchone()[0] == 3
    assert backend.forget("nope.txt") == 0  # unknown source -> no-op


def test_concurrent_retrieval_is_safe(backend):
    errors: list[str] = []
    counts: list[int] = []

    def worker():
        try:
            for _ in range(25):
                counts.append(len(backend.hybrid_retrieve("vacation dentist", 5)))
        except Exception as e:  # noqa: BLE001 - any threading error should fail the test
            errors.append(repr(e))

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert not errors, errors
    assert counts and all(c > 0 for c in counts)


def test_reads_and_writes_overlap_without_lock_errors(backend):
    errors: list[str] = []
    stop = threading.Event()

    def writer():
        i = 100
        try:
            while not stop.is_set():
                conn = sq._get_conn()
                cur = conn.execute(
                    "INSERT OR IGNORE INTO chunks(chunk_id, source, text) VALUES (?,?,?)",
                    (f"w{i}", "w.txt", f"written {i} vacation"),
                )
                if cur.rowcount == 1:
                    rid = cur.lastrowid
                    conn.execute(
                        "INSERT INTO chunks_fts(rowid, chunk_id, text) VALUES (?,?,?)",
                        (rid, f"w{i}", f"written {i} vacation"),
                    )
                    conn.execute(
                        "INSERT INTO vec_chunks(rowid, embedding) VALUES (?,?)",
                        (rid, serialize_float32(_unit_vec(1))),
                    )
                conn.commit()
                i += 1
        except Exception as e:  # noqa: BLE001
            errors.append(repr(e))

    def reader():
        try:
            for _ in range(50):
                backend.hybrid_retrieve("vacation", 5)
        except Exception as e:  # noqa: BLE001
            errors.append(repr(e))

    w = threading.Thread(target=writer)
    readers = [threading.Thread(target=reader) for _ in range(4)]
    w.start()
    for r in readers:
        r.start()
    for r in readers:
        r.join()
    stop.set()
    w.join()

    assert not errors, errors
