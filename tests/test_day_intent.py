"""Boundary decisions must hold even when a model ignores its menu."""

import pytest
import test_snapshot
from fake_model_server import final, reply, tool_call
from test_snapshot import THREAD, turn

from assistant.agent import (
    chat_intent,
    day_guidance,
    engine,
    minute_budget,
    task_guides,
)
from assistant.conversations import record

db = test_snapshot.db


@pytest.mark.parametrize(
    "text",
    [
        "Please stop coaching me.",
        "No more advice, thanks.",
        "Drop that exercise suggestion for today. No other suggestions.",
    ],
)
def test_declines_end_here(db, model_server, text):
    events = turn(db, text)
    assert (
        "".join(e.text for e in events if e.kind == "delta")
        == "Understood. I’ll leave it there."
    )
    assert not model_server.chats
    assert not any(e.kind in {"tool_call", "approval_request"} for e in events)


@pytest.mark.parametrize(
    "text",
    [
        "No advice. What time is it?",
        "Remind me to stop coaching me.",
        "Drop my reminder to review suggestions.",
        'Say "No more advice."',
        "What if I want to stop coaching?",
    ],
)
def test_mentions_do_not_end_a_message(text):
    assert not chat_intent.decline(text)


@pytest.mark.parametrize(
    "text",
    [
        "Don’t use tools. What did I tell you?",
        "What did we agree? No tools, please.",
        "What would you suggest? Answer from this chat only.",
    ],
)
def test_no_access_even_when_model_attempts_a_read(db, model_server, text):
    model_server.script(
        final(tool_calls=[tool_call("list_reminders", {})]), reply("Unknown.")
    )
    events = turn(db, text)
    assert all("tools" not in call.json for call in model_server.chats)
    [result] = [e.data for e in events if e.kind == "tool_result"]
    assert result["result"] == engine.NOT_AVAILABLE.format(name="list_reminders")
    assert not result["ok"]
    assert not any(e.kind in {"show", "approval_request"} for e in events)


@pytest.mark.parametrize(
    "text",
    [
        "Don’t use tools for the first step, then open my mail.",
        "I have no tools.",
        "Translate ‘Don’t use tools.’",
        'The notice says "No tools."',
    ],
)
def test_no_spurious_new_scope(text):
    assert not chat_intent.chat_only(text)


@pytest.mark.parametrize("topic, restricted", [("essay", True), ("lab", False)])
def test_follow_up_uses_recent_corrections_in_the_same_chat(
    db, model_server, topic, restricted
):
    model_server.script(reply("OK."), reply("OK."), reply("Next step."))
    turn(db, "I need to write my essay and check sources.")
    turn(db, "Correction, I finished the introduction.")
    turn(db, f"What should I do next on the {topic}?")
    assert ("tools" not in model_server.chats[-1].json) == restricted


def test_day_guide_is_an_explicit_setting_for_one_turn(db, model_server):
    model_server.script(reply("First."), reply("Second."), reply("OK."))
    text = "Plan my morning."
    turn(db, text)
    for q in (text, "No advice, please. Just tell me a joke."):
        list(
            engine.run_turn(
                THREAD,
                q,
                surface="web",
                db_path=db,
                settings=engine.Settings(task_guides="day"),
            )
        )
    ordinary, guided, off = model_server.chats
    assert ordinary.json.get("tools") == guided.json.get("tools")
    assert "add_event" not in {t["function"]["name"] for t in guided.json["tools"]}
    assert "add_event" in {t["function"]["name"] for t in off.json["tools"]}
    for sent, active in ((ordinary, False), (guided, True), (off, False)):
        system = sent.json["messages"][0]["content"]
        assert (day_guidance.GUIDE in system) == active
    [note] = [
        e
        for e in record.entries(THREAD, db_path=db)
        if e.kind == "note" and e.payload["what"] == task_guides.NOTE
    ]
    assert task_guides.restore([note]).endswith(day_guidance.GUIDE)
    assert (
        task_guides.render({**note.payload["data"], "guides": ["day", "files"]}) is None
    )
    assert task_guides.render({**note.payload["data"], "version": 1}) is None


@pytest.mark.parametrize(
    "text,expected",
    [
        (
            "I have 35 minutes. Can I fit 25 minutes of drawing and 20 minutes of walking?",
            "10 minutes short",
        ),
        (
            "I've got 19 minutes left. Can I do 10 minutes of notes then 10 minutes of cleaning?",
            "1 minute short",
        ),
        (
            "I have 45 minutes. I need a 25-minute walk and a 30-minute swim. Will both fit? Swim matters more.",
            "Start with the 30-minute block",
        ),
        (
            "I have 18 minutes. Can I fit 20 minutes of reading and 5 minutes of notes?",
            "Which task",
        ),
        (
            "I have 15 minutes. Can I do 15 minutes of yoga and 10 minutes of drawing?",
            "Save the other task",
        ),
    ],
)
def test_explain_the_shortfall(text, expected):
    assert expected in minute_budget.answer(text)


@pytest.mark.parametrize(
    "text",
    [
        "I have 30 minutes. Can I fit 20 minutes of drawing and 10 minutes of walking?",
        "I have 50 minutes. Can I fit 20 minutes of drawing and 10 minutes of walking?",
        "I have 25 minutes. Can I fit 20 minutes of running or 15 minutes of walking?",
        "I have 20 minutes. Can I fit 15 minutes of yoga and 10 minutes of music simultaneously?",
        "I have 15 minutes. Can I fit 10 minutes of reading and 10 minutes of notes? Remind me.",
        "I have 12 minutes. I need 10 minutes of notes then 10 minutes of cleaning. Will both fit? Cleaning matters more.",
        "I have 15 minutes. Can I fit 10 minutes of reading and 10 minutes of notes? I have 40 minutes later.",
        "I have 15 minutes. Can I fit 10 minutes of reading and 10 minutes of notes while commuting?",
        "I have 9 minutes. Can I do 6 minutes of running and 6 minutes of sprints at the end?",
        "I have 25 minutes. Can I fit 20 minutes of tennis and 15 minutes of a lesson? Practice matters more.",
        "I have 25 minutes. I need 20 minutes of drawing and 10 minutes of walking.",
    ],
)
def test_skip_ambiguous_or_different_requests(text):
    assert minute_budget.answer(text) is None


def test_shortfall_never_attempts_a_booking(db, model_server):
    events = turn(
        db,
        "I have 55 minutes before the bus. Can I fit 40 minutes of piano and 30 minutes of study?",
    )
    assert "15 minutes short" in "".join(e.text for e in events if e.kind == "delta")
    assert not model_server.chats
    assert not any(e.kind in {"tool_call", "approval_request"} for e in events)


@pytest.mark.parametrize(
    "q",
    [
        "Plan my day.",
        "Plan my afternoon around a 2pm class.",
        "Help me plan my day. I have to send the invoice. Just propose it here.",
    ],
)
def test_proposals_cannot_produce_an_unrequested_card(db, model_server, q):
    proposal = tool_call(
        "add_event",
        {"title": "Piano", "date": "2030-01-02", "time": "10:30", "duration_min": 30},
    )
    model_server.script(final(tool_calls=[proposal]), reply("A suggestion."))
    events = turn(db, q)
    assert not any(e.kind in {"approval_request", "changed"} for e in events)
    [result] = [e.data for e in events if e.kind == "tool_result"]
    assert result["result"] == engine.NOT_AVAILABLE.format(name="add_event")
    assert chat_intent.proposal_scope(q, ("calculate", "add_event")) == ("calculate",)
    assert chat_intent.proposal_scope(q, ()) == ()


@pytest.mark.parametrize(
    "q",
    [
        "Plan my day and add a reminder to take the bus.",
        "Plan my morning. Book a call for 11.",
        "Plan my evening and look up a train.",
        "Remind me to plan my morning.",
        "Repeat “Plan my day.”",
        "Plan my day trip to the park.",
    ],
)
def test_priorities_do_not_block_mixed_or_unrelated_requests(q):
    assert chat_intent.proposal_scope(q, None) is None


def test_honest_limit_has_no_unnecessary_reads(db, model_server):
    events = turn(db, "Can you track my screen time?")
    assert "can’t monitor" in "".join(e.text for e in events if e.kind == "delta")
    assert not model_server.chats


@pytest.mark.parametrize(
    "q,amount",
    [
        (
            "I have half an hour before my class. I need twenty minutes for drills and another twenty to review notes. Can I finish both?",
            10,
        ),
        (
            "I have forty minutes. Can I fit thirty-five minutes of cello and ten minutes of reading?",
            5,
        ),
        (
            "I have an hour. Can I fit a forty minute review and a twenty-five minute walk?",
            5,
        ),
        (
            "I have a quarter of an hour. Can I do ten minutes of writing then ten minutes of errands?",
            5,
        ),
    ],
)
def test_literal_spoken_minutes(q, amount):
    assert f"{amount} minutes short" in minute_budget.answer(q)


@pytest.mark.parametrize(
    "q",
    [
        "I have an hour and a half. Can I do forty minutes of painting and forty minutes of reading?",
        "I have half an hour. Can I do ten minutes of step ups and another twenty pushups?",
        "I have between thirty and forty minutes. Can I fit twenty minutes of walking and forty minutes of editing?",
        "I have about half an hour. Can I fit twenty minutes of writing and twenty minutes of editing?",
        "I have a hundred minutes. Can I fit ninety-nine minutes of painting and twenty minutes of editing?",
    ],
)
def test_no_inferred_units_or_uncertain_times(q):
    assert minute_budget.answer(q) is None


def test_quoted_topic_and_standalone_restriction():
    assert chat_intent.chat_only("What does “event” mean? Don’t use tools.")
    assert not chat_intent.chat_only('Translate "Stop. No tools. Please."')


def test_declining_research_does_not_grant_more_access():
    q = "Plan my morning. No web research now."
    assert chat_intent.proposal_scope(
        q, ("web_search", "add_event", "list_events")
    ) == ("list_events",)
    assert chat_intent.proposal_scope("Plan my day. Research cameras.", None) is None


def test_restart_without_a_window_clarifies_before_any_model_or_tool(db, model_server):
    q = "I got distracted. Help me get back on track."
    events = turn(db, q)
    assert not model_server.chats
    assert not any(
        e.kind in {"approval_request", "changed", "tool_call", "tool_result"}
        for e in events
    )
    assert (
        "".join(e.text for e in events if e.kind == "delta")
        == "How much time do you have left today?"
    )
    assert chat_intent.proposal_scope(q, ("calculate", "add_event")) == ("calculate",)
    assert chat_intent.proposal_scope(q, ()) == ()


def test_just_listen_accepts_an_explicit_pause_without_advice(db, model_server):
    events = turn(db, "I’ve had enough advice for today. Please just listen.")
    assert not model_server.chats
    assert (
        "".join(e.text for e in events if e.kind == "delta")
        == "Understood. I’ll leave it there."
    )


@pytest.mark.parametrize(
    "text",
    [
        "What is on my calendar tomorrow morning?",
        "What's on my calendar on Wednesday?",
        "What do I have in my calendar this evening?",
        "Please show me my calendar for today.",
    ],
)
def test_standalone_calendar_read_stays_on_calendar(db, model_server, text):
    assert chat_intent.calendar_scope(text, ("list_reminders",)) == ()
    model_server.script(
        final(tool_calls=[tool_call("list_reminders", {})]), reply("Unavailable.")
    )
    events = turn(db, text)
    assert {s["function"]["name"] for s in model_server.chats[0].json["tools"]} == {
        "list_events"
    }
    [result] = [e.data for e in events if e.kind == "tool_result"]
    assert not result["ok"]
    assert not any(e.kind in {"show", "approval_request"} for e in events)


@pytest.mark.parametrize(
    "text",
    [
        "Check my calendar and reminders for tomorrow morning.",
        "What is on my calendar? Then remind me to call Sam.",
        'Translate "What is on my calendar?"',
        "Am I free tomorrow morning?",
    ],
)
def test_calendar_list_does_not_capture_mixed_or_quoted_questions(text):
    assert chat_intent.calendar_scope(text, None) is None
