"""Follow the observed source, including current topics during setup."""

from datetime import UTC, datetime

import pytest
from fake_model_server import reply

from assistant.agent import engine, reliability
from assistant.conversations import store
from assistant.tools import web


@pytest.fixture
def conversation(tmp_path, model_server, monkeypatch):
    path = tmp_path / "app.db"
    thread = store.create_thread(db_path=path, meeting=True, guided=True)
    calls = []

    def search(query, k):
        calls.append(query)
        if query.startswith("space"):
            return []
        return [
            {
                "url": "https://example.org/",
                "title": "New tool",
                "snippet": "A new telescope launched.",
            }
        ]

    monkeypatch.setattr(web, "_provider_search", search)

    def ask(text, tools=None):
        events = engine.run_turn(
            thread,
            text,
            surface="web",
            settings=engine.Settings(personal=True, tools=tools),
            db_path=path,
        )
        return "".join(event.text for event in events if event.kind == "delta")

    return ask, calls


def test_source_is_bound_to_previous_answer(conversation, model_server):
    ask, calls = conversation
    model_server.script(reply("A new telescope launched. [S1]"))
    assert "call you" in ask("Hi")
    assert "telescope" in ask("Okay, anything interesting today in tech world?")
    assert calls == ["technology news today"]
    assert not model_server.chats[-1].json.get("tools")
    assert "web search" in ask("How how did you find that out?")
    assert "unverified" in ask("What was your source?")
    assert len(model_server.chats) == 1


def test_no_verified_result_no_generated_news(conversation, model_server):
    ask, calls = conversation
    assert "no results" in ask("What’s happening in space today?")
    assert "available" in ask("Anything new in tech?", tools=())
    # A provider that found no links is tried twice within one search.
    assert calls == ["space news today"] * 2
    assert not model_server.chats


@pytest.mark.parametrize(
    "text",
    [
        "Anything new in my mail?",
        "Anything interesting today in tech world for Jess?",
        "Any news in business and send it to the team?",
        "Tell me a story about the tech world.",
        "Anything new in the office today?",
    ],
)
def test_only_public_categories_are_automatic(text):
    assert reliability.headlines(text) is None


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
