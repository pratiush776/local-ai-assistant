"""The citation contract (Step 4): one evidence id -> a user-facing source record.

A citation is how the user checks where an answer came from. From the product back, it
must read in human terms — the document they uploaded, or the past conversation it was
distilled from — never an internal id, and it must let them open the real source and land
on the exact passage, so they can be sure in seconds instead of re-reading a whole PDF.

This module is the backend contract for that. It resolves the ids the retrieval layer
emits into `Citation` records that carry everything a clean UI will need: a human name,
the kind of source (so the UI routes "open" to the right viewer), a stable handle to open
it, and the supporting passage for an inline preview. The prototype GUI renders these
crudely today; the record is complete, so only the UI is left to build.
"""

from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

from assistant.ingest import documents
from assistant.knowledge import rag


@dataclass(frozen=True)
class Citation:
    id: str  # the evidence id this resolves: a file chunk id, "memory:<row>", or a URL
    name: str  # human-readable source name — never an internal id
    kind: (
        str  # "document" | "conversation" | "memory" | "web" (a fetched/searched page)
    )
    text: str  # the supporting passage / essence, for an inline preview
    open: (
        str | None
    )  # stable handle to open the source (doc_id, or the URL for web); None for a bare fact


def resolve(
    ids: list[str], texts: list[str], *, db_path: Path = documents.APP_DB_PATH
) -> list[Citation]:
    """Map the parallel (ids, texts) the retrieval layer emits to Citation records.

    A memory id ("memory:<row>") is a self-contained saved fact: nothing to open, so it
    cites as a `memory` with no handle. A file chunk id resolves to its source document;
    a document whose origin is a conversation cites as a `conversation` (still openable
    like any document, landing on the chunk), everything else as an uploaded `document`.
    A chunk with no registry entry (a CLI/eval corpus) falls back to its own id as the
    name so nothing ever renders blank."""

    def _is_web(cid: str) -> bool:
        return cid.startswith(("http://", "https://"))

    def _person_name(cid: str) -> str:
        # "person:<pid>:note:<nid>" — name the contact so a citation never shows a bare id.
        from assistant.people import store as people

        parts = cid.split(":")
        try:
            return people.display_name(int(parts[1])) or "a saved contact"
        except (IndexError, ValueError, TypeError):
            return "a saved contact"

    file_ids = [
        i for i in ids if not i.startswith(("memory:", "person:")) and not _is_web(i)
    ]
    srcmap = rag.sources_for_chunks(file_ids) if file_ids else {}
    out: list[Citation] = []
    for cid, text in zip(ids, texts):
        if cid.startswith("memory:"):
            out.append(Citation(cid, "saved memory", "memory", text, None))
            continue
        if cid.startswith("person:"):
            # A saved contact: the name reads as the source, their id opens the profile. Own
            # curated data, so (unlike web) nothing untrusted rides along.
            out.append(
                Citation(cid, _person_name(cid), "person", text, cid.split(":")[1])
            )
            continue
        if _is_web(cid):
            # A web page cites by its address: the domain reads as the name, the full URL
            # opens it. The page is untrusted content (see assistant/tools/web.py), but a
            # citation only points AT it — the read-time fence already governs its text.
            out.append(Citation(cid, urlparse(cid).netloc or cid, "web", text, cid))
            continue
        doc_id = srcmap.get(cid)
        doc = documents.get(doc_id, db_path=db_path) if doc_id else None
        if doc is None:
            out.append(Citation(cid, cid, "document", text, doc_id))
            continue
        if doc.origin == "conversation":
            out.append(
                Citation(
                    cid, doc.title or doc.display_name, "conversation", text, doc.doc_id
                )
            )
        else:
            out.append(
                Citation(
                    cid, doc.display_name or doc.title, "document", text, doc.doc_id
                )
            )
    return out
