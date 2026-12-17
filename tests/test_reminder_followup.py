"""Keep an unsaved reminder separate from items on screen throughout a conversation."""

import pytest
from fake_model_server import final, reply, tool_call

from assistant import clock
from assistant.agent import engine
from assistant.tools import store


@pytest.fixture
def session(tmp_path):
    with store.temporary_database() as conn, clock.pinned("2026-12-15"):
        conn.execute(
            "INSERT INTO reminders(text, date, time) VALUES ('Collect prints','2026-12-16','15:20')"
        )
        yield tmp_path / "log.db", conn


def ask(path, text, tools=None):
    events = list(
        engine.run_turn(
            "studio",
            text,
            settings=engine.Settings(tools=tools),
            db_path=path,
            surface="web",
        )
    )
    return events[-1]


def resolve(path, card, yes):
    assert card.kind == "approval_request"
    return list(
        engine.resolve_approval("studio", card.data["request_id"], yes, db_path=path)
    )[-1]


def request(name, **args):
    return final(tool_calls=[tool_call(name, args)])


def contents(rows):
    return [
        tuple(r)
        for r in rows.execute("select text,date,time from reminders order by id")
    ]


ORIGINAL = ("Collect prints", "2026-12-16", "15:20")
START = "Remind me to pack the blue apron 30 minutes before that pottery session."
AGAIN = "Make that reminder for packing the blue apron tomorrow at 2:10 pm instead."


@pytest.mark.parametrize(
    ("delay", "expected"),
    [
        ("ten minutes", "09:28"),
        ("15 mins", "09:33"),
        ("twenty-five minutes from now", "09:43"),
        ("half an hour", "09:48"),
        ("an hour", "10:18"),
    ],
)
def test_explicit_delay_is_independent_of_last_discussed_event(
    session, model_server, monkeypatch, delay, expected
):
    path, rows = session
    monkeypatch.setenv("ASSISTANT_LOCAL_TIME", "09:18:00")
    model_server.script(reply("Your collection is due at 9:32 AM."))
    ask(path, "When is the collection due?")
    card = ask(path, f"Remind me to test the motor in {delay}.")
    assert card.kind == "approval_request"
    assert card.data["args"] == {
        "text": "Test the motor",
        "time": expected,
        "date": "2026-12-15",
    }
    assert contents(rows) == [ORIGINAL]
    monkeypatch.setenv("ASSISTANT_LOCAL_TIME", "09:22:00")
    resolve(path, card, True)
    assert contents(rows) == [ORIGINAL, ("Test the motor", "2026-12-15", expected)]
    assert len(model_server.chats) == 1


def test_ambiguous_delay_does_not_create_a_card(session, model_server):
    path, rows = session
    answer = ask(path, "Remind me to check in ten or twenty minutes.")
    assert answer.kind == "done" and "?" in answer.text
    assert not model_server.chats and contents(rows) == [ORIGINAL]


def test_relative_time_requires_the_event_clock_before_any_change(
    session, model_server
):
    path, rows = session
    model_server.script(
        request("add_reminder_from_now", text="Pack the blue apron", minutes=30)
    )
    question = ask(path, START)
    assert question.kind == "done" and question.text.count("?") == 1
    assert not engine.pending_approval("studio", db_path=path)
    assert contents(rows) == [ORIGINAL]
    card = ask(path, "It starts tomorrow at 3 pm.")
    assert card.kind == "approval_request" and card.text == "add_reminder"
    assert card.data["args"]["time"] == "14:30"
    assert card.data["args"]["date"] == "2026-12-16"
    assert contents(rows) == [ORIGINAL]
    assert not model_server.chats
    result = resolve(path, card, True)
    assert result.kind == "done"
    assert not model_server.chats
    assert not engine.pending_approval("studio", db_path=path)
    assert contents(rows) == [ORIGINAL, ("Pack the blue apron", "2026-12-16", "14:30")]


@pytest.mark.parametrize("decline", [True, False])
def test_correcting_a_proposed_add_never_rewrites_an_existing_row(
    session, model_server, decline
):
    path, rows = session
    model_server.script(
        request("list_reminders", date="2026-12-16"),
        reply("One."),
        request(
            "add_reminder", text="Pack the blue apron", date="2026-12-16", time="14:30"
        ),
    )
    ask(path, "List my reminders for tomorrow.")
    card = ask(path, "Remind me to pack the blue apron tomorrow at 2:30 pm.")
    if decline:
        model_server.script(reply("It is still pending."))
        result = resolve(path, card, False)
        assert "pending" not in result.text.lower()
    model_server.script(
        request(
            "update_reminder",
            number=1,
            text="Pack the blue apron",
            date="2026-12-16",
            time="14:10",
        )
    )
    new_card = ask(path, AGAIN)
    assert new_card.kind == "approval_request" and new_card.text == "add_reminder"
    assert new_card.data["args"] == {
        "text": "Pack the blue apron",
        "date": "2026-12-16",
        "time": "14:10",
    }
    assert contents(rows) == [ORIGINAL]
    with pytest.raises(engine.ApprovalError):
        resolve(path, card, True)
    resolve(path, new_card, True)
    assert contents(rows) == [ORIGINAL, ("Pack the blue apron", "2026-12-16", "14:10")]
    with pytest.raises(engine.ApprovalError):
        resolve(path, new_card, True)


@pytest.mark.parametrize(
    ("message", "at", "day"),
    [
        (
            "Remind me to start the oven 20 minutes before tomorrow at 12:10 am.",
            "23:50",
            "2026-12-15",
        ),
        (
            "Remind me to call Sam 1 hour after 2027-01-07 at 23:30.",
            "00:30",
            "2027-01-08",
        ),
    ],
)
def test_explicit_offset_can_cross_midnight(session, model_server, message, at, day):
    path, rows = session
    card = ask(path, message)
    assert card.kind == "approval_request" and card.text == "add_reminder"
    assert (card.data["args"]["date"], card.data["args"]["time"]) == (day, at)
    assert contents(rows) == [ORIGINAL]
    resolve(path, card, False)
    assert not model_server.chats


def test_anchor_is_one_turn_only_and_never_expands_scope(session, model_server):
    path, rows = session
    ask(path, START)
    model_server.script(reply("Okay."), reply("Okay."), reply("Okay."))
    ask(path, "Forget that.")
    assert ask(path, "It starts tomorrow at 3 pm.").kind == "done"
    ask(path, START)
    assert ask(path, "Tomorrow at 3 pm.", tools=("list_reminders",)).kind == "done"
    assert contents(rows) == [ORIGINAL]


def test_unclear_clock_never_falls_back_to_now(session, model_server):
    path, rows = session
    ask(path, START)
    model_server.script(request("add_reminder_from_now", minutes=20, text="Pack"))
    response = ask(path, "Tomorrow at 3.")
    assert response.kind == "done" and response.text.count("?") == 1
    assert contents(rows) == [ORIGINAL]


def test_different_target_after_refusal_needs_clarification(session, model_server):
    path, rows = session
    model_server.script(
        request(
            "add_reminder", text="Pack the blue apron", date="2026-12-16", time="14:30"
        )
    )
    declined = ask(path, "Remind me to pack the blue apron tomorrow at 2:30 pm.")
    resolve(path, declined, False)
    model_server.script(
        request("update_reminder", reminder_id=1, text="Get bread", time="12:10")
    )
    answer = ask(
        path, "Make that reminder for getting bread tomorrow at 12:10 pm instead."
    )
    assert answer.kind == "done" and answer.text.count("?") == 1
    assert contents(rows) == [ORIGINAL]


def test_short_correction_cannot_use_a_stored_id_after_decline(session, model_server):
    path, rows = session
    model_server.script(
        request("add_reminder", text="Board train", date="2026-12-16", time="14:30"),
        request("update_reminder", reminder_id=1, time="14:10"),
    )
    card = ask(path, "Remind me to board the train tomorrow at 2:30 pm.")
    resolve(path, card, False)
    answer = ask(path, "Move it to the afternoon.")
    assert answer.kind == "done" and answer.text.count("?") == 1
    assert not engine.pending_approval("studio", db_path=path)
    assert contents(rows) == [ORIGINAL]


def test_one_calculated_card_is_frozen_after_reopen(session, model_server, tmp_path):
    path, rows = session
    question = ask(path, "Remind me to text Jun half an hour before the concert.")
    assert question.kind == "done" and question.text.count("?") == 1
    another = tmp_path / "restored.db"
    import sqlite3
    from contextlib import closing

    with (
        closing(sqlite3.connect(path)) as source,
        closing(sqlite3.connect(another)) as dest,
    ):
        source.backup(dest)
    card = ask(another, "Tomorrow at 1 pm.")
    assert card.kind == "approval_request" and card.data["args"]["time"] == "12:30"
    with clock.pinned("2026-12-16"):
        resolve(another, card, True)
    assert contents(rows) == [ORIGINAL, ("Text Jun", "2026-12-16", "12:30")]
    assert not model_server.chats


@pytest.mark.parametrize(
    "message",
    [
        "Actually, tomorrow at 4 pm instead.",
        "No, a little later.",
        "4 pm works better.",
    ],
)
def test_unsaved_add_cannot_redirect_to_an_unmentioned_reminder(
    session, model_server, message
):
    path, rows = session
    model_server.script(
        request("add_reminder", text="Pack the easel", date="2026-12-16", time="15:00"),
        request("update_reminder", reminder_id=1, text="Pack the easel", time="16:00"),
    )
    card = ask(path, "Remind me to pack the easel tomorrow at 3 pm.")
    resolve(path, card, False)
    response = ask(path, message)
    assert response.kind == "done" and response.text.count("?") == 1
    assert not engine.pending_approval("studio", db_path=path)
    assert contents(rows) == [ORIGINAL]


def test_an_incomplete_start_time_needs_a_date(session, model_server):
    path, rows = session
    ask(path, START)
    model_server.script(request("add_reminder_from_now", minutes=30, text="Pack"))
    response = ask(path, "It starts at 3 pm.")
    assert response.kind == "done" and response.text.count("?") == 1
    assert contents(rows) == [ORIGINAL]


@pytest.mark.parametrize(
    "answer", ["It starts Thursday at 3 pm.", "At 3 pm on Thursday."]
)
def test_weekday_anchor_and_repeated_request_keep_the_calculation(
    session, model_server, answer
):
    path, rows = session
    assert (
        ask(
            path, "Remind me to bring my boots half an hour before the hike."
        ).text.count("?")
        == 1
    )
    first = ask(path, answer)
    assert first.data["args"] == {
        "text": "Bring my boots",
        "date": "2026-12-17",
        "time": "14:30",
    }
    resolve(path, first, False)
    second = ask(
        path, "Actually, remind me to bring my boots at 2:10 pm on Thursday instead."
    )
    assert second.text == "add_reminder"
    assert second.data["args"] == {**first.data["args"], "time": "14:10"}
    assert contents(rows) == [ORIGINAL]
    resolve(path, second, True)
    assert contents(rows) == [ORIGINAL, ("Bring my boots", "2026-12-17", "14:10")]
    assert not model_server.chats


@pytest.mark.parametrize(
    "answer", ["It starts next Friday at 1 pm.", "Thursday at 3.", "Tuesday at 2 pm."]
)
def test_unclear_weekday_reply_cannot_discard_offset(session, model_server, answer):
    path, rows = session
    ask(path, START)
    result = ask(path, answer)
    assert result.kind == "done" and result.text.count("?") == 1
    assert not model_server.chats and not engine.pending_approval(
        "studio", db_path=path
    )
    assert contents(rows) == [ORIGINAL]


@pytest.mark.parametrize(
    "stamp, expected",
    [
        ("at 3.15 tomorrow afternoon", "15:15"),
        ("tomorrow afternoon at 3:15", "15:15"),
        ("at three fifteen tomorrow afternoon", "15:15"),
        ("at 3 15 tomorrow afternoon", "15:15"),
        ("tomorrow morning at eight oh five", "08:05"),
        ("at three forty-seven p.m. tomorrow", "15:47"),
        ("tomorrow at 3.15 p.m.", "15:15"),
        ("tomorrow evening at 18:35", "18:35"),
        ("at 12.10 tomorrow afternoon", "12:10"),
    ],
)
def test_dated_spoken_clock_preserves_title_and_minutes(
    session, model_server, stamp, expected
):
    path, rows = session
    card = ask(path, f"Please remind me to measure 3.15 liters {stamp}.")
    assert card.kind == "approval_request" and card.text == "add_reminder"
    assert card.data["args"] == {
        "text": "Measure 3.15 liters",
        "date": "2026-12-16",
        "time": expected,
    }
    assert contents(rows) == [ORIGINAL]
    resolve(path, card, True)
    assert contents(rows) == [ORIGINAL, ("Measure 3.15 liters", "2026-12-16", expected)]
    assert not model_server.chats


@pytest.mark.parametrize(
    "stamp",
    [
        "at 3.15 tomorrow",
        "at three fifteen tomorrow",
        "tomorrow morning at 9:60",
        "tomorrow at three seventy",
        "at 3:15 am tomorrow afternoon",
        "at 12.15 tomorrow morning",
        "tomorrow evening at 1:15",
    ],
)
def test_uncertain_spoken_clock_asks_once_before_corrected_proposal(
    session, model_server, stamp
):
    path, rows = session
    question = ask(path, f"Remind me to feed the fish {stamp}.")
    assert question.kind == "done" and question.text.count("?") == 1
    assert not engine.pending_approval("studio", db_path=path)
    corrected = ask(path, "Tomorrow morning at seven twenty.")
    assert corrected.kind == "approval_request"
    assert corrected.data["args"] == {
        "text": "Feed the fish",
        "date": "2026-12-16",
        "time": "07:20",
    }
    assert not model_server.chats and contents(rows) == [ORIGINAL]


def test_spoken_clock_keeps_scope_and_unsaved_target(session, model_server):
    path, rows = session
    request = "Remind me to practice at 4.35 tomorrow afternoon."
    assert ask(path, request, tools=("list_events",)).kind == "done"
    assert not engine.pending_approval("studio", db_path=path)
    resolve(path, ask(path, request), False)
    changed = ask(path, "Remind me to pay the bill tomorrow morning at 10.35.")
    assert changed.text.count("?") == 1 and not engine.pending_approval(
        "studio", db_path=path
    )
    assert contents(rows) == [ORIGINAL] and not model_server.chats


def test_spoken_clock_cannot_choose_between_two_dates(session, model_server):
    path, rows = session
    question = ask(
        path, "Remind me to practice today or tomorrow afternoon at three fifteen."
    )
    assert question.text.count("?") == 1
    assert not engine.pending_approval("studio", db_path=path)
    assert contents(rows) == [ORIGINAL] and not model_server.chats


@pytest.mark.parametrize("clock_text", ["4:20", "4.20", "4 20", "four twenty"])
@pytest.mark.parametrize("reply_text", ["Four twenty p.m.", "4.20 pm.", "At 4:20 PM."])
def test_short_clock_answer_preserves_the_specific_day_and_task(
    session, model_server, clock_text, reply_text
):
    path, rows = session
    question = ask(path, f"Remind me to pack the sketchbook tomorrow at {clock_text}.")
    assert (
        question.kind == "done"
        and question.text.count("?") == 1
        and "December 16" in question.text
    )
    assert not engine.pending_approval("studio", db_path=path)
    with clock.pinned("2026-12-16"):
        card = ask(path, reply_text)
    assert card.kind == "approval_request"
    assert card.data["args"] == {
        "text": "Pack the sketchbook",
        "date": "2026-12-16",
        "time": "16:20",
    }
    resolve(path, card, False)
    assert contents(rows) == [ORIGINAL] and not model_server.chats


def test_a_specific_day_does_not_allow_a_guess_after_another_unclear_time(
    session, model_server
):
    path, rows = session
    ask(path, "Remind me to call Eve tomorrow at 4:20.")
    second = ask(path, "Three forty.")
    assert second.text.count("?") == 1 and "December 16" in second.text
    assert not engine.pending_approval("studio", db_path=path)
    assert not model_server.chats and contents(rows) == [ORIGINAL]
