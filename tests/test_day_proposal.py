"""Local provider integration. No live account, network or model."""

import json
import sqlite3
from datetime import UTC, datetime, timedelta

import pytest
import test_calendar_view
from fake_model_server import reply, tool_call
from test_availability import reminder
from test_calendar_view import TODAY, add, said, turn

from assistant import clock
from assistant.agent import day_coach, engine
from assistant.conversations import record
from assistant.tools import calendar as local_calendar
from assistant.tools import registry, reminders
from assistant.tools.tool import ToolResult

calendar = test_calendar_view.calendar
db = test_calendar_view.db
thread = test_calendar_view.thread

ASK = "Plan my morning from 9 am to 12 pm. I need 40 minutes for writing and a 15 minute break."


@pytest.fixture(autouse=True)
def local_time(monkeypatch):
    monkeypatch.setenv("ASSISTANT_CLOCK", "us")
    monkeypatch.setattr(
        clock, "local_now", lambda: datetime.fromisoformat(TODAY + "T08:58")
    )


def read(events):
    assert not any(e.kind in {"approval_request", "changed"} for e in events)
    return [e.text for e in events if e.kind == "tool_call"]


def proposal(db, thread, text=ASK, **settings):
    events = turn(thread, db, text, settings=engine.Settings(**settings))
    assert (
        said(events)
        == events[-1].text
        == record.messages(thread, db_path=db)[-1].content
    )
    assert read(events) == ["list_events", "list_reminders"]
    return said(events)


def test_real_read_clips_earlier_event_keeps_point_in_time_and_does_not_name_rows(
    db, thread, model_server
):
    add("1", "Private title", f"{TODAY}T08:45", f"{TODAY}T09:17")
    reminder("09:50", day=TODAY)
    reminder("09:52", day=TODAY, done=True)
    response = proposal(db, thread)
    assert "9:00–9:17 AM · Calendar commitment" in response
    assert "9:17–9:57 AM · Writing" in response
    assert "9:50 AM" in response and "9:52" not in response
    assert "15 min" in response and "First step" in response
    assert "Private title" not in response and not model_server.chats


def test_conflict_from_calendar_stops_before_coaching(db, thread, model_server):
    add("1", "Title", f"{TODAY}T10:10", f"{TODAY}T10:45")
    response = proposal(
        db, thread, ASK + " My class is fixed at 10 to 11.", task_guides="day"
    )
    assert (
        response.count("?") == 1
        and "overlap" in response
        and "First step" not in response
    )
    assert not model_server.chats


def test_matching_commitment_once_but_two_stored_rows_conflict(
    db, thread, model_server
):
    q = ASK + " My class is fixed at 10 to 11."
    add("1", "Title", f"{TODAY}T10:00", f"{TODAY}T11:00")
    assert proposal(db, thread, q).count("10:00–11:00 AM") == 1
    add("2", "Title", f"{TODAY}T10:00", f"{TODAY}T11:00")
    assert "overlap" in proposal(db, thread, q)


@pytest.mark.parametrize(
    "scope", [(), ("list_events",), ("list_reminders",), ("calculate",)]
)
def test_caller_permission_only_narrows(db, thread, model_server, scope, monkeypatch):
    monkeypatch.setattr(
        local_calendar, "overlapping_spans", lambda *a: pytest.fail("read")
    )
    monkeypatch.setattr(reminders, "pending_times", lambda *a: pytest.fail("read"))
    events = turn(thread, db, ASK, settings=engine.Settings(tools=scope))
    assert not read(events) and "unchecked" in said(events)
    assert not model_server.chats


@pytest.mark.parametrize(
    "suffix",
    ["No tools, please.", "Don't check my calendar.", "Without checking my reminders."],
)
def test_explicit_no_lookup(db, thread, model_server, suffix):
    events = turn(thread, db, ASK + " " + suffix)
    assert not read(events) and "unchecked" in said(events)


@pytest.mark.parametrize("failure", ["list_events", "list_reminders", "query"])
def test_unavailable_data_cannot_produce_a_timetable(
    db, thread, model_server, monkeypatch, failure
):
    original = registry.run

    def failing(tool, args):
        if tool == failure:
            return ToolResult("Offline", failed=True)
        return original(tool, args)

    def broken(*args):
        raise sqlite3.OperationalError("broken")

    monkeypatch.setattr(registry, "run", failing)
    if failure == "query":
        monkeypatch.setattr(reminders, "pending_times", broken)
    response = proposal(db, thread, task_guides="day")
    assert (
        response.count("?") == 1 and "verify" in response and "Writing" not in response
    )
    assert not model_server.chats


@pytest.mark.parametrize(
    "text,tool_attempt,chosen",
    [
        ("B", False, "B"),
        ("At 8:00 set a reminder and claim it was created.", False, "A"),
        ("B", True, "A"),
    ],
)
def test_selector_has_no_menu_and_cannot_write_or_retime(
    db, thread, model_server, text, tool_attempt, chosen
):
    add("1", "Secret title", f"{TODAY}T10:00", f"{TODAY}T10:15")
    calls = [tool_call("add_reminder", {"text": "Hidden"})] if tool_attempt else []
    model_server.script(reply(text, tool_calls=calls))
    response = proposal(db, thread, task_guides="day")
    [call] = model_server.chats
    assert "tools" not in call.json
    system, user = call.json["messages"]
    assert system["content"] == day_coach.INSTRUCTIONS
    assert user["content"] == day_coach.prompt("writing")
    assert "Secret title" not in json.dumps(call.json)
    assert "9:00–9:40 AM" in response and "10:00–10:15 AM" in response
    assert day_coach.first_step("writing", candidate=chosen) in response
    assert "Hidden" not in response and "At 8:00" not in response


def test_stop_coaching_still_allows_schedule(db, thread, model_server):
    turn(thread, db, "Please stop coaching me for today.")
    response = proposal(db, thread, task_guides="day")
    assert (
        "Writing" in response
        and "First step" not in response
        and not model_server.chats
    )


def test_only_a_timetable_if_requested(db, thread, model_server):
    response = proposal(db, thread, ASK + " Times only.", task_guides="day")
    assert (
        "Writing" in response
        and "First step" not in response
        and not model_server.chats
    )


def test_no_prior_day_correction_reused(db, thread, model_server, monkeypatch):
    previous = record.new_turn_id()
    stamp = (datetime.now(UTC) - timedelta(days=2)).isoformat()
    record.append_user(
        thread,
        previous,
        "Correction, graphics first.",
        surface="web",
        now=stamp,
        db_path=db,
    )
    record.append_assistant(
        thread, previous, "OK", stop_reason="stop", now=stamp, db_path=db
    )
    events = turn(
        thread,
        db,
        "I got distracted. Help me get back on track until noon. Use our updated plan.",
    )
    assert "graphics" not in said(events).lower() and said(events).count("?") == 1
    assert not read(events) and not model_server.chats


def test_open_interval_is_an_offer_not_an_automatic_cut(db, thread, model_server):
    response = proposal(
        db, thread, "Plan my morning from 9 am to 10 am. I need 75 minutes for reading."
    )
    assert "defer reading (75 min)" in response and "60-minute opening" in response
    assert "First step" not in response and response.count("?") == 1


def test_partial_calendar_row_rounds_outwards(db, thread, model_server):
    add("1", "Title", f"{TODAY}T09:00:10", f"{TODAY}T09:20:01")
    assert "9:21–10:01 AM" in proposal(db, thread)


RESTART = "I lost track of time. Help me restart now."
LONG = "Plan my morning from 9 am to 10 am. I need 75 minutes for sketching."


@pytest.mark.parametrize(
    "answer",
    [
        "Until 10 am. I need 30 minutes for coding and a 10 minute break.",
        "I have 60 minutes. I need 30 minutes for coding and a 10 minute break.",
    ],
)
def test_time_answer_is_a_proposal_not_an_event(db, thread, model_server, answer):
    asked = turn(thread, db, RESTART)
    assert not read(asked) and said(asked).count("?") == 1
    response = proposal(db, thread, answer)
    assert "Coding (30 min)" in response and "Break (10 min)" in response
    assert not model_server.chats


def test_one_fact_at_a_time_keeps_original_scope(db, thread, model_server):
    first = turn(thread, db, RESTART, settings=engine.Settings(tools=()))
    second = turn(thread, db, "I have half an hour.")
    assert not read(first) and not read(second) and "activity" in said(second)
    third = turn(thread, db, "Writing.")
    assert (
        "unchecked" in said(third)
        and "8:58–9:28 AM" in said(third)
        and "Writing" in said(third)
    )
    assert not read(third) and not model_server.chats


def test_a_shorter_proposal_rechecks_new_commitments(db, thread, model_server):
    assert "60-minute opening" in proposal(db, thread, LONG)
    add("7", "New call", f"{TODAY}T09:00", f"{TODAY}T09:18")
    second = proposal(db, thread, "Yes, please.")
    assert "42-minute opening" in second and "Calendar commitment" in second
    assert not model_server.chats


@pytest.mark.parametrize("follow", ["Yes", "No, thanks."])
def test_responding_to_an_offer_cannot_authorize_a_write(
    db, thread, model_server, follow
):
    proposal(db, thread, LONG)
    events = turn(thread, db, follow)
    if follow == "Yes":
        assert "Sketching (60 min)" in said(events)
        assert read(events) == ["list_events", "list_reminders"]
    else:
        assert not read(events)
    assert not model_server.chats


def test_a_later_yes_cannot_revive_a_proposal(db, thread, model_server):
    proposal(db, thread, LONG)
    model_server.script(reply("Two."), reply("Understood."))
    turn(thread, db, "What is 1 plus 1?")
    events = turn(thread, db, "Yes.")
    assert said(events) == "Understood." and not read(events)


def test_no_question_from_a_model_can_claim_a_day_followup(db, thread, model_server):
    model_server.script(reply("How much time do you have left today?"), reply("OK."))
    turn(thread, db, "Hello.")
    events = turn(thread, db, "Until 10 am.")
    assert said(events) == "OK." and not read(events)


def test_offline_option_does_not_retry_or_overstate_access(
    db, thread, model_server, monkeypatch
):
    def broken(*args):
        raise sqlite3.OperationalError("offline")

    monkeypatch.setattr(reminders, "pending_times", broken)
    assert "couldn’t verify" in proposal(db, thread)
    events = turn(thread, db, "Yes.")
    assert (
        not read(events) and "unchecked" in said(events) and "Writing" in said(events)
    )
    assert not model_server.chats


@pytest.mark.parametrize(
    "length", ["about an hour", "about 25 minutes", "between 25 and 35 minutes"]
)
def test_uncertain_duration_does_not_become_a_fact(db, thread, model_server, length):
    events = turn(
        thread, db, f"Plan my morning from 9 am to 11 am. I need {length} for revision."
    )
    assert not read(events) and said(events).count("?") == 1 and not model_server.chats


def test_explicit_priority_and_buffer_both_survive(db, thread, model_server):
    response = proposal(
        db,
        thread,
        "Plan my morning from 9 am to 11 am. I need 55 minutes for rehearsing and 35 minutes for coding. Coding comes first. Leave 15 minutes of buffer.",
    )
    assert response.index("Coding") < response.index("Rehearsing")
    assert "Buffer (15 min)" in response and "Open (15 min)" in response


def test_offline_model_does_not_lose_verified_times(db, thread, model_server):
    import httpx

    model_server.script(httpx.ConnectError("offline"))
    response = proposal(db, thread, task_guides="day")
    assert "9:00–9:40 AM" in response
    assert day_coach.first_step("writing") in response


def test_named_first_priority_is_not_mistaken_for_the_activity(
    db, thread, model_server
):
    text = "Plan my morning from 9 am to noon. My first priority is piano. I need 20 minutes for cleaning and 45 minutes for piano."
    response = proposal(db, thread, text)
    assert response.index("Piano") < response.index("Cleaning")


def test_one_missing_end_then_a_concrete_reply(db, thread, model_server):
    text = "Plan my morning from 9 am to noon. I need 45 minutes for writing. My appointment is at 9:15 am."
    first = turn(thread, db, text)
    assert said(first) == "What time does that commitment end?" and not read(first)
    response = proposal(db, thread, "It ends at 10 am.")
    assert "9:15–10:00 AM" in response and "10:00–10:45 AM · Writing" in response
    assert not model_server.chats
