"""The one retrieval surface: every fuzzy-source lookup returns uniform Evidence.

Determinism lives here, not in the callers. A fuzzy source (files and long-term
memory) is fetched, ranked and tagged in exactly one place, so the same query against
the same source always yields the same evidence and the same citation — no matter
whether the chat path, an agent tool or a job asked for it.

`Evidence` is source-agnostic on purpose: `id` is the stable passage id (a content
hash for files, `memory:<row>` for a remembered fact), `source` the fuzzy source it
came from, `score` the retrieval score (higher = better, but only comparable *within*
one source), `text` the passage. Citations resolve from `id` the same way for every
source — that single shape is the point.

Fan-out is the payoff of this layer: the agent asks its fuzzy question once and
`retrieve_all` consults every live fuzzy source, so the model never has to pick a
source in advance. Each source keeps its own kept-policy and the results are
concatenated and tagged by `source` — scores are not comparable across sources, so we
do not globally re-sort (a later scoped change could fuse by reciprocal rank).
"""

from dataclasses import dataclass

from assistant.knowledge import rag
from assistant.memory import store

# The live fuzzy sources, in the order retrieve_all fans them out.
FUZZY_SOURCES = ("files", "memory")


@dataclass(frozen=True)
class Evidence:
    id: str  # stable passage id: content hash for a file chunk, "memory:<row>" for a fact
    text: str  # the passage the answer may be grounded on
    score: float  # retrieval score, higher = better, comparable only within one source
    source: str = "files"  # the fuzzy source this came from
    # A memory pointer's scope: the stable document ids where its detail lives. Empty
    # for a self-contained entry and for files. Carried here as a forward-prep; the read
    # router (Step 4) is what follows it into a second, scoped search of the detail store.
    points_to: tuple[str, ...] = ()


def retrieve(
    query: str, source: str = "files", scope: set[str] | None = None
) -> list[Evidence]:
    """Ranked, kept evidence for `query` from one fuzzy source. Each source applies its
    own kept-policy — `rag.kept` for files, `store.within_recall` for memory — so "what
    counts as evidence" is defined once per source. An unknown source is an explicit
    error, so a caller never silently gets nothing from a source that isn't wired in.

    `scope` (K3) is a set of document ids: when given, the files source searches only
    those documents (the hard wall). It does not apply to memory, which is the routing
    layer, not a document-scoped store."""
    if source == "files":
        hits = rag.rag_retrieve(query, scope)  # [(cid, text, score)] best-first
        return [
            Evidence(id=cid, text=text, score=float(score), source="files")
            for rank, (cid, text, score) in enumerate(hits)
            if rag.kept(rank, score)
        ]
    if source == "memory":
        # rank_memories is best-first by distance; within_recall is memory's kept gate.
        # distance (0 = identical) -> score (higher = better) so the field reads the
        # same direction as files, though the two scales are not comparable.
        return [
            Evidence(
                id=f"memory:{m.id}",
                text=m.essence,
                score=round(1.0 - m.distance, 4),
                source="memory",
                points_to=tuple(m.points_to),
            )
            for m in store.rank_memories(query)
            if store.within_recall(m.distance)
        ]
    raise ValueError(f"unknown retrieval source: {source!r}")


def retrieve_all(
    query: str,
    sources: tuple[str, ...] = FUZZY_SOURCES,
    scope: set[str] | None = None,
) -> list[Evidence]:
    """Fan out across the live fuzzy sources and concatenate, each source keeping its own
    kept-policy and tagged by `source`. This is what the agent's fuzzy tool calls, so the
    model asks once and the layer consults every source — it never chooses a source.
    `scope` (K3) narrows the files source to a set of documents; memory is unaffected."""
    out: list[Evidence] = []
    for src in sources:
        out.extend(retrieve(query, src, scope))
    return out
