"""Follow the observed source, including current topics during setup."""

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
    assert calls == ["tech news today"]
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
