"""Named replies must be safe at the boundaries between lookup, choice and save."""

import httpx
import pytest
import test_mail_view as mailbox
from fake_model_server import final, reply, tool_call

from assistant import machine, mail_view
from assistant.agent import chat_intent, engine, reply_target
from assistant.ingest import documents
from assistant.knowledge import evidence, rag
from assistant.models import gateway
from assistant.tools import mail as drafts
from assistant.tools import store

db = mailbox.db
thread = mailbox.thread
mail = mailbox.mail
REQUEST = "Prepare a reply to Mark’s hiking trip email. Confirm I'll attend."
USING_FILE = REQUEST[:-1] + " and mention the meeting point from the guide."


@pytest.fixture(autouse=True)
def isolated_store(monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail(
            "Reply verification must not ask the list classifier for mail previews"
        )

    monkeypatch.setattr(engine, "asks_about_the_list", unexpected)
    with store.temporary_database():
        yield


def no_card(events, thread, db):
    assert not any(e.kind == "approval_request" for e in events)
    assert engine.pending_approval(thread, db_path=db) is None
    assert not drafts.drafts()


def test_tool_format_can_select_phrasing_only(
    mail, db, thread, model_server, monkeypatch
):
    monkeypatch.setattr(
        gateway, "model_facts", lambda _: machine.Model(structured="tool_call")
    )
    model_server.script(
        final(tool_calls=[tool_call("choose_reply", {"version": "warm", "source": 0})])
    )
    events = mailbox.turn(thread, db, REQUEST)
    [call] = model_server.chats
    assert [tool["function"]["name"] for tool in call.json["tools"]] == ["choose_reply"]
    assert "format" not in call.json
    assert events[-1].kind == "approval_request"
    pending = engine.pending_approval(thread, db_path=db)
    assert pending["args"] == {
        "to": "mark@example.com",
        "subject": "Re: Hiking trip Saturday",
        "reply_to": mailbox.IDS[0],
        "body": "Thank you. I'll attend.",
    }
    assert not drafts.drafts()
    declined = list(
        engine.resolve_approval(thread, pending["request_id"], False, db_path=db)
    )
    no_card(declined, thread, db)
    assert len(model_server.chats) == 1


@pytest.mark.parametrize(
    "output",
    [
        httpx.ConnectError("offline"),
        reply("I'll save it for you."),
        reply('{"version":"warm","source":0,"to":"else@example.com"}'),
        final(tool_calls=[tool_call("draft_email", {"body": "Wrong recipient"})]),
        reply('{"version":"warm","source":0}', done_reason="length"),
    ],
)
def test_bad_selection_can_only_show_safe_local_option(
    mail, db, thread, model_server, output
):
    model_server.script(output)
    events = mailbox.turn(thread, db, REQUEST)
    [call] = model_server.chats
    assert set(call.json["format"]["properties"]) == {"version", "source"}
    assert not call.json.get("tools")
    assert mailbox.said(events) == ""
    assert events[-1].kind == "approval_request"
    assert events[-1].data["args"] == {
        "to": "mark@example.com",
        "subject": "Re: Hiking trip Saturday",
        "reply_to": mailbox.IDS[0],
        "body": "I'll attend.",
    }
    assert not drafts.drafts()


@pytest.mark.parametrize(
    "scope", [(), ("draft_email",), ("find_emails",), ("draft_email", "find_emails")]
)
def test_missing_permission_prevents_partial_reads(db, thread, model_server, scope):
    events = list(
        engine.run_turn(
            thread,
            USING_FILE,
            surface="web",
            db_path=db,
            settings=engine.Settings(tools=scope),
        )
    )
    no_card(events, thread, db)
    assert not model_server.chats and not any(e.kind == "tool_call" for e in events)
    assert "access" in mailbox.said(events)


@pytest.mark.parametrize("when", ["composing", "preview", "approval"])
def test_link_change_cannot_downgrade_reply_to_unlinked_draft(
    mail, db, thread, model_server, monkeypatch, when
):
    def changing(_):
        if when == "composing":
            monkeypatch.setattr(reply_target, "resolve", lambda *_: "Mail changed")
        if when == "preview":
            monkeypatch.setattr(mail_view, "reply_link", lambda *_: None)
        return reply('{"version":"direct","source":0}')

    model_server.script(changing)
    events = mailbox.turn(thread, db, REQUEST)
    assert len(model_server.chats) == 1
    if when == "approval":
        assert events[-1].kind == "approval_request"
        monkeypatch.setattr(mail_view, "reply_link", lambda *_: None)
        events = list(
            engine.resolve_approval(
                thread, events[-1].data["request_id"], True, db_path=db
            )
        )
        assert "verify" in mailbox.said(events)
    else:
        assert mailbox.said(events).count("?") == 1
    no_card(events, thread, db)
    assert len(model_server.chats) == 1


def test_cancellation_during_selection_stops_before_preview(
    mail, db, thread, model_server
):
    def cancel(_):
        assert engine.cancel(thread)
        return reply('{"version":"warm","source":0}')

    model_server.script(cancel)
    events = mailbox.turn(thread, db, REQUEST)
    assert events[-1].data["stopped"] == "cancelled"
    no_card(events, thread, db)


@pytest.mark.parametrize("conflict", [False, True])
def test_sets_one_verified_fact_from_fresh_file_or_asks(
    mail, db, thread, model_server, monkeypatch, conflict
):
    guide, _ = documents.get_or_create("trail", "Hiking trip guide.md", db_path=db)
    text = "Meet at the stone bridge. Bring water. The hike starts at 8 am."
    if conflict:
        text += " Meet at the oak tree."
    found = [evidence.Evidence(id="meeting", text=text, score=1)]
    monkeypatch.setattr(
        rag, "sources_for_chunks", lambda ids: dict.fromkeys(ids, guide.doc_id)
    )
    monkeypatch.setattr(
        evidence,
        "consult",
        lambda query: evidence.Consultation(evidence=found, lean=False),
    )
    model_server.script(reply('{"version":"warm","source":1}'))
    events = mailbox.turn(thread, db, USING_FILE)
    assert [e.text for e in events if e.kind == "tool_call"] == [
        "find_emails",
        "search_knowledge",
    ]
    if conflict:
        no_card(events, thread, db)
        assert mailbox.said(events).count("?") == 1
        assert not model_server.chats
        return
    [call] = model_server.chats
    assert not any(
        x in str(call.json) for x in ("water", "8 am", "mark@example.com", "trailhead")
    )
    assert events[-1].kind == "approval_request"
    pending = engine.pending_approval(thread, db_path=db)
    body = pending["args"]["body"]
    assert body == "Thank you. I'll attend. I'll meet at the stone bridge."
    assert not drafts.drafts()
    outcome = list(
        engine.resolve_approval(thread, pending["request_id"], True, db_path=db)
    )
    assert outcome[-1].kind == "done"
    [saved] = drafts.drafts()
    assert (saved["recipient"], saved["reply_to"], saved["body"]) == (
        "mark@example.com",
        mailbox.IDS[0],
        body,
    )
    assert engine.pending_approval(thread, db_path=db) is None
    assert len(model_server.chats) == 1
    assert not any(e.kind == "delta" and "save" in e.text.lower() for e in outcome)


def test_quoted_body_is_not_a_lookup_or_second_task(mail, db, thread, model_server):
    text = "Compose a reply to Mark’s hiking trip email. Say exactly “From the guide. Can you send it?”"
    events = mailbox.turn(thread, db, text)
    assert [e.text for e in events if e.kind == "tool_call"] == ["find_emails"]
    assert events[-1].kind == "approval_request" and not drafts.drafts()
    assert events[-1].data["args"]["body"] == "From the guide. Can you send it?"
    list(
        engine.resolve_approval(thread, events[-1].data["request_id"], True, db_path=db)
    )
    assert not model_server.chats
    assert drafts.drafts()[0]["body"] == "From the guide. Can you send it?"


@pytest.mark.parametrize(
    "query",
    [
        "Check my email for the boat rental. When is it due back?",
        "Rae wrote about her new studio. Find her email and tell me where it is.",
        "Please look in my inbox for Kai. What did he decide?",
    ],
)
def test_explicit_mail_question_stays_in_mail(query, db, thread, model_server):
    assert chat_intent.mail_read_scope(query, ("read_email", "search_knowledge")) == (
        "read_email",
    )
    assert chat_intent.mail_read_scope(query, ()) == ()
    model_server.script(reply("No match."))
    mailbox.turn(thread, db, query)
    assert "give both clock times" in str(model_server.chats[0].json["messages"])
    assert {s["function"]["name"] for s in model_server.chats[0].json["tools"]} == {
        "find_emails",
        "read_email",
    }


@pytest.mark.parametrize(
    "query",
    [
        "Check my email and calendar. When is the meeting?",
        "Find the email and tell me what the file says.",
        "Check my mail. What happened? Draft a reply.",
        "Check my inbox for dates. When is lunch? Book a table.",
        'Translate "Check my email. When does it start?"',
        "What did Morgan say?",
    ],
)
def test_mixed_or_quoted_questions_keep_their_original_scope(query):
    assert chat_intent.mail_read_scope(query, None) is None


def test_single_booking_answers_from_current_message_without_a_second_generation(
    tmp_path, monkeypatch, model_server, db, thread
):
    from contextlib import contextmanager

    message = mailbox._email(
        "lesson",
        sender="Jo Lin <jo@example.com>",
        subject="Glass blowing lesson",
        body="Your lesson starts Friday, December 18 at 10:20 AM. It lasts 50 minutes.",
    )
    with contextmanager(mailbox._double)(tmp_path, monkeypatch, [message]):
        model_server.script(
            final(
                tool_calls=[
                    tool_call("find_emails", {"sender": "Jo", "words": "glass blowing"})
                ]
            )
        )
        events = mailbox.turn(
            thread,
            db,
            "Check my email for the glass blowing lesson. What date and hours did Jo book?",
        )
        assert [e.text for e in events if e.kind == "tool_call"] == ["find_emails"]
        assert "Friday, December 18, 10:20 AM to 11:10 AM" in mailbox.said(events)
        assert len(model_server.chats) == 1
        no_card(events, thread, db)
