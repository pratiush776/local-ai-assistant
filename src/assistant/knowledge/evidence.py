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
FUZZY_SOURCES = ("files", "memory", "people")

# People fuzzy-source caps (the description-search half): the most notes one search surfaces
# beside documents, and the per-note excerpt length — so a person's evidence can't crowd out
# the documents, mirroring the card budget.
PEOPLE_LIMIT = 5
PEOPLE_NOTE_CHARS = 240


@dataclass(frozen=True)
class Evidence:
    # stable passage id: content hash for a file chunk, "memory:<row>" for a fact,
    # "person:<pid>:note:<nid>" for a note, "mail:<conversation id>" for an email, the
    # address of a web page
    id: str
    text: str  # the passage the answer may be grounded on
    score: float  # retrieval score, higher = better, comparable only within one source
    source: str = "files"  # the fuzzy source this came from
    # The date this knowledge is about (ISO; memory, and the day an email was sent).
    # Carried so the reader can tell a current value from a superseded one when both
    # cards surface — memory retains history.
    date: str | None = None
    # A memory pointer's scope: the stable document ids where its detail lives. Empty
    # for a self-contained entry and for files. Carried here as a forward-prep; the read
    # router (Step 4) is what follows it into a second, scoped search of the detail store.
    points_to: tuple[str, ...] = ()
    # What only the tool that read it knows of where it came from, for the source an
    # answer shows (`knowledge.sources`): an email's subject or a web page's title
    # (`title`), and an email's sender, by name (`sender`) and address (`address`).
    # The email's day is its `date`.
    title: str | None = None
    sender: str | None = None
    address: str | None = None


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
                date=m.date or m.observed_at.isoformat(),
            )
            for m in store.rank_memories(query)
            if store.within_recall(m.distance)
        ]
    if source == "people":
        # People is a peer fuzzy source — the assistant's OWN curated notes, so this evidence
        # is trusted (it carries no outside text and does not taint). Each hit is ONE note:
        # the id is keyed on the note (two notes of one person stay distinct), and the text
        # NAMES the person, so the model reads "Name (#id): note", never a bare `person:3`.
        # Count and per-note length are capped here so people can't crowd out documents.
        from assistant.people import store as people

        out = []
        for pid, nid, text, score in people.search_notes(query, limit=PEOPLE_LIMIT):
            name = people.display_name(pid) or f"#{pid}"
            excerpt = (
                text
                if len(text) <= PEOPLE_NOTE_CHARS
                else text[: PEOPLE_NOTE_CHARS - 1].rstrip() + "…"
            )
            out.append(
                Evidence(
                    id=f"person:{pid}:note:{nid}",
                    text=f"{name} (#{pid}): {excerpt}",
                    score=float(score),
                    source="people",
                )
            )
        return out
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


# ------------------------------- the knowledge router (Step 4) -------------------------
@dataclass(frozen=True)
class Consultation:
    """What the knowledge-layer router hands back for one query.

    `evidence` is the material to ground an answer on: the kept L2 cards (their one-line
    essences) followed by the L3 chunks reached by walking the pointer cards into the
    detail store. `lean` is the cheap, mechanical honesty signal — True when L2 surfaced
    nothing kept, which the generator turns into "I don't have that — want me to dig
    deeper?" (deep_search). `followed` is the set of document ids we walked pointers into,
    for the trace only. Judging whether the material is actually *relevant* is the
    generator's call, not this layer's — this layer only decides where to look."""

    evidence: list[Evidence]
    lean: bool
    followed: tuple[str, ...] = ()


def consult(query: str, *, follow: bool = True) -> Consultation:
    """The knowledge-layer router: L2 is the front door, L3 is only depth behind it.

    Because every document and every harvested conversation writes an L2 card on the way
    in (pointer-on-ingest), L2 is a complete table of contents of L3. So we search L2
    first: a self-contained card answers from its own essence; a pointer card is *walked*
    into a SCOPED search of only the documents it names (the detail store, hard-walled),
    and its chunks join the essences as evidence. If L2 surfaces nothing kept, the
    consultation is `lean` — the honest "I don't have that" — rather than a blind sweep of
    the whole library; the brute-force sweep is `deep_search`, reserved for an explicit
    dig-deeper.

    The pointer cards' scopes are unioned into one scoped L3 search. Today a card points
    at one document, so L2's own ranking already ordered the candidates by title; when
    consolidation grows a *fat* card (one essence pointing at many documents), a
    title-level re-rank of those documents becomes the coarse stage of the funnel ahead
    of this chunk search — the documented scale seam, switched on when fat cards appear.

    `follow` controls depth (Step 6 E — the one door, two depths). A fact turn leaves it
    True: walk the pointers into L3 so the answer is grounded in the document's detail. A
    plain chat turn passes follow=False: it wants the L2 GIST of what's known about the
    user as light conversational flavour, not a document pulled into a casual reply. Same
    front door, shallower reach; flipping chat to full depth is this one argument."""
    l2 = retrieve(query, "memory")  # kept memory cards, carrying any points_to
    # People is a peer source (fork a, 2026-12-02): a document/memory search also surfaces a
    # relevant person beside the files. `lean` stays defined by MEMORY ALONE — a people hit
    # must never claim the index found the topic — so the honest "I don't have that" still
    # fires when memory is empty; the people hit, if any, just shows beside it.
    people_ev = retrieve(query, "people")
    if not l2:
        return Consultation(evidence=people_ev, lean=True)
    scope: set[str] = set()
    if follow:
        for card in l2:
            scope.update(card.points_to)  # union the pointer cards' document scopes
    l3 = retrieve(query, "files", scope) if scope else []
    return Consultation(
        evidence=l2 + l3 + people_ev, lean=False, followed=tuple(sorted(scope))
    )


def deep_search(query: str) -> list[Evidence]:
    """The on-demand escape hatch: brute-force over everything the assistant knows —
    all of L2 and all of L3, unscoped. This is what a lean L2 offers and what an explicit
    "search deeper" invokes. Costly on purpose (it reads the whole detail store, not a
    pointer's shelf), so it is never on the default path — only reached by choice."""
    return retrieve_all(query)
