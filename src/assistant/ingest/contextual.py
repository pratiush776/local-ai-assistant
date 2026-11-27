"""Contextual labels for the search index (K2).

Each passage gets a short label that is prepended to its SEARCHABLE text only — the
embedding and the keyword index — never to what is shown or cited. The label lets a
passage be found by its document's identity: a query for "Aetna copay" can match a
passage whose body only says "the copay is $30", because the document title rides along
in the label.

Today (option A) the label is simply the document's title, broadcast to every passage of
that document. The document splitter already prepends each passage's section heading, so
the title is the missing cross-document signal — and it costs nothing extra, since the
title is already generated at ingest.

Option B (an LLM-written, per-passage situating sentence, Anthropic-style) is a drop-in
replacement here: return a distinct label per passage instead of the broadcast title. It
is deferred until retrieval measurement shows it earns its per-passage model call.
"""


def labels_for(passages: list[str], *, title: str) -> list[str]:
    """One context label per passage. Option A: the document title on every passage
    (or '' for every passage when the document has no title, so indexing is unchanged)."""
    return [title] * len(passages)
