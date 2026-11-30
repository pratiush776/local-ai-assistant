import httpx
import pytest

from assistant.knowledge import rag


def test_format_context_numbers_hits_1_indexed():
    hits = [("aaa", "the first chunk"), ("bbb", "the second chunk")]
    out = rag.format_context(hits)

    assert "[1] (source=aaa) the first chunk" in out
    assert "[2] (source=bbb) the second chunk" in out
    # strongest hit (passed first) is numbered [1]
    assert out.index("[1]") < out.index("[2]")


def test_format_context_empty_is_empty_string():
    assert rag.format_context([]) == ""


def _stub(monkeypatch, hits, scores, *, rerank=True):
    """Make rag_search deterministic: canned hits + a reranker returning canned scores,
    so we test the sort/threshold logic without Postgres, Ollama, or the real model.
    `hits` are (cid, text); hybrid_retrieve now also carries an rrf score, stubbed here."""
    monkeypatch.setattr(rag, "RERANK_ENABLED", rerank)
    monkeypatch.setattr(
        rag,
        "hybrid_retrieve",
        lambda q, k=rag.TOP_K, scope=None: [(c, t, 0.02) for c, t in hits],
    )

    class _FakeReranker:
        def predict(self, pairs):
            return scores

    monkeypatch.setattr(rag, "_reranker", lambda: _FakeReranker())


def test_rag_search_keeps_only_above_threshold(monkeypatch):
    hits = [("a", "relevant"), ("b", "noise")]
    scores = [rag.RERANK_THRESHOLD + 0.1, rag.RERANK_THRESHOLD - 0.05]
    _stub(monkeypatch, hits, scores)

    assert rag.rag_search("q") == [("a", "relevant")]


def test_rag_search_sorts_by_score_descending(monkeypatch):
    hits = [("a", "weaker"), ("b", "stronger")]
    scores = [rag.RERANK_THRESHOLD + 0.1, rag.RERANK_THRESHOLD + 0.5]
    _stub(monkeypatch, hits, scores)

    # best score first, regardless of retrieve order
    assert rag.rag_search("q") == [("b", "stronger"), ("a", "weaker")]


def test_rag_search_all_below_threshold_is_not_found(monkeypatch):
    hits = [("a", "x"), ("b", "y")]
    scores = [rag.RERANK_THRESHOLD - 0.01, 0.0]
    _stub(monkeypatch, hits, scores)

    assert rag.rag_search("q") == []


def test_rag_search_rerank_off_keeps_all_in_hybrid_order(monkeypatch):
    # reranker OFF (the default): hybrid order goes straight through, nothing dropped,
    # and the cross-encoder is never consulted (its "scores" would reject everything).
    hits = [("a", "first"), ("b", "second")]
    _stub(monkeypatch, hits, scores=[0.0, 0.0], rerank=False)

    assert rag.rag_search("q") == [("a", "first"), ("b", "second")]


# ---------- the embedding call, as it goes on the wire (through the gateway) ----------


def test_embed_sends_the_prefixed_texts_through_the_gateway(model_server):
    vectors = rag.embed(["copay", "deductible"], "search_query")

    assert vectors.shape == (2, 3)  # one vector per text, as an array
    sent = model_server.requests[-1]
    assert sent.path == "/api/embed"
    assert sent.json == {
        "model": rag.EMBED_MODEL,
        "input": ["search_query: copay", "search_query: deductible"],
    }
    assert (sent.purpose, sent.lane) == ("embed", "foreground")


def test_embed_follows_the_embedding_model_setting(model_server, monkeypatch):
    monkeypatch.setattr(rag, "EMBED_MODEL", "another-embedder")  # the Settings field
    rag.embed(["a passage"], "search_document", lane="background")
    sent = model_server.requests[-1]
    assert sent.json["model"] == "another-embedder" and sent.lane == "background"


def test_an_unreachable_embedder_is_still_an_httpx_error():
    # The conftest transport refuses every connection, like a stopped model server. The
    # callers that degrade gracefully (memory recall, the memory panel) catch exactly this.
    with pytest.raises(httpx.HTTPError):
        rag.embed(["x"], "search_query")


def test_background_writers_label_their_embeddings_background(model_server, tmp_path):
    from datetime import UTC, datetime

    from assistant.ingest import worker
    from assistant.memory import store

    db = tmp_path / "app.db"
    when = datetime(2026, 11, 27, tzinfo=UTC)

    worker._title_similarity("Auto policy", "Home policy")  # ingestion: conflict check
    store.consolidate(  # the distiller's write (nothing stored yet -> no model decision)
        "The user owns a Civic",
        observed_at=when,
        source_trace_id="t",
        model="m",
        lane="background",
        path=db,
    )
    store.index_document("doc1", "Geico auto policy", path=db)  # ingestion: L2 pointer
    store.add_entry(
        "The user likes tea", observed_at=when, source_trace_id="t", path=db
    )
    store.rank_memories("what do I drink?", path=db)  # a lookup someone waits on

    lanes = [r.lane for r in model_server.requests if r.path == "/api/embed"]
    assert lanes == [
        "background",
        "background",
        "background",
        "foreground",
        "foreground",
    ]
    assert not model_server.chats  # none of these needed a generation call
