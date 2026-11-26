"""The one retrieval surface: every fuzzy-source lookup returns uniform Evidence.

Determinism lives here, not in the callers. A fuzzy source (files now; long-term
memory joins in C2) is fetched, ranked and tagged in exactly one place, so the same
query against the same source always yields the same evidence and the same citation —
no matter whether the chat path, an agent tool or a job asked for it.

`Evidence` is source-agnostic on purpose: `id` is the stable passage id (a content
hash for files), `source` the fuzzy source it came from, `score` the retrieval score
(RRF, or the cross-encoder's when reranking is on), `text` the passage. Citations
resolve from `id` the same way for every source — that single shape is the point.

Fan-out (files + memory into one ranked list) is "call `retrieve` per source and
merge by score"; C2 turns memory on as the second source behind this same call.
"""

from dataclasses import dataclass

from assistant.knowledge import rag


@dataclass(frozen=True)
class Evidence:
    id: str  # stable passage id (content hash for a file chunk)
    text: str  # the passage the answer may be grounded on
    score: float  # retrieval score, best-first (RRF, or rerank score when on)
    source: str = "files"  # the fuzzy source this came from


def retrieve(query: str, source: str = "files") -> list[Evidence]:
    """Ranked, kept evidence for `query` from one fuzzy source. Files only in C1;
    passing any other source is an explicit error until C2 wires it in (so a caller
    never silently gets nothing from a source that isn't live yet)."""
    if source != "files":
        raise ValueError(f"unknown retrieval source: {source!r}")
    hits = rag.rag_retrieve(query)  # [(cid, text, score)] best-first
    return [
        Evidence(id=cid, text=text, score=float(score), source="files")
        for rank, (cid, text, score) in enumerate(hits)
        if rag.kept(rank, score)
    ]
