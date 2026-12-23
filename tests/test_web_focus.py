"""Page focusing: a fetched page is reduced to the passages most relevant to the query
(rag.focus / rag._passages), so only the answer-bearing part enters the model's context
instead of the whole dump. Offline — the embedder is stubbed, nothing hits the network."""

import numpy as np

from assistant.knowledge import rag
from assistant.tools import web


def test_passages_splits_on_paragraphs_then_long_sentences():
    text = "Para one.\n\nPara two is here.\n\n" + "Sentence. " * 100
    passages = rag._passages(text, size=120)
    assert "Para one." in passages
    assert "Para two is here." in passages
    assert len(passages) > 3  # the long third paragraph was split further
    assert all(len(p) <= 200 for p in passages)  # none wildly over the target size


def _france_embedder(texts, prefix):
    """2-d stub: [mentions France/Paris, mentions boilerplate]. Ignores the task prefix."""
    out = []
    for t in texts:
        relevant = 1.0 if ("Paris" in t or "France" in t) else 0.0
        noise = 1.0 if ("cookie" in t or "footer" in t or "Newsletter" in t) else 0.0
        out.append([relevant, noise])
    return np.array(out)


def test_focus_keeps_relevant_passages_in_order_under_budget(monkeypatch):
    text = (
        "The capital of France is Paris.\n\n"
        "Unrelated boilerplate about cookie banners.\n\n"
        "The Eiffel Tower is in Paris and is very tall.\n\n"
        "Newsletter signup and footer links."
    )
    monkeypatch.setattr(rag, "embed", _france_embedder)

    focused = rag.focus("What is the capital of France?", text, budget_chars=120)

    assert "Paris" in focused  # the relevant passages are kept
    assert "cookie" not in focused and "Newsletter" not in focused  # noise dropped
    assert focused.index("capital of France") < focused.index(
        "Eiffel"
    )  # original order
    assert len(focused) <= 160  # within budget (plus the join)


def test_focus_single_passage_is_head_truncated_without_embedding(monkeypatch):
    # No paragraph breaks -> one passage -> just truncate; the embedder is never called.
    called = {"embed": False}
    monkeypatch.setattr(rag, "embed", lambda *a, **k: called.__setitem__("embed", True))
    assert rag.focus("q", "one short line", budget_chars=5) == "one s"
    assert called["embed"] is False


def test_web_fetch_focuses_end_to_end(monkeypatch):
    monkeypatch.setattr(web, "_safe_url", lambda u: (True, ""))
    monkeypatch.setattr(
        web,
        "_provider_fetch",
        lambda u: (
            "The capital of France is Paris.\n\n" + "cookie banner noise.\n\n" * 500
        ),
    )
    monkeypatch.setattr(rag, "embed", _france_embedder)

    out = str(web.web_fetch.run("https://example.com", "capital of France"))

    assert "Paris" in out  # relevant content kept
    # bounded to the focus budget, and the marks that quote its lines...
    assert len(out) <= web._FOCUS_CHARS + 50 + 2 * len(out.splitlines())
    assert len(out) < 6000  # ...far smaller than the raw dump would have been


def test_web_fetch_no_query_reads_head(monkeypatch):
    monkeypatch.setattr(web, "_safe_url", lambda u: (True, ""))
    monkeypatch.setattr(web, "_provider_fetch", lambda u: "x" * 20000)
    out = web.web_fetch.run("https://example.com")  # no query -> head read
    assert str(out) == "> " + "x" * web._MAX_TEXT_CHARS


def test_web_fetch_focus_falls_back_on_embedder_failure(monkeypatch):
    monkeypatch.setattr(web, "_safe_url", lambda u: (True, ""))
    monkeypatch.setattr(web, "_provider_fetch", lambda u: "para one.\n\npara two.")

    def boom(*a, **k):
        raise RuntimeError("embedder down")

    monkeypatch.setattr(rag, "embed", boom)
    out = str(web.web_fetch.run("https://example.com", "query"))
    assert out.startswith(
        "> para one."
    )  # best-effort: degrade to the head, never crash
