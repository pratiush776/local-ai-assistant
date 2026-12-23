"""SQLite backend: FTS5 `bm25()` (real Okapi BM25, the reason ParadeDB existed)
for the keyword lane + sqlite-vec brute-force cosine KNN for the vector lane,
fused app-side with RRF. In-process, no server, near-zero idle memory, permissive
licence. Brute-force is exact and correct at a personal-corpus scale (Unit 3).

Three tables share one rowid:
  chunks       canonical (chunk_id ↔ rowid ↔ source, text)
  chunks_fts   FTS5 over text (porter stemmer), keyed by the same rowid
  vec_chunks   sqlite-vec vec0 embeddings, keyed by the same rowid
so the two lanes return rowids and we fuse, then map rowid -> (chunk_id, text).

Connections are thread-local (see _get_conn): a SQLite connection is not safe to
share across threads, so each thread gets its own, opened once and reused. That
keeps reuse safe AND pays the ~14 ms connect+extension-load only once per thread.
WAL + busy_timeout ready the file for the concurrent reads/writes that background
jobs (Unit 9) and multi-client access (Unit 10) will bring.

A deleted chunk leaves no words in the file: what a connection deletes is overwritten
with zeros (``secure_delete``), the keyword index drops a deleted passage's terms at
once (FTS5 ``secure-delete``) rather than marking them deleted, and sqlite-vec zeroes a
deleted vector. `checkpoint` empties the write-ahead log of the old pages.
"""

import hashlib
import re
import sqlite3
import threading
from collections.abc import Callable
from pathlib import Path

import numpy as np
import sqlite_vec
from sqlite_vec import serialize_float32

from .base import Contextualize, OnPrepared, PreparedDoc, Sanitize

DB_PATH = Path("data/rag.db")
EMBED_DIM = 768  # nomic-embed-text; L2-normalized, so cosine == this metric

_local = threading.local()  # holds one connection per thread


def _ensure_schema(conn: sqlite3.Connection) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS chunks ("
        "chunk_id TEXT UNIQUE NOT NULL, source TEXT NOT NULL, text TEXT NOT NULL, "
        "context TEXT NOT NULL DEFAULT '')"
    )
    # additive migration: `context` holds the K2 label prepended to the SEARCHABLE text
    # (embedding + keyword index); `text` stays the original passage that we show/cite.
    cols = {r[1] for r in conn.execute("PRAGMA table_info(chunks)")}
    if "context" not in cols:
        conn.execute("ALTER TABLE chunks ADD COLUMN context TEXT NOT NULL DEFAULT ''")
    conn.execute(
        "CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5("
        "chunk_id UNINDEXED, text, tokenize='porter unicode61')"
    )
    # kept in the index's own config: a deleted passage's terms are removed from the
    # index, not left in it under a delete marker until segments merge. Written once:
    # the index keeps it, and a write at every connection made a thread that only
    # reads wait on the writer.
    if not conn.execute(
        "SELECT 1 FROM chunks_fts_config WHERE k = 'secure-delete' AND v = 1"
    ).fetchone():
        conn.execute(
            "INSERT INTO chunks_fts(chunks_fts, rank) VALUES('secure-delete', 1)"
        )
    conn.commit()
    conn.execute(
        "CREATE VIRTUAL TABLE IF NOT EXISTS vec_chunks USING vec0("
        f"embedding float[{EMBED_DIM}] distance_metric=cosine)"
    )


def _get_conn() -> sqlite3.Connection:
    """This thread's connection, opened once and cached. check_same_thread stays
    True (its default): it's the guard that catches a connection used off its own
    thread — thread-local makes sure that never happens while reusing the handle."""
    conn = getattr(_local, "conn", None)
    if conn is None:
        DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(DB_PATH)
        conn.enable_load_extension(True)
        sqlite_vec.load(conn)
        conn.enable_load_extension(False)
        conn.execute("PRAGMA journal_mode=WAL")  # readers don't block the writer
        conn.execute("PRAGMA busy_timeout=5000")  # a late writer waits, not errors
        conn.execute("PRAGMA secure_delete=ON")  # deleted text is overwritten
        _ensure_schema(conn)
        _local.conn = conn
    return conn


def _fts_query(question: str) -> str:
    """Turn a natural question into a safe FTS5 MATCH expression: quote each word
    token (so punctuation/apostrophes can't break the syntax) and OR them, so any
    term can match. Porter stemming still applies inside the quoted terms."""
    terms = re.findall(r"\w+", question.lower())
    return " OR ".join(f'"{t}"' for t in terms)


class SQLiteBackend:
    def hybrid_retrieve(
        self, question: str, k: int, scope: set[str] | None = None
    ) -> list[tuple[str, str, float]]:
        from assistant.knowledge import rag  # lazy: avoids a circular import at load

        rrf_k = rag.RRF_K
        qvec = serialize_float32(rag.embed([question], "search_query")[0])
        conn = _get_conn()

        # K3 scope (hard wall): resolve the rowids of passages whose document is in
        # scope, and constrain BOTH lanes to them. An empty or all-miss scope means
        # there is nothing to search -> return nothing (never fall back to a full search).
        rid_sql, rid_params = "", ()
        if scope is not None:
            if not scope:
                return []
            marks = ",".join("?" * len(scope))
            scope_rowids = [
                rid
                for (rid,) in conn.execute(
                    f"SELECT rowid FROM chunks WHERE source IN ({marks})", tuple(scope)
                )
            ]
            if not scope_rowids:
                return []
            rid_sql = f" AND rowid IN ({','.join('?' * len(scope_rowids))})"
            rid_params = tuple(scope_rowids)

        # vector lane: brute-force cosine KNN -> rowid ranked by distance. A scoped KNN
        # must use the `k = ?` constraint, not LIMIT: a single-id `rowid IN (?)` gets
        # rewritten to `=`, which hides the LIMIT from vec0's knn planner.
        if scope is None:
            vec = conn.execute(
                "SELECT rowid, distance FROM vec_chunks "
                "WHERE embedding MATCH ? ORDER BY distance LIMIT ?",
                (qvec, k),
            ).fetchall()
        else:
            vec = conn.execute(
                f"SELECT rowid, distance FROM vec_chunks "
                f"WHERE embedding MATCH ? AND k = ?{rid_sql} ORDER BY distance",
                (qvec, k, *rid_params),
            ).fetchall()
        # keyword lane: FTS5 real BM25 -> rowid ranked (bm25 is negative, asc = best)
        kw_rows = []
        match = _fts_query(question)
        if match:
            kw_rows = conn.execute(
                f"SELECT rowid, bm25(chunks_fts) AS s FROM chunks_fts "
                f"WHERE chunks_fts MATCH ?{rid_sql} ORDER BY s LIMIT ?",
                (match, *rid_params, k),
            ).fetchall()

        # --- app-side RRF: 1/(rrf_k + rank) summed across the lanes it appears in ---
        rrf: dict[int, float] = {}
        for rank, (rid, _) in enumerate(vec, start=1):
            rrf[rid] = rrf.get(rid, 0.0) + 1.0 / (rrf_k + rank)
        for rank, (rid, _) in enumerate(kw_rows, start=1):
            rrf[rid] = rrf.get(rid, 0.0) + 1.0 / (rrf_k + rank)

        top = sorted(rrf.items(), key=lambda x: x[1], reverse=True)[:k]
        if not top:
            return []
        rowids = [rid for rid, _ in top]
        qmarks = ",".join("?" * len(rowids))
        meta = {
            rid: (cid, text)
            for rid, cid, text in conn.execute(
                f"SELECT rowid, chunk_id, text FROM chunks WHERE rowid IN ({qmarks})",
                rowids,
            )
        }
        return [(meta[rid][0], meta[rid][1], score) for rid, score in top]

    def ingest(
        self,
        path: str,
        source_label: str | None = None,
        on_progress: Callable[[str, int, int], None] | None = None,
        on_prepared: OnPrepared | None = None,
        contextualize: Contextualize | None = None,
        sanitize: Sanitize | None = None,
    ) -> dict:
        # here: it takes a second or more, and only a new file needs it, not a search
        from docling.chunking import (
            HybridChunker,  # type: ignore[reportPrivateImportUsage]
        )
        from docling.document_converter import DocumentConverter

        from assistant.knowledge import rag

        def report(stage: str, done: int, total: int) -> None:
            if on_progress is not None:
                on_progress(stage, done, total)

        # `src` is the chunk's stable identity (doc_id from the worker, else the path).
        # chunk_id is DOC-SCOPED (salted with src) so two documents keep their own
        # copy of a shared passage (K0.2 "keep both"), and re-ingest stays idempotent
        # per document.
        src = source_label if source_label is not None else path
        report("parsing", 0, 0)  # Docling layout parse — the slow step for a PDF
        doc = DocumentConverter().convert(path).document
        chunker = HybridChunker()
        rows = []
        for ch in chunker.chunk(doc):
            text = chunker.contextualize(chunk=ch)
            if (
                sanitize is not None
            ):  # C9: neutralise injection scaffolding before storing
                text = sanitize(text)
            cid = hashlib.sha256(f"{src}\x00{text}".encode()).hexdigest()[:16]
            rows.append((cid, src, text))

        # K2 contextual label: a per-passage prefix (the doc's title) added to the text
        # we EMBED + keyword-index, so a passage is findable by its document's identity.
        # chunk_id stays keyed on the ORIGINAL passage, and `text` (shown/cited) is
        # untouched. No hook (CLI/eval) or an empty label => indexed exactly as before.
        passages = [t for _, _, t in rows]
        labels = contextualize(passages) if contextualize is not None else []
        if len(labels) != len(rows):
            labels = [""] * len(rows)
        search_texts = [
            f"{lab}\n{txt}" if lab else txt for lab, txt in zip(labels, passages)
        ]
        report("embedding", 0, len(rows))  # total chunks now known
        # ingestion is batch work nobody waits on: labelled background for the gateway
        vecs = rag.embed(search_texts, "search_document", lane="background")

        # Between embed and store: let the worker title + detect conflicts and decide
        # whether to commit. False HOLDS — nothing is stored (the K0.2 conflict seam).
        if on_prepared is not None:
            prepared = PreparedDoc(
                rows=rows, vecs=vecs, text="\n\n".join(t for _, _, t in rows)
            )
            if on_prepared(prepared) is False:
                return {"inserted": 0, "deleted": 0, "total": 0, "held": True}
        report("storing", 0, len(rows))

        conn = _get_conn()
        # Atomic index write across the three-table seam. All of this document's rows in
        # chunks + chunks_fts + vec_chunks commit together or not at all: a mid-write failure
        # (e.g. an embedding-dim error on the vec insert) must never leave text/keyword rows
        # behind with no vector. The connection is thread-local and REUSED, so a partial write
        # left uncommitted would otherwise be flushed by the NEXT document's commit — hence the
        # entry rollback (clears any legacy dangling txn) + `with conn:` (commit on success,
        # roll the whole document back on any exception).
        conn.rollback()
        with conn:
            before = conn.execute("SELECT count(*) FROM chunks").fetchone()[0]
            for (cid, src, text), lab, stext, v in zip(
                rows, labels, search_texts, vecs
            ):
                cur = conn.execute(
                    "INSERT OR IGNORE INTO chunks(chunk_id, source, text, context) "
                    "VALUES (?,?,?,?)",
                    (cid, src, text, lab),
                )
                if cur.rowcount == 1:  # a genuinely new chunk
                    rid = cur.lastrowid
                    # keyword index + embedding both get the label-prefixed text (stext);
                    # the plain `text` column keeps the original passage for display/citation
                    conn.execute(
                        "INSERT INTO chunks_fts(rowid, chunk_id, text) VALUES (?,?,?)",
                        (rid, cid, stext),
                    )
                    conn.execute(
                        "INSERT INTO vec_chunks(rowid, embedding) VALUES (?,?)",
                        (rid, serialize_float32(v)),
                    )
            after = conn.execute("SELECT count(*) FROM chunks").fetchone()[0]

            # stale sweep: drop this document's chunks that are no longer present
            current = {cid for cid, _, _ in rows}
            stale = [
                rid
                for rid, cid in conn.execute(
                    "SELECT rowid, chunk_id FROM chunks WHERE source=?", (src,)
                )
                if cid not in current
            ]
            for rid in stale:
                conn.execute("DELETE FROM chunks WHERE rowid=?", (rid,))
                conn.execute("DELETE FROM chunks_fts WHERE rowid=?", (rid,))
                conn.execute("DELETE FROM vec_chunks WHERE rowid=?", (rid,))
        return {
            "inserted": after - before,
            "deleted": len(stale),
            "total": after - len(stale),
            "held": False,
        }

    def wipe(self) -> int:
        conn = _get_conn()
        n = conn.execute("SELECT count(*) FROM chunks").fetchone()[0]
        conn.execute("DELETE FROM chunks")
        conn.execute("DELETE FROM chunks_fts")
        conn.execute("DELETE FROM vec_chunks")
        conn.commit()
        return n

    def forget(self, source: str) -> int:
        conn = _get_conn()
        rids = [
            rid
            for (rid,) in conn.execute(
                "SELECT rowid FROM chunks WHERE source=?", (source,)
            )
        ]
        for rid in rids:
            conn.execute("DELETE FROM chunks WHERE rowid=?", (rid,))
            conn.execute("DELETE FROM chunks_fts WHERE rowid=?", (rid,))
            conn.execute("DELETE FROM vec_chunks WHERE rowid=?", (rid,))
        conn.commit()
        return len(rids)

    def checkpoint(self) -> None:
        """Copy the write-ahead log into the database and empty it
        (``wal_checkpoint(TRUNCATE)``), so no page of a deleted chunk is left in it.
        RuntimeError when another connection kept that from finishing."""
        busy, _, _ = _get_conn().execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
        if busy:
            raise RuntimeError("the write-ahead log could not be emptied")

    def iter_vectors(self) -> list[tuple[str, str, np.ndarray]]:
        conn = _get_conn()
        rows = conn.execute(
            "SELECT c.source, c.chunk_id, v.embedding FROM chunks c "
            "JOIN vec_chunks v ON c.rowid = v.rowid"
        ).fetchall()
        return [
            (src, cid, np.frombuffer(emb, dtype=np.float32)) for src, cid, emb in rows
        ]

    def list_sources(self) -> list[tuple[str, int]]:
        conn = _get_conn()
        return conn.execute(
            "SELECT source, count(*) FROM chunks GROUP BY source ORDER BY source"
        ).fetchall()

    def chunks_for_source(self, source: str) -> list[tuple[str, str]]:
        conn = _get_conn()
        return conn.execute(
            "SELECT chunk_id, text FROM chunks WHERE source=? ORDER BY chunk_id",
            (source,),
        ).fetchall()

    def sources_for_chunks(self, cids: list[str]) -> dict[str, str]:
        if not cids:
            return {}
        conn = _get_conn()
        qmarks = ",".join("?" * len(cids))
        rows = conn.execute(
            f"SELECT chunk_id, source FROM chunks WHERE chunk_id IN ({qmarks})", cids
        ).fetchall()
        return {cid: src for cid, src in rows}
