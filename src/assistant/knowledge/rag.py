"""RAG orchestration — backend-agnostic.

This module owns everything that is the same no matter where chunks live:
embedding, the cross-encoder reranker, the kept-set thresholds, RRF_K, and the
grounding prompt. The actual storage + hybrid query live behind a
`RetrievalBackend` (see `retrieval/`), chosen by the RETRIEVAL_BACKEND env var.
The six functions at the bottom just delegate to the active backend, so swapping
ParadeDB <-> SQLite never touches the callers (respond, tools, gui, trace, evals).
"""

import re
from collections.abc import Callable
from typing import Literal

import numpy as np
from sentence_transformers import CrossEncoder

from assistant.models import gateway
from assistant.models.local import DEFAULT_LOCAL_MODEL
from assistant.retrieval import get_backend

# --- config (single source of truth, backend-agnostic) ---
EMBED_MODEL = "nomic-embed-text"
GEN_MODEL = DEFAULT_LOCAL_MODEL  # title/date at ingest; validated == qwen on 14 docs
RERANKER_NAME = "BAAI/bge-reranker-v2-m3"
RRF_K = 60
# recall-favouring pre-filter, not the honesty gate: no single threshold separates
# relevant from noise (France/Lisbon noise scored 0.31 > real answers at 0.24), so we
# keep this low and let grounded generation refuse near-miss noise. Provisional until
# the personal-files eval (#5) calibrates it. See ROADMAP "To review".
RERANK_THRESHOLD = 0.01
# KEEP_N: when set, keep the top-N chunks by rank and ignore RERANK_THRESHOLD.
# None -> the old score-threshold behaviour. A fixed cut is kept-set-size-invariant,
# so it isolates the reranker (5.5) and sidesteps the uncalibrated threshold.
KEEP_N: int | None = None
TOP_K = 10
# The cross-encoder is OFF by default: it costs ~2.3 GB RAM + a cold ~7 s load on an
# 18 GB laptop that already swaps. Off -> the hybrid RRF order goes straight to
# generation. Lesson 5.5 measures whether it earns its memory and may flip this.
RERANK_ENABLED = False
_RERANKER = None  # module-level cache, starts empty
RAG_SYSTEM_PROMPT = """Answer using ONLY the numbered context below. Cite the source number [n] with exact text used from the context to create the response
for reference so that the user can trace it back for every fact respectively.
If the context does not contain the answer, say you don't have it truthfully."""


def embed(
    texts: list[str],
    task_prefix: Literal["search_query", "search_document"],
    *,
    lane: gateway.Lane = "foreground",
) -> np.ndarray:
    """One vector per text, from the embedding model (through the model gateway).
    `lane` only labels the call: "background" when nobody is waiting on it (ingestion,
    the distiller's writes), "foreground" for a lookup a user is waiting on."""
    vectors = gateway.embed(
        [f"{task_prefix}: {text}" for text in texts],
        model=EMBED_MODEL,
        purpose="embed",
        lane=lane,
    )
    return np.array(vectors)


# ---------------------------- relevance focusing (embedding-based) ----------------------------
_PASSAGE_CHARS = (
    700  # target size when splitting a long text into passages for focusing
)


def _passages(text: str, size: int = _PASSAGE_CHARS) -> list[str]:
    """Split already-clean text into ~`size`-char passages on paragraph, then sentence,
    boundaries — never mid-word. (File ingestion chunks with docling's structure-aware
    chunker, which needs a parsed document; this splits a plain string, such as a fetched
    page's extracted text.)"""
    out: list[str] = []
    for para in (p.strip() for p in re.split(r"\n\s*\n", text)):
        if not para:
            continue
        if len(para) <= size:
            out.append(para)
            continue
        cur = ""
        for sentence in re.split(r"(?<=[.!?])\s+", para):
            if cur and len(cur) + len(sentence) + 1 > size:
                out.append(cur)
                cur = sentence
            else:
                cur = f"{cur} {sentence}".strip()
        if cur:
            out.append(cur)
    return out


def _unit(v: np.ndarray) -> np.ndarray:
    """Rows scaled to unit length, so a dot product is cosine similarity."""
    return v / np.clip(np.linalg.norm(v, axis=-1, keepdims=True), 1e-12, None)


def focus(query: str, text: str, *, budget_chars: int) -> str:
    """The passages of `text` most relevant to `query`, in their original order, within
    `budget_chars`. Ranks by embedding similarity (the same `nomic-embed-text` the retrieval
    path already uses — no heavy cross-encoder load), so a long fetched page contributes only
    its answer-relevant part to the model's context instead of the whole dump. A text with
    one passage or less is returned head-truncated."""
    passages = _passages(text)
    if len(passages) <= 1:
        return text[:budget_chars]
    sims = (
        _unit(embed(passages, "search_document"))
        @ _unit(embed([query], "search_query"))[0]
    )
    kept: list[int] = []
    used = 0
    for idx in (int(i) for i in np.argsort(-sims)):
        extra = len(passages[idx]) + 2  # +2 for the "\n\n" join
        if kept and used + extra > budget_chars:
            break
        kept.append(idx)
        used += extra
    return "\n\n".join(passages[i] for i in sorted(kept))


# ---------------------------- reranking / kept-set (backend-agnostic) ----------------------------
def _reranker() -> CrossEncoder:
    global _RERANKER
    if _RERANKER is None:
        _RERANKER = CrossEncoder(RERANKER_NAME)
    return _RERANKER


def warmup_reranker() -> None:
    _reranker()


def rag_retrieve(
    question: str, scope: set[str] | None = None
) -> list[tuple[str, str, float]]:
    """Every candidate as (chunk_id, text, score), best first.
    Reranker ON  -> score is the cross-encoder relevance score.
    Reranker OFF -> score is the hybrid RRF score (order unchanged).
    `scope` (K3) restricts the search to a set of document ids; None searches all."""
    hits = hybrid_retrieve(question, TOP_K, scope)  # (cid, text, rrf)
    if not RERANK_ENABLED:
        return hits
    scores = _reranker().predict([[question, text] for _, text, _ in hits])
    reranked = sorted(zip(hits, scores), key=lambda x: x[1], reverse=True)
    return [(cid, text, float(score)) for (cid, text, _), score in reranked]


def kept(rank: int, score: float) -> bool:
    """The one kept-set policy: a fixed top-N by rank when KEEP_N is set, else the
    score threshold. Every caller that turns ranked candidates into evidence — the
    chat fact path, the agent's retrieval tool (via the evidence layer) and
    rag_search — goes through this, so "what counts as evidence" is defined once."""
    if KEEP_N is not None:
        return rank < KEEP_N
    return score >= RERANK_THRESHOLD


def rag_search(question: str, scope: set[str] | None = None) -> list[tuple[str, str]]:
    chunks = rag_retrieve(question, scope)  # best-first
    return [
        (cid, text)
        for rank, (cid, text, score) in enumerate(chunks)
        if kept(rank, score)
    ]


def format_context(hits: list[tuple[str, str]]) -> str:
    return "".join(
        [f"[{i + 1}] (source={cid}) {text}\n" for i, (cid, text) in enumerate(hits)]
    )


# ---------------------------- backend delegation ----------------------------
# These six + wipe are the only storage-specific calls; the active backend
# (ParadeDB or SQLite) implements them. Kept as module-level names so tests can
# still monkeypatch rag.hybrid_retrieve.
def hybrid_retrieve(
    question: str, k: int = TOP_K, scope: set[str] | None = None
) -> list[tuple[str, str, float]]:
    return get_backend().hybrid_retrieve(question, k, scope)


def ingest(
    path: str,
    source_label: str | None = None,
    on_progress: Callable[[str, int, int], None] | None = None,
    on_prepared=None,
    contextualize=None,
    sanitize=None,
) -> dict:
    """Chunk + embed + upsert one file. `source_label` is the stable identity written
    as each chunk's `source` and mixed into its (doc-scoped) chunk id — the async
    worker passes the doc_id here; None falls back to `path` (the CLI/eval corpus).
    `on_progress(stage, done, total)` is an optional lifecycle/progress hook.
    `contextualize(passages)` runs between chunk and embed (K2: its per-passage label
    is prepended to the embedded + keyword-indexed text). `sanitize(text)` neutralises
    injection scaffolding per chunk before it is stored (C9). `on_prepared(prepared)` runs
    between embed and store (returning False holds)."""
    return get_backend().ingest(
        path,
        source_label=source_label,
        on_progress=on_progress,
        on_prepared=on_prepared,
        contextualize=contextualize,
        sanitize=sanitize,
    )


def wipe() -> int:
    return get_backend().wipe()


def forget(source: str) -> int:
    """Remove every chunk of a superseded document from the store (conflict 'Replace')."""
    return get_backend().forget(source)


def iter_vectors() -> list[tuple[str, str, np.ndarray]]:
    """Every stored chunk as (doc_id, chunk_id, vector) — for conflict detection."""
    return get_backend().iter_vectors()


def list_sources() -> list[tuple[str, int]]:
    return get_backend().list_sources()


def chunks_for_source(source: str) -> list[tuple[str, str]]:
    return get_backend().chunks_for_source(source)


def sources_for_chunks(cids: list[str]) -> dict[str, str]:
    return get_backend().sources_for_chunks(cids)


def texts_for_chunks(cids: list[str]) -> dict[str, str]:
    return get_backend().texts_for_chunks(cids)
