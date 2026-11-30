"""ParadeDB backend: Postgres with pgvector (cosine KNN) + pg_search (real BM25),
fused with RRF inside one SQL round-trip. This is the original rag.py retrieval
code, moved behind the RetrievalBackend seam unchanged. Best for a hosted/large
corpus where DB-side fusion and an HNSW index earn their keep.

Needs the ParadeDB container on :5432. `pg_search` is AGPL (see memory).
"""

import hashlib
from collections.abc import Callable

import psycopg
from docling.chunking import HybridChunker  # type: ignore[reportPrivateImportUsage]
from docling.document_converter import DocumentConverter
from pgvector.psycopg import register_vector

from .base import Contextualize, OnPrepared, PreparedDoc, Sanitize

DSN = "postgresql://postgres:rag@localhost:5432/postgres"


class ParadeDBBackend:
    def hybrid_retrieve(
        self, question: str, k: int, scope: set[str] | None = None
    ) -> list[tuple[str, str, float]]:
        from assistant.knowledge import rag  # lazy: avoids a circular import at load

        # K3 scope (hard wall): restrict both lanes to passages whose document is in
        # scope. An empty scope means nothing to search.
        if scope is not None and not scope:
            return []
        vec_where = "WHERE source = ANY(%(scope)s)" if scope else ""
        kw_and = "AND source = ANY(%(scope)s)" if scope else ""
        SQL = f"""
WITH vec AS (
    SELECT chunk_id, ROW_NUMBER() OVER (ORDER BY embedding <=> %(q)s) rank
    FROM chunks {vec_where} ORDER BY embedding <=> %(q)s LIMIT %(k)s
),kw AS (
    SELECT chunk_id, ROW_NUMBER() OVER (ORDER BY paradedb.score(chunk_id) DESC) rank
    FROM chunks WHERE chunk_id @@@ paradedb.match('search_text', %(t)s) {kw_and} LIMIT %(k)s
)
SELECT c.chunk_id, c.text,
    COALESCE(1.0/(%(rrf_k)s+vec.rank),0) + COALESCE(1.0/(%(rrf_k)s+kw.rank),0) AS rrf
FROM vec FULL OUTER JOIN kw USING (chunk_id)
JOIN chunks c ON c.chunk_id = COALESCE(vec.chunk_id, kw.chunk_id)
ORDER BY rrf DESC LIMIT %(k)s;
"""
        query_vector = rag.embed([question], "search_query")[0]
        params = {"q": query_vector, "t": question, "rrf_k": rag.RRF_K, "k": k}
        if scope:
            params["scope"] = list(scope)
        with psycopg.connect(DSN) as conn:
            register_vector(conn)
            rows = conn.execute(SQL, params).fetchall()
        return [(cid, text, float(rrf)) for cid, text, rrf in rows]

    def ingest(
        self,
        path: str,
        source_label: str | None = None,
        on_progress: Callable[[str, int, int], None] | None = None,
        on_prepared: OnPrepared | None = None,
        contextualize: Contextualize | None = None,
        sanitize: Sanitize | None = None,
    ) -> dict:
        from assistant.knowledge import rag

        def report(stage: str, done: int, total: int) -> None:
            if on_progress is not None:
                on_progress(stage, done, total)

        # doc-scoped chunk id (salted with the stable identity); see SQLiteBackend.
        src = source_label if source_label is not None else path
        report("parsing", 0, 0)
        doc = DocumentConverter().convert(path).document
        chunker = HybridChunker()
        chunks = list(chunker.chunk(doc))

        rows = []
        for ch in chunks:
            text = chunker.contextualize(chunk=ch)
            if (
                sanitize is not None
            ):  # C9: neutralise injection scaffolding before storing
                text = sanitize(text)
            cid = hashlib.sha256(f"{src}\x00{text}".encode()).hexdigest()[:16]
            rows.append((cid, src, text))

        # K2 contextual label (see SQLiteBackend): prepend the doc title to the EMBEDDED
        # + BM25-indexed text (`search_text`); keep `text` original for display/citation.
        passages = [t for _, _, t in rows]
        labels = contextualize(passages) if contextualize is not None else []
        if len(labels) != len(rows):
            labels = [""] * len(rows)
        search_texts = [
            f"{lab}\n{txt}" if lab else txt for lab, txt in zip(labels, passages)
        ]
        report("embedding", 0, len(rows))

        with psycopg.connect(DSN, autocommit=True) as conn:
            register_vector(conn)
            conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
            conn.execute("CREATE EXTENSION IF NOT EXISTS pg_search")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS chunks (
                chunk_id text PRIMARY KEY,
                source text NOT NULL,
                text text NOT NULL,
                context text NOT NULL DEFAULT '',
                search_text text NOT NULL DEFAULT '',
                embedding vector(768)
                )
        """)
            # ingestion is batch work nobody waits on: labelled background
            vecs = rag.embed(search_texts, "search_document", lane="background")
            if on_prepared is not None:
                prepared = PreparedDoc(
                    rows=rows, vecs=vecs, text="\n\n".join(t for _, _, t in rows)
                )
                if on_prepared(prepared) is False:
                    return {"inserted": 0, "deleted": 0, "total": 0, "held": True}
            before = conn.execute("SELECT count(*) FROM chunks").fetchone()[0]  # type: ignore[reportPrivateImportUsage]
            with conn.cursor() as cur:
                cur.executemany(
                    "INSERT INTO chunks (chunk_id, source, text, context, search_text, embedding) "
                    "VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT (chunk_id) DO NOTHING",
                    [
                        (cid, src, text, lab, stext, v)
                        for (cid, src, text), lab, stext, v in zip(
                            rows, labels, search_texts, vecs
                        )
                    ],
                )
            after = conn.execute("SELECT count(*) FROM chunks").fetchone()[0]  # type: ignore[reportPrivateImportUsage]

            conn.execute(
                "CREATE INDEX IF NOT EXISTS chunks_hnsw ON chunks USING hnsw (embedding vector_cosine_ops)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS chunks_bm25 ON chunks USING bm25 (chunk_id, search_text) WITH (key_field='chunk_id')"
            )

            current_ids = [cid for cid, _, _ in rows]
            deleted = conn.execute(
                "DELETE FROM chunks WHERE source = %s AND chunk_id <> ALL(%s)",
                (src, current_ids),
            ).rowcount
            return {
                "inserted": after - before,
                "deleted": deleted,
                "total": after - deleted,
                "held": False,
            }

    def wipe(self) -> int:
        with psycopg.connect(DSN, autocommit=True) as conn:
            try:
                n = conn.execute("SELECT count(*) FROM chunks").fetchone()[0]
                conn.execute("TRUNCATE chunks")
                return n
            except psycopg.errors.UndefinedTable:
                return 0

    def forget(self, source: str) -> int:
        with psycopg.connect(DSN, autocommit=True) as conn:
            try:
                return conn.execute(
                    "DELETE FROM chunks WHERE source = %s", (source,)
                ).rowcount
            except psycopg.errors.UndefinedTable:
                return 0

    def iter_vectors(self) -> list[tuple[str, str, object]]:
        import numpy as np

        with psycopg.connect(DSN) as conn:
            register_vector(conn)
            rows = conn.execute(
                "SELECT source, chunk_id, embedding FROM chunks"
            ).fetchall()
        return [(src, cid, np.asarray(emb, dtype=np.float32)) for src, cid, emb in rows]

    def list_sources(self) -> list[tuple[str, int]]:
        with psycopg.connect(DSN) as conn:
            return conn.execute(
                "SELECT source, count(*) FROM chunks GROUP BY source ORDER BY source"
            ).fetchall()

    def chunks_for_source(self, source: str) -> list[tuple[str, str]]:
        with psycopg.connect(DSN) as conn:
            return conn.execute(
                "SELECT chunk_id, text FROM chunks WHERE source = %s ORDER BY chunk_id",
                (source,),
            ).fetchall()

    def sources_for_chunks(self, cids: list[str]) -> dict[str, str]:
        if not cids:
            return {}
        with psycopg.connect(DSN) as conn:
            rows = conn.execute(
                "SELECT chunk_id, source FROM chunks WHERE chunk_id = ANY(%s)", (cids,)
            ).fetchall()
        return {cid: src for cid, src in rows}

    def texts_for_chunks(self, cids: list[str]) -> dict[str, str]:
        if not cids:
            return {}
        with psycopg.connect(DSN) as conn:
            rows = conn.execute(
                "SELECT chunk_id, text FROM chunks WHERE chunk_id = ANY(%s)", (cids,)
            ).fetchall()
        return {cid: text for cid, text in rows}
