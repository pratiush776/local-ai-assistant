"""Step 4: the citation contract — an evidence id resolves to a human source record.

Deterministic: the chunk->document map and the document registry are stubbed. We assert
the contract a product UI will consume: human names (never ids), the source kind so the
UI picks the right viewer, an open handle to the real source, and the supporting text.
"""

from dataclasses import dataclass

from assistant.ingest import documents
from assistant.knowledge import citations, rag


@dataclass
class _Doc:
    doc_id: str
    display_name: str
    title: str
    origin: str
    origin_ref: str = ""


def test_memory_fact_cites_as_memory_with_no_handle(monkeypatch):
    monkeypatch.setattr(rag, "sources_for_chunks", lambda cids: {})
    (c,) = citations.resolve(["memory:7"], ["the user's copay is $35"])
    assert c.kind == "memory"
    assert c.open is None  # a bare fact has no document to open
    assert c.name == "saved memory"
    assert c.text == "the user's copay is $35"


def test_person_note_cites_as_a_contact(monkeypatch):
    # A "person:<pid>:note:<nid>" id is a saved contact — NOT a file (it must never reach the
    # chunk->document map). It names the contact and opens their profile.
    from assistant.people import store as people

    monkeypatch.setattr(rag, "sources_for_chunks", lambda cids: {})
    monkeypatch.setattr(
        people, "display_name", lambda pid: "Dana Okafor" if pid == 3 else None
    )
    (c,) = citations.resolve(
        ["person:3:note:17"], ["Dana Okafor (#3): Restores old boats"]
    )
    assert c.kind == "person"
    assert c.name == "Dana Okafor"  # the contact's name, never the bare id
    assert c.open == "3"  # opens their profile
    assert c.text == "Dana Okafor (#3): Restores old boats"


def test_a_person_citation_falls_back_when_the_contact_is_gone(monkeypatch):
    from assistant.people import store as people

    monkeypatch.setattr(rag, "sources_for_chunks", lambda cids: {})
    monkeypatch.setattr(
        people, "display_name", lambda pid: None
    )  # removed since the search
    (c,) = citations.resolve(["person:9:note:1"], ["Gone (#9): a note"])
    assert c.kind == "person" and c.name == "a saved contact" and c.open == "9"


def test_uploaded_document_cites_by_human_name_and_opens_by_doc_id(monkeypatch):
    monkeypatch.setattr(rag, "sources_for_chunks", lambda cids: {"doc-1#c0": "doc-1"})
    monkeypatch.setattr(
        documents,
        "get",
        lambda doc_id, **_: _Doc(
            "doc-1", "Property Tax 2023.pdf", "a tax bill", "upload"
        ),
    )
    (c,) = citations.resolve(["doc-1#c0"], ["$4,210 due"])
    assert c.kind == "document"
    assert c.name == "Property Tax 2023.pdf"  # the human label, not the id
    assert c.open == "doc-1"  # opens the real source
    assert c.text == "$4,210 due"


def test_conversation_origin_cites_as_a_past_chat(monkeypatch):
    monkeypatch.setattr(rag, "sources_for_chunks", lambda cids: {"doc-9#c2": "doc-9"})
    monkeypatch.setattr(
        documents,
        "get",
        lambda doc_id, **_: _Doc(
            "doc-9",
            "thread-abc.md",
            "fixing the catalytic converter",
            "conversation",
            "thread-abc",
        ),
    )
    (c,) = citations.resolve(["doc-9#c2"], ["the converter clogged"])
    assert c.kind == "conversation"  # UI routes 'open' to a conversation viewer
    assert (
        c.name == "fixing the catalytic converter"
    )  # the chat's topic, human-readable
    assert c.open == "doc-9"


def test_unregistered_chunk_falls_back_to_its_id(monkeypatch):
    # A CLI/eval corpus chunk that never entered the registry still renders, never blank.
    monkeypatch.setattr(
        rag, "sources_for_chunks", lambda cids: {"essay.txt#c0": "essay.txt"}
    )
    monkeypatch.setattr(documents, "get", lambda doc_id, **_: None)
    (c,) = citations.resolve(["essay.txt#c0"], ["some text"])
    assert c.name == "essay.txt#c0"
    assert c.kind == "document"


def test_mixed_ids_resolve_in_order(monkeypatch):
    monkeypatch.setattr(rag, "sources_for_chunks", lambda cids: {"doc-1#c0": "doc-1"})
    monkeypatch.setattr(
        documents,
        "get",
        lambda doc_id, **_: _Doc("doc-1", "Notes.txt", "notes", "upload"),
    )
    cites = citations.resolve(
        ["memory:3", "doc-1#c0"], ["a saved fact", "a file passage"]
    )
    assert [c.kind for c in cites] == ["memory", "document"]
    assert [c.open for c in cites] == [None, "doc-1"]
