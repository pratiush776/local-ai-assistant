"""Sentences of web pages an earlier turn read, quoted back into a turn's reply hint
(`source_followup.guidance`), count as web text the turn has read: the turn is marked
(`engine._read_by`) and a draft it asks for carries the web-page warning. No model, no
network: the search provider and the model server are scripted."""

import pytest
from fake_model_server import final, reply, tool_call

from assistant import surface
from assistant.agent import engine, security, snapshot, source_followup
from assistant.conversations import record, store
from assistant.tools import web

CONTACT = "colleague@known.com"
PASSAGE = "A new telescope launched."


@pytest.fixture
def chat(tmp_path, model_server, monkeypatch):
    monkeypatch.setattr(security, "known_contacts", lambda: frozenset({CONTACT}))
    monkeypatch.setattr(
        web,
        "_provider_search",
        lambda query, k: [
            {
                "url": "https://example.org/story",
                "title": "A launch",
                "snippet": PASSAGE,
            }
        ],
    )
    path = tmp_path / "chat.db"
    thread = store.create_thread(db_path=path)

    def ask(message, *scripted):
        model_server.script(*scripted)
        return list(
            engine.run_turn(
                thread,
                message,
                surface="web",
                settings=engine.Settings(personal=True),
                db_path=path,
            )
        )

    ask.path, ask.thread = path, thread
    # an earlier turn that searched the web and cited the page
    ask("Anything interesting today in the tech world?", reply(PASSAGE + " [S1]"))
    return ask


def own(chat):
    """The entries of the chat's latest turn."""
    turn_id = record.entries(chat.thread, db_path=chat.path)[-1].turn_id
    return record.turn_entries(chat.thread, turn_id, db_path=chat.path)


def test_a_turn_given_earlier_web_sentences_has_read_a_web_page(chat, model_server):
    chat("What was launched?", reply(PASSAGE + " [S1]"))

    hint = model_server.chats[-1].json["messages"][-1]["content"]
    assert PASSAGE in hint and source_followup.HINT not in hint
    assert engine._read_by(own(chat)) == ["web_search"]


def test_a_draft_after_earlier_web_sentences_waits_with_the_web_page_warning(
    chat, model_server
):
    draft = {"to": CONTACT, "subject": "Launch", "body": PASSAGE}
    events = chat(
        "Write to my colleague about what was launched",
        final(tool_calls=[tool_call("draft_email", draft)]),
    )

    ask = events[-1]
    assert (ask.kind, ask.text) == ("approval_request", "draft_email")
    assert ask.data["tainted"] is True
    assert ask.data["decision"]["warning"] == security.TAINT_WARNINGS["web page"]
    card = surface.format_approval(ask.data["decision"])
    assert card.startswith(security.TAINT_WARNINGS["web page"])


def test_the_mark_is_written_once_per_turn(chat, model_server):
    chat(
        "Look up when the launch was",
        final(tool_calls=[tool_call("web_search", {"query": "telescope launched"})]),
        reply(PASSAGE + " [S1]"),
    )

    entries = own(chat)
    [searched] = [e.payload for e in entries if e.kind == "tool"]
    assert (searched["tool_name"], searched["is_error"]) == ("web_search", False)
    assert searched["ms"] is not None  # it ran: the turn made a second request
    notes = [
        e.payload["data"]["read"]
        for e in entries
        if e.kind == "note" and e.payload["what"] == snapshot.READ
    ]
    assert notes == [["web_search"]]  # two requests, one note


def test_the_requests_of_one_part_quote_the_earlier_web_sentences_alike(
    chat, model_server
):
    message = "Look up when the launch was"
    chat(
        message,
        final(tool_calls=[tool_call("web_search", {"query": "telescope launched"})]),
        reply(PASSAGE + " [S1]"),
    )

    first, second = (
        next(
            m["content"]
            for m in sent.json["messages"]
            if m["role"] == "user" and m["content"].startswith(message)
        )
        for sent in model_server.chats[-2:]
    )
    assert "<untrusted_content source='web_search'" in first
    assert first == second  # one fence, one nonce, for the whole part


def test_a_turn_given_only_the_bare_hint_has_read_nothing(chat, model_server):
    chat("Tell me more", reply("Sure."))

    hint = model_server.chats[-1].json["messages"][-1]["content"]
    assert source_followup.HINT in hint and PASSAGE not in hint
    entries = own(chat)
    assert engine._read_by(entries) == []
    assert not any(
        e.kind == "note" and e.payload["what"] == snapshot.READ for e in entries
    )
