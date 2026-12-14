"""The sources of an answer: a piece of evidence resolves to a source a person reads, and
an answer cites a source only by its number.

Deterministic: the chunk->document map, the document registry and People are stubbed.
What is asserted is the Source the page reads: a human name (never an id), its kind, one
line of detail, the passage read, and what opens it.
"""

from dataclasses import dataclass

import pytest

from assistant import clock
from assistant.ingest import documents
from assistant.knowledge import rag, sources
from assistant.knowledge.evidence import Evidence
from assistant.people import store as people

KEYS = {"n", "id", "kind", "name", "detail", "text", "ref", "url"}


@dataclass
class _Doc:
    doc_id: str
    display_name: str
    title: str
    origin: str
    origin_ref: str = ""
    created_at: str = "2026-11-18T15:00:00+00:00"


@pytest.fixture(autouse=True)
def _a_fixed_day():
    with clock.pinned("2026-12-10"):
        yield


@pytest.fixture
def nobody(monkeypatch):
    """People holds nobody."""
    monkeypatch.setattr(people, "resolve_handle", lambda address: None)
    monkeypatch.setattr(people, "display_name", lambda pid: None)


def ev(id: str, text: str = "a passage", **fields) -> Evidence:
    return Evidence(id=id, text=text, score=1.0, **fields)


def test_a_memory_is_a_saved_memory_opened_in_knowledge():
    piece = sources.piece(ev("memory:7", "the copay is $35"), 1)
    assert piece == {
        "n": 1,
        "id": "memory:7",
        "kind": "memory",
        "name": "Saved memory",
        "detail": None,
        "text": "the copay is $35",
        "ref": {"kind": "memory", "id": "memory-7"},
        "url": None,
    }


def test_a_persons_note_is_named_by_the_person(monkeypatch):
    monkeypatch.setattr(
        people, "display_name", lambda pid: "Dana Okafor" if pid == 3 else None
    )
    piece = sources.piece(ev("person:3:note:17", "Dana Okafor (#3): boats"), 2)
    assert (piece["kind"], piece["name"], piece["ref"]) == (
        "person",
        "Dana Okafor",
        {"kind": "person", "id": "person-3"},
    )


def test_a_person_no_longer_in_people_opens_nothing(nobody):
    piece = sources.piece(ev("person:9:note:1"), 1)
    assert (piece["kind"], piece["name"], piece["ref"]) == (
        "person",
        "A saved contact",
        None,
    )


def test_a_file_is_named_by_its_display_name_and_opened_in_knowledge(monkeypatch):
    monkeypatch.setattr(rag, "sources_for_chunks", lambda cids: {"c0": "doc-1"})
    monkeypatch.setattr(
        documents,
        "get",
        lambda doc_id, **_: _Doc("doc-1", "Lease 2026.pdf", "a lease", "upload"),
    )
    piece = sources.piece(ev("c0", "30 days' notice"), 4)
    assert piece == {
        "n": 4,
        "id": "c0",
        "kind": "file",
        "name": "Lease 2026.pdf",
        "detail": "Added November 18",
        "text": "30 days' notice",
        "ref": {"kind": "file", "id": "file-doc-1"},
        "url": None,
    }


def test_a_file_written_from_a_past_chat_is_that_chat_by_its_day(monkeypatch):
    monkeypatch.setattr(rag, "sources_for_chunks", lambda cids: {"c2": "doc-9"})
    monkeypatch.setattr(
        documents,
        "get",
        lambda doc_id, **_: _Doc(
            "doc-9", "Chat: car", "the converter", "conversation", "thread-abc"
        ),
    )
    piece = sources.piece(ev("c2"), 1)
    assert (piece["kind"], piece["name"], piece["detail"], piece["ref"]) == (
        "chat",
        "A chat from November 18",
        None,
        None,
    )


def test_a_passage_of_a_file_not_in_the_registry_is_named_by_its_file(monkeypatch):
    monkeypatch.setattr(rag, "sources_for_chunks", lambda cids: {"c0": "essays/a.txt"})
    monkeypatch.setattr(documents, "get", lambda doc_id, **_: None)
    piece = sources.piece(ev("c0"), 1)
    assert (piece["kind"], piece["name"], piece["ref"]) == ("file", "a.txt", None)


def test_a_passage_of_no_known_file_is_a_file(monkeypatch):
    monkeypatch.setattr(rag, "sources_for_chunks", lambda cids: {})
    piece = sources.piece(ev("c0"), 1)
    assert (piece["kind"], piece["name"], piece["ref"]) == ("file", "A file", None)


def mail(**fields) -> Evidence:
    return ev(
        "mail:18c2f0a",
        "Re: Your lease\n\nFrom: Mark Ostrow <mark@ostrow.example> | ...",
        source="mail",
        title="Re: Your lease renewal",
        sender="Mark Ostrow",
        address="mark@ostrow.example",
        date="2026-11-03T16:10:00+00:00",
        **fields,
    )


def test_an_email_from_someone_in_people_is_their_email(monkeypatch):
    monkeypatch.setattr(
        people, "resolve_handle", lambda a: 5 if a == "mark@ostrow.example" else None
    )
    monkeypatch.setattr(people, "display_name", lambda pid: "Mark Ostrow")
    piece = sources.piece(mail(), 3)
    assert piece == {
        "n": 3,
        "id": "mail:18c2f0a",
        "kind": "mail",
        "name": "Mark's email",
        "detail": "Re: Your lease renewal · November 3",
        "text": mail().text,
        "ref": {"kind": "mail", "id": "18c2f0a"},
        "url": None,
    }


def test_an_email_from_anyone_else_names_the_sender(nobody):
    piece = sources.piece(mail(), 1)
    assert piece["name"] == "Email from Mark Ostrow"
    nameless = sources.piece(
        Evidence(
            id="mail:1",
            text="x",
            score=1.0,
            address="deals@shop.example",
        ),
        1,
    )
    assert (nameless["name"], nameless["detail"]) == (
        "Email from deals@shop.example",
        None,
    )


def test_a_day_of_another_year_carries_its_year(nobody):
    piece = sources.piece(
        Evidence(id="mail:1", text="x", score=1.0, date="2025-11-03T12:00:00+00:00"),
        1,
    )
    assert piece["detail"] == "November 3, 2025"


def test_a_web_page_is_its_host_with_its_title_and_address():
    url = "https://www.example.com/tides?day=6"
    piece = sources.piece(ev(url, "High tide 6:10", title="Tide times"), 2)
    assert piece == {
        "n": 2,
        "id": url,
        "kind": "web",
        "name": "www.example.com",
        "detail": "Tide times",
        "text": "High tide 6:10",
        "ref": None,
        "url": url,
    }


def test_a_passage_is_kept_up_to_1500_characters():
    piece = sources.piece(ev("memory:1", "x" * 4_000), 1)
    assert len(piece["text"]) == sources.TEXT_CHARS == 1_500


@pytest.mark.parametrize(
    "id",
    ["mail:1", "memory:1", "person:1:note:1", "https://a.example/x", "c0"],
)
def test_an_unresolved_piece_has_the_same_keys_and_opens_nothing(id):
    piece = sources.unresolved(ev(id), 6)
    assert set(piece) == KEYS
    assert piece["n"] == 6 and piece["ref"] is None
    assert piece["kind"] in sources.KINDS


# ---------- what an answer cites ----------


def numbered(*ns: int) -> list[dict]:
    return [sources.piece(ev(f"memory:{n}", f"fact {n}"), n) for n in ns]


@pytest.mark.parametrize(
    ("text", "cited"),
    [
        ("No markers here.", []),
        ("It is due Friday [S2].", [2]),
        ("Both [S3, S1] and again [S1].", [3, 1]),
        ("Side by side [S1][S3].", [1, 3]),
        ("The S read loosely [S3, 1].", [3, 1]),
        ("Spaced [ S1 ], [s1] and bare S2 name nothing.", []),
        ("A bare number [2] or [1, 3] is the answer's own text.", []),
        ("[S9] names no piece; [S1] does.", [1]),
        ("A link [the page](https://x.example) and [S2]", [2]),
    ],
)
def test_an_answer_cites_the_pieces_it_marks_in_the_order_it_first_marks_them(
    text, cited
):
    found = sources.of_answer(numbered(1, 2, 3), text)
    # every piece read, once: the cited ones first, in the order first marked, then
    # the rest in the order read
    rest = [n for n in (1, 2, 3) if n not in cited]
    assert [s["n"] for s in found] == cited + rest
    assert [s["cited"] for s in found] == [True] * len(cited) + [False] * len(rest)
    for each in found:
        assert set(each) == KEYS - {"id"} | {"cited"}


def test_the_sources_of_an_answer_are_each_piece_once_by_its_number():
    one, two, three = numbered(1, 2, 3)
    found = sources.of_answer([three, one, two, {**one, "text": "again"}], "[S2].")
    assert [(s["n"], s["cited"]) for s in found] == [(2, True), (3, False), (1, False)]
    assert found[2]["text"] == "fact 1"
    assert sources.of_answer([], "Nothing read [S1].") == []


def test_a_source_is_a_piece_without_its_evidence_id():
    [piece] = numbered(4)
    assert sources.source(piece) == {k: v for k, v in piece.items() if k != "id"}
