"""The retrieval backend seam.

`rag.py` owns everything backend-agnostic (embedding, the reranker, thresholds,
RRF_K, the kept-set logic). A *backend* owns only what is specific to one storage
engine: how chunks are stored, how the hybrid vector+keyword query runs, and the
read-only views the GUI/trace need. Swapping engines means writing one new class
that satisfies this Protocol and flipping an env var — never a refactor.

Today: ParadeDB (Postgres: pgvector + pg_search) for a hosted/large corpus,
SQLite (FTS5 bm25 + sqlite-vec brute-force) for a light local corpus.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable


@dataclass
class PreparedDoc:
    """A document chunked + embedded but NOT yet stored — the hand-off to the
    `on_prepared` hook, which runs between embed and store so a caller (the ingestion
    worker) can title it, detect conflicts, and decide whether to commit or hold."""

    rows: list[tuple[str, str, str]]  # (chunk_id, source, text)
    vecs: Any  # the chunk embeddings (np.ndarray), for centroid / conflict detection
    text: str  # the document's chunk text joined, for titling + detection evidence


# on_prepared(prepared) -> False HOLDS (store nothing); anything else commits.
OnPrepared = Callable[[PreparedDoc], bool | None]

# contextualize(passage_texts) -> one context label per passage (K2). Each label is
# prepended to that passage's SEARCHABLE text only (the embedding + keyword index), never
# to what is shown/cited. Lets a passage be found by its document's identity (its title)
# even when the passage body doesn't name it. "" (or no hook) => that passage is indexed
# exactly as before.
Contextualize = Callable[[list[str]], list[str]]

# sanitize(chunk_text) -> chunk_text with injection scaffolding neutralised (C9 write-side
# hardening). Applied per chunk right after the splitter, before the id/embed/store, so a
# poisoned document can't smuggle a fake directive into a retrievable chunk. Injected by the
# worker (which owns the security policy); the backend just calls it, so the backend keeps no
# dependency on the defence layer. None (CLI/eval) => chunks stored exactly as before.
Sanitize = Callable[[str], str]


@runtime_checkable
class RetrievalBackend(Protocol):
    """One storage engine behind the chunk store. All scores/ranks are the
    backend's own; rag.py reranks and thresholds on top, identically for both."""

    def hybrid_retrieve(
        self, question: str, k: int, scope: set[str] | None = None
    ) -> list[tuple[str, str, float]]:
        """Top-k (chunk_id, text, rrf_score), best first — the fused
        vector + keyword result. The one method on the hot path.
        `scope` is an optional set of document ids (sources): when given, only passages
        from those documents are searched (K3's hard wall — an empty or all-miss scope
        returns nothing); None searches everything, exactly as before."""
        ...

    def ingest(
        self,
        path: str,
        source_label: str | None = None,
        on_progress: Callable[[str, int, int], None] | None = None,
        on_prepared: OnPrepared | None = None,
        contextualize: Contextualize | None = None,
        sanitize: Sanitize | None = None,
    ) -> dict:
        """Chunk + embed + upsert one file. Returns {inserted, deleted, total, held}.
        `source_label` is each chunk's stable `source` + the salt for its doc-scoped
        chunk id (None -> use `path`). `on_progress` is an optional progress hook.
        `contextualize` runs after chunk, before embed — its per-passage label is
        prepended to the text that gets embedded + keyword-indexed (not stored/shown).
        `sanitize` runs on each chunk right after the splitter (before id/embed/store),
        neutralising injection scaffolding. `on_prepared` runs after embed, before store —
        returning False HOLDS (stores nothing; `held=True`) so the worker detects conflicts
        first."""
        ...

    def wipe(self) -> int:
        """Empty the chunk store; return how many chunks were removed.
        Backs `ingest_folder --fresh` without reaching into a DSN."""
        ...

    def forget(self, source: str) -> int:
        """Delete every chunk of one document (by source/doc_id); return how many were
        removed. Backs 'Replace' superseding an older duplicate copy in the conflict
        pass — unlike re-ingest's stale-sweep, it removes the document outright."""
        ...

    def checkpoint(self) -> None:
        """Leave no page of a deleted chunk in a log the store keeps beside its tables
        (a document erased whole, `ingest.erase`). RuntimeError when that could not
        finish."""
        ...

    def iter_vectors(self) -> list[tuple[str, str, Any]]:
        """Every stored chunk as (source/doc_id, chunk_id, embedding vector) — the raw
        material for conflict detection (centroids + chunk-level similarity)."""
        ...

    # ---- read-only views (GUI Memory panel + citation tracing) ----
    def list_sources(self) -> list[tuple[str, int]]:
        """Every ingested file and its chunk count."""
        ...

    def chunks_for_source(self, source: str) -> list[tuple[str, str]]:
        """The (chunk_id, text) units of one file."""
        ...

    def sources_for_chunks(self, cids: list[str]) -> dict[str, str]:
        """Map cited chunk ids back to their source file."""
        ...
