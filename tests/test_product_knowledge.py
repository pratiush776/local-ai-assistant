"""The full demo shares searchable approved Knowledge with Today and the apps."""

import numpy as np
import pytest
import test_decision_notes as notes
from test_ren_profile import OPENING, PROFILE

from assistant.knowledge import rag
from assistant.knowledge_view import Knowledge
from assistant.memory import store as memory
from assistant.models import gateway
from assistant.spaces import store as spaces
from assistant.today import continuity, decision_notes, demo_profiles, mira, week
from assistant.tools import store

demo = notes.demo


@pytest.fixture
def batches(monkeypatch):
    calls = []

    def local(inputs, *, model, **_):
        assert model == rag.EMBED_MODEL
        calls.append(inputs)
        vectors = np.zeros((len(inputs), 768))
        for row, text in zip(vectors, inputs, strict=True):
            row[int("gold thread" in text)] = 1
        return vectors

    monkeypatch.setenv(gateway.SERVER_URL_ENV, "http://127.0.0.1:11434")
    monkeypatch.setattr(gateway, "embed", local)
    return calls


def test_searchable_from_knowledge_and_spaces_on_first_open(
    tmp_path, monkeypatch, batches
):
    path = tmp_path / "product.db"
    monkeypatch.setattr(store, "DB_PATH", path)
    monkeypatch.setattr(store, "_db_ready", False)
    monkeypatch.delenv("ASSISTANT_DEMO_CALENDAR", raising=False)
    mira.seed(profile=PROFILE)
    week.seed(path, deeper=True)
    continuity.seed(path, OPENING, discovery=True, product=True)
    fixture = demo_profiles.section(PROFILE, "personal")["notes"]
    allowed = {
        n["text"]
        for n in fixture
        if n["approved"] and n["available"] <= OPENING.isoformat()
    }
    denied = {n["text"] for n in fixture if not n["approved"]}
    assert denied and len(batches) == 1
    assert set(batches[0]) == {"search_document: " + text for text in allowed}
    with store.connect() as db:
        assert decision_notes.product_enabled(db)
        assert {n["text"] for n in decision_notes.read(db, OPENING)} == allowed
        assert not db.execute("SELECT * FROM decision_notes WHERE id='t5qd'").fetchall()
    assert {m.essence for m in memory.list_memories(path=path)} == allowed
    view = Knowledge(path)
    visible = " ".join(
        view.open(f"space-{s.id}")["text"] for s in spaces.every(path=path)
    )
    assert "gold thread" in visible and all(text not in visible for text in denied)
    found = memory.recall("gold thread", path=path)
    assert found and all("gold thread" in text for text in found)
    assert batches[1:] == [["search_query: gold thread"]]


def test_only_newly_due_intact_rows_are_embedded(demo, batches):
    denied = notes.record("private", "Private Space", "Private", approved=False)
    decision_notes.seed(demo, [*notes.ROWS, denied], product=True)
    decision_notes.sync(demo, notes.NOW)
    decision_notes.sync(demo, notes.NOW)
    assert len(batches) == 1 and len(batches[0]) == 2
    assert all(s.name != "Private Space" for s in spaces.every(path=demo))
    decision_notes.sync(demo, notes.NEXT)
    assert batches[1:] == [["search_document: Thursday studio"]]
    _, mid = notes.binding("c")
    with store.connect() as db:
        db.execute("DELETE FROM memories WHERE id=?", (mid,))
    decision_notes.sync(demo, notes.NOW)
    decision_notes.sync(demo, notes.NEXT)
    assert len(batches) == 2 and notes.visible(demo) == ["a", "b"]


def test_product_refuses_existing_trial(demo, batches):
    decision_notes.seed(demo, notes.ROWS)
    with store.connect() as db:
        assert not decision_notes.product_enabled(db)
    with pytest.raises(ValueError, match="fresh"):
        decision_notes.seed(demo, notes.ROWS, product=True)
    decision_notes.sync(demo, notes.NOW)
    assert not batches


@pytest.mark.parametrize("failure", ["remote", "bad", "missing"])
def test_embedding_failure_cannot_publish_placeholder(
    demo, monkeypatch, batches, failure
):
    decision_notes.seed(demo, notes.ROWS, product=True)
    if failure == "remote":
        monkeypatch.setenv(gateway.SERVER_URL_ENV, "https://remote.invalid")
    elif failure == "bad":
        monkeypatch.setattr(gateway, "embed", lambda *a, **kw: np.zeros((2, 768)))
    else:

        def unavailable(*a, **kw):
            raise ConnectionError()

        monkeypatch.setattr(gateway, "embed", unavailable)
    with pytest.raises(ValueError):
        decision_notes.sync(demo, notes.NOW)
    assert not batches and not memory.list_memories(path=demo)
