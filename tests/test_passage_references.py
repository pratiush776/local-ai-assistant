"""An answer must cite the passage, not just retrieve it or print a tag in code."""

import pytest
from fake_model_server import final, reply, tool_call

from assistant.agent import engine
from assistant.ingest import documents
from assistant.knowledge import evidence, rag, sources
from assistant.tools import store


@pytest.mark.parametrize(
    "literal",
    [
        "`[S1]`",
        "```md\n[S1]\n```",
        "~~~\n[S1]\n~~~",
        "[S1](https://example.org/)",
        r"\[S1]",
        "[S" + "9" * 5000 + "]",
    ],
    ids=["inline-code", "fence", "tilde", "link", "escaped", "invalid-number"],
)
def test_literal_markup_is_not_a_citation(literal):
    pieces = [{"id": str(n), "n": n} for n in [1, 2]]
    rows = sources.of_answer(pieces, f"{literal}\nThe new cost is $37 [S2].")
    assert [(row["n"], row["cited"]) for row in rows] == [(2, True), (1, False)]


@pytest.mark.parametrize("explicit", [False, True])
def test_openable_passage_matches_the_referenced_file_after_replay(
    model_server, tmp_path, monkeypatch, explicit
):
    db = tmp_path / "conversation.db"
    old, _ = documents.get_or_create("old", "Old list.txt", db_path=db)
    current, _ = documents.get_or_create("new", "New list.txt", db_path=db)
    chunks = {"old-cost": old.doc_id, "new-cost": current.doc_id}
    passage = "The replacement cost for the blue kit is $37."
    found = [
        evidence.Evidence(id="old-cost", text="The old kit cost $42.", score=1.0),
        evidence.Evidence(id="new-cost", text=passage, score=1.0),
    ]
    monkeypatch.setattr(
        rag, "sources_for_chunks", lambda ids: {i: chunks[i] for i in ids}
    )
    monkeypatch.setattr(
        evidence,
        "consult",
        lambda query: evidence.Consultation(evidence=found, lean=False),
    )
    answer = "It costs $37" + (" [S2]." if explicit else ".")
    model_server.script(
        final(tool_calls=[tool_call("search_knowledge", {"query": "blue kit"})]),
        reply(answer),
    )
    with store.temporary_database():
        events = list(
            engine.run_turn(
                "kit",
                "What does the new list say a replacement blue kit costs?",
                surface="gui",
                db_path=db,
            )
        )
    [sent] = [e.data["sources"] for e in events if e.kind == "citations"]
    assert engine.turns("kit", db_path=db)[0]["sources"] == sent
    assert [s["name"] for s in sent if s["cited"]] == (
        ["New list.txt"] if explicit else []
    )
    [new] = [s for s in sent if s["name"] == "New list.txt"]
    assert new["ref"] == {"kind": "file", "id": "file-" + current.doc_id}
    assert new["text"] == passage and "$37" in new["text"]
    assert all("$42" not in s["text"] for s in sent if s["cited"])
