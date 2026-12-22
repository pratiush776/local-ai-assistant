"""The news a web search returns: recent, dated and linked articles only."""

from datetime import UTC, datetime

from assistant.tools import web


def test_news_results_must_be_recent_dated_articles():
    stamp = datetime(2026, 12, 18, 16, 0, tzinfo=UTC)
    article = {
        "title": "Research update",
        "body": "A telescope launched.",
        "url": "https://example.org/launch",
    }
    dated = {**article, "date": "2026-12-18T15:00:00+00:00"}
    hits = [
        article,
        {**dated, "body": ""},
        {**dated, "url": "not a URL"},
        dated,
        {**article, "date": "2026-12-19T15:00:00Z"},
        {**article, "date": "2025-12-16T15:00:00Z"},
    ]
    assert web._recent_articles(hits, stamp) == [
        {
            "title": article["title"],
            "url": article["url"],
            "snippet": "2026-12-18 · A telescope launched.",
        }
    ]


def test_dated_news_uses_topic_only_and_other_lookups_are_unchanged(monkeypatch):
    from unittest.mock import MagicMock

    import ddgs

    provider = MagicMock()
    provider.news.return_value = []
    provider.text.return_value = []
    client = MagicMock()
    client.return_value.__enter__.return_value = provider
    monkeypatch.setattr(ddgs, "DDGS", client)
    web._provider_search("technology news today", 10)
    provider.news.assert_called_once_with("technology", max_results=10, timelimit="d")
    provider.text.assert_not_called()
    web._provider_search("technology history", 5)
    provider.text.assert_called_once_with(
        "technology history", max_results=5, backend="auto"
    )
