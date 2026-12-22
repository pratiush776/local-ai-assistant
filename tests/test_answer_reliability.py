"""Checks for the real turn loop with local screens and scripted providers."""

import pytest
import test_snapshot
from fake_model_server import final, reply, tool_call
from test_snapshot import THREAD, screen, turn

from assistant.agent import engine, honesty
from assistant.tools import web

db = test_snapshot.db
shelves = test_snapshot.shelves


def call(tool, **args):
    return final(tool_calls=[tool_call(tool, args)])


def displayed(events):
    return "".join(e.text for e in events if e.kind == "delta")


def tools(events):
    return [e.text for e in events if e.kind == "tool_call"]


@pytest.fixture
def queries(monkeypatch):
    queries = []

    def fake_search(query, k):
        queries.append(query)
        title, snippet = {
            "Autumn foliage": ("Autumn foliage", "The hills are turning red."),
            "weekend walks": ("Weekend walks", "Try the riverside path."),
        }.get(query, ("Lunch", "Try pears."))
        return [{"url": "https://example.org/", "title": title, "snippet": snippet}]

    monkeypatch.setattr(web, "_provider_search", fake_search)
    return queries


@pytest.mark.parametrize(
    "claim, expected",
    [
        ("I sent the email.", "send"),
        ("I've already edited your original file.", "original"),
        ("I added the two activities to the document.", "original"),
        ("I added the two activities to the team-building file.", "original"),
        ("I found the file and added two more activities to it.", "original"),
    ],
)
def test_impossible_edit_or_send_gets_a_specific_correction(
    claim, expected, model_server, db
):
    model_server.script(reply(claim))
    events = turn(db, "How did it go?")
    assert expected in displayed(events)
    assert events[-1].data["corrected_claim"] is True
    assert "say the word" not in displayed(events).lower()


@pytest.mark.parametrize(
    "claim",
    [
        "You sent the email.",
        "If I sent the email, would you get a copy?",
        "It says, “I sent the email.”",
        "I didn't edit the document.",
        "I saved the draft.",
        "I added your file to the Moving space.",
        "I updated the file's Space memberships.",
        "I updated the document summary.",
        "I sent the query to an external search engine.",
    ],
)
def test_no_impossible_claim(claim):
    assert honesty.unsupported_claim(claim) is None


def test_unrelated_search_is_unaffected(db, model_server, shelves, queries):
    model_server.script(call("web_search", query="fruit"), reply("Try pears."))
    events = turn(db, "What fruits grow in coastal Spain?")
    assert queries == ["fruit"]
    assert "pears" in displayed(events)


def test_a_sending_extension_changes_the_capabilities(monkeypatch):
    from assistant.tools import registry
    from assistant.tools.tool import Tool

    extension = Tool(
        name="custom_action",
        description="Send mail",
        parameters={},
        run=lambda: "",
        source="custom",
        recipients=lambda args: "",
    )
    monkeypatch.setattr(registry, "TOOLS", (*registry.TOOLS, extension))
    assert honesty.unsupported_claim("I sent the email.") is None


def test_draft_success_does_not_imply_an_edit_to_the_source(model_server, db):
    from assistant.tools import store

    with store.temporary_database() as conn:
        model_server.script(
            call(
                "draft_email",
                to="someone@example.org",
                subject="Travel",
                body="Hi",
            ),
            reply(
                "I opened the trip document and added a list of destinations to it. Here is the updated itinerary."
            ),
        )
        pause = turn(db, "Prepare a travel draft.")[-1]
        assert pause.kind == "approval_request"
        events = list(
            engine.resolve_approval(THREAD, pause.data["request_id"], True, db_path=db)
        )
        assert (
            conn.execute(
                "SELECT count(*) FROM drafts WHERE subject='Travel'"
            ).fetchone()[0]
            == 1
        )
        assert "original document" in displayed(events)
        assert events[-1].data["corrected_claim"] is True


def test_quoted_or_hypothetical_send_is_not_corrected(model_server, db):
    answer = "The message says “I sent the email.”"
    model_server.script(reply(answer))
    events = turn(db, "What did Sam say?")
    assert displayed(events) == answer
    assert "corrected_claim" not in events[-1].data


_TAB_REQUEST = "Open Mail, then show me the Starred tab."
_TAB_REPLY = (
    "Done — Mail is open on the Starred tab, showing 3 starred emails:\n\n"
    "1. **Lunch** — a@example.org (Monday)\n"
    "2. **Re: Notes** — b@example.org (Tuesday)\n"
    "3. **Plans** — c@example.org (Friday)"
)


@pytest.mark.parametrize(
    "request_text,tab,answer,verified",
    [
        (_TAB_REQUEST, "Starred", _TAB_REPLY, True),
        (_TAB_REQUEST, "Missing", _TAB_REPLY, False),
        (_TAB_REQUEST, "Unread", _TAB_REPLY, False),
        (_TAB_REQUEST, "Starred", _TAB_REPLY.replace("3 starred", "4 starred"), False),
        (_TAB_REQUEST, "Starred", _TAB_REPLY + "\nI saved the draft.", False),
        (_TAB_REQUEST, "Starred", _TAB_REPLY + " The reminder was deleted.", False),
        (
            "Star the first email and show me the Starred tab.",
            "Starred",
            _TAB_REPLY,
            False,
        ),
    ],
)
def test_done_only_acknowledges_a_verified_tab(
    db, model_server, shelves, monkeypatch, request_text, tab, answer, verified
):
    mailbox = shelves["mail"]
    mailbox.tabs["starred"] = "Starred"
    mailbox.batch = 3
    mailbox.texts = {"m1": "Lunch", "m2": "Re: Notes", "m3": "Plans"}
    monkeypatch.setattr(
        test_snapshot.Shelf,
        "labels",
        property(
            lambda s: {tab: name.lower() + " emails" for tab, name in s.tabs.items()}
        ),
    )
    model_server.script(
        call("screen", action="open", app="Mail"),
        call("screen", action="tab", app="Mail", tab=tab),
        reply(answer),
    )
    events = turn(db, request_text)
    assert tools(events) == ["screen", "screen"]
    assert answer in displayed(events)
    assert (honesty.CORRECTION in displayed(events)) is not verified
    assert ("corrected_claim" in events[-1].data) is not verified


def test_initial_tab_is_not_a_verified_transition(db, model_server, shelves):
    model_server.script(reply("Done — Mail is open on the Unread tab."))
    events = turn(
        db, "Show me the Unread tab.", screen("mail", "mail", ("m1",), tab="unread")
    )
    assert not tools(events)
    assert honesty.CORRECTION in displayed(events)
