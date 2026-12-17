"""Chat is a reader of the dated plan, never its authority."""

from datetime import datetime

import pytest
import test_today_api as api
from fake_model_server import final, reply, tool_call

from assistant.agent import engine
from assistant.today import chat
from assistant.tools import store

profile = api.profile


def ask(profile, text, thread="a"):
    events = list(engine.run_turn(thread, text, surface="web", db_path=profile[0]))
    assert events[-1].kind == "done"
    assert not any(e.kind in {"tool_call", "approval_request"} for e in events)
    return "".join(e.text for e in events if e.kind == "delta")


def test_shared_plan_accepted_only(profile, model_server):
    web = api.client(profile)
    preview = api.change(web, api.read(web, 1), "prepare", intent=api.INTENT)
    assert "preview" in ask(profile, "What’s my plan for tomorrow?")
    accepted = api.change(web, preview, "accept")
    assert "five leaves" in ask(profile, "What did we agree to do tomorrow?", "b")
    profile[1][0] = datetime(2026, 12, 16, 8)
    revision = api.change(
        web, accepted, "prepare", intent={**api.INTENT, "outcome": "Write a guide"}
    )
    assert "five leaves" in ask(profile, "What did I agree to work on today?")
    assert "field guide" in ask(profile, "Why this goal?", "c")
    assert api.read(web) == revision
    assert not model_server.chats


def test_recovery_cannot_discard_edit_or_claim_progress(profile, model_server):
    web = api.client(profile)
    old = api.accepted(web)
    edited = api.change(
        web, old, "prepare", intent={**api.INTENT, "first_step": "New first step"}
    )
    profile[1][0] = datetime(2026, 12, 15, 13, 40)
    for text in [
        "I lost the morning. I haven’t started.",
        "I’m behind. What can I still fit before I leave?",
    ]:
        result = ask(profile, text)
        assert "1:40" in result and "2:25" in result and "New first" not in result
    assert "I don’t know" in ask(profile, "What's my plan for today?")
    assert api.read(web)["proposal"] == edited["proposal"]
    assert api.read(web)["revision"] == edited["revision"]
    profile[1][0] = datetime(2026, 12, 15, 18, 40)
    assert "?" in ask(profile, "What still fits today?")
    assert not model_server.chats


def test_partial_then_clear(profile, model_server):
    web = api.client(profile)
    plan = api.accepted(web)
    reviewed = api.change(
        web,
        plan,
        "review",
        review={"status": "partial", "next_step": "Trace remaining leaf"},
    )
    result = ask(profile, "What should I focus on today?")
    assert "partly" in result and "Trace remaining leaf" in result
    assert "haven’t accepted" in ask(profile, "What’s my plan tomorrow?")
    api.change(web, reviewed, "clear")
    assert "no accepted" in ask(profile, "Show my day plan")
    assert not model_server.chats


def test_explain_and_respect_quiet_tomorrow(profile, model_server):
    web = api.client(profile)
    api.accepted(web)
    why = ask(profile, "What did we agree I’d work on today, and why?")
    assert all(
        part in why for part in ["field guide", "five leaves", "9:00 AM", "45 min"]
    )
    assert "no accepted plan" in ask(profile, "What should I focus on tomorrow?")
    assert chat.lookup("Show me today's goal for tomorrow", profile[0]) is None
    assert not model_server.chats


def test_event_changed_and_unrelated_questions(profile, model_server):
    web = api.client(profile)
    api.accepted(web)
    with store.connect() as db:
        db.execute(
            "INSERT INTO events(id,title,start,end) VALUES ('1','Private','2026-12-15T09:10','2026-12-15T09:25')"
        )
    result = ask(profile, "What am I working on today?")
    assert "need checking" in result and "Private" not in result
    for words in [
        "What did we agree to do? Don’t use any saved plans.",
        "Write about my plan",
        "Why this?",
        "Tell me about tomorrow’s weather",
        "No advice",
        "Show my goal and email it to Ray",
    ]:
        assert chat.lookup(words, profile[0]) is None
    assert not model_server.chats


@pytest.mark.parametrize("candidate", ["B", "untrusted", "call"])
def test_small_start_only_selects_existing_advice(profile, model_server, candidate):
    web = api.client(profile)
    saved = api.accepted(web)
    model_server.script(
        final(tool_calls=[tool_call("list_reminders", {})])
        if candidate == "call"
        else reply(candidate)
    )
    answer = ask(profile, "Can you help me get started on today's goal?")
    assert "Sketch a maple leaf" in answer and "untrusted" not in answer
    assert ("thumbnail" in answer) == (candidate == "B")
    [req] = model_server.chats
    assert "tools" not in req.json and "Team call" not in str(req.json)
    assert api.read(web) == saved


def test_plan_changed_while_waiting(profile, model_server, monkeypatch):
    web = api.client(profile)
    saved = api.accepted(web)
    read = engine._read_choice

    def changed(*args):
        result = yield from read(*args)
        api.change(web, saved, "clear")
        return result

    monkeypatch.setattr(engine, "_read_choice", changed)
    model_server.script(reply("A"))
    answer = ask(profile, "How can I get started on today's goal?")
    assert "plan changed" in answer and "maple" not in answer
