"""Clock comparisons use the person's explicit times, without a model or a calendar."""

import pytest
import test_snapshot
from fake_model_server import reply
from test_snapshot import THREAD, turn

from assistant.agent import time_check
from assistant.conversations import record

db = test_snapshot.db


@pytest.mark.parametrize(
    "text, expected",
    [
        (
            (
                "Tell me honestly if this works. My train leaves at 8:10. "
                "I can leave home at 8:02, the walk takes 13 minutes, and I'll make it, right?"
            ),
            "No. You'd arrive at 8:15, 5 minutes late. The latest start is 7:57.",
        ),
        (
            (
                "I'm sure I can start the 27-minute scan at 1:48 pm and finish by 2:10 pm. "
                "Am I right? What's the latest possible start?"
            ),
            "No. You'd finish at 2:15 PM, 5 minutes late. The latest start is 1:43 PM.",
        ),
        (
            (
                "My studio booking ends at 6:11 pm. Packing takes 18 minutes. "
                "If I start packing at 5:47 pm, I have six minutes left over. Is that right?"
            ),
            "Yes. You'd finish at 6:05 PM with 6 minutes to spare. The latest start is 5:53 PM.",
        ),
    ],
)
def test_direct_turn_matches_display_and_history(model_server, db, text, expected):
    model_server.script(reply("Guess."))
    events = turn(db, text)
    assert not model_server.chats
    assert not any(
        e.kind in {"tool_call", "approval_request", "changed", "show", "model_call"}
        for e in events
    )
    assert (
        "".join(e.text for e in events if e.kind == "delta")
        == events[-1].text
        == expected
    )
    assert record.messages(THREAD, db_path=db)[-1].content == expected


@pytest.mark.parametrize(
    "text, expected",
    [
        (
            "If I leave at 9:53 will I make it? The bus departs at 10:05. It takes 13 minutes.",
            "No. You'd arrive at 10:06, 1 minute late. The latest start is 9:52.",
        ),
        (
            "Can we begin the 19-minute rehearsal at 11:48 a.m. and finish by 12:08 p.m.?",
            "Yes. You'd finish at 12:07 PM with 1 minute to spare. The latest start is 11:49 AM.",
        ),
        (
            "If I start at 17:56, can I be done by 18:10? It takes 14 minutes.",
            "You'd finish at 18:10, exactly at the deadline. Starting at 17:56 leaves no buffer.",
        ),
        (
            (
                "The gallery closes at 16:12. If I start the 12-minute tour at 15:52, "
                "I’ll have ten minutes to spare. Correct?"
            ),
            "No. You'd finish at 16:04 with 8 minutes to spare. The latest start is 16:00.",
        ),
        (
            (
                "It takes 41 minutes. I start at 12:25 pm and need to finish by 1 pm. "
                "What is the latest start time?"
            ),
            "You'd finish at 1:06 PM, 6 minutes late. The latest start is 12:19 PM.",
        ),
    ],
)
def test_new_comparisons(text, expected):
    assert time_check.answer(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "I start at 8:00. Can I finish by 8:30?",
        "The walk takes 20 minutes. Can I leave at 8:20?",
        "I start at 9:00. It takes 20 minutes. I finish by 9:30.",
        "Can I start at 13:05 PM and finish by 2 PM? It takes 5 minutes.",
        "Can I start at 8:65 and finish by 9:00? It takes 5 minutes.",
        "I start at 7:40 and finish by 8 pm. It takes 10 minutes. Right?",
        "I start at 11:58 pm. Can I finish by 12:30 am? It takes 23 minutes.",
        "I start at 23:57. Can I finish by 23:59? It takes 3 minutes.",
        "I start at 00:01. Can I finish by 00:06? It takes 10 minutes.",
        "I start at 7:40. It takes about 8 minutes. Can I finish by 7:45?",
        "If I start at 9:32 or 9:45, can I finish by 10:00? It takes 22 minutes.",
        "Can I start at 9:32 and finish by 10:00? Setup takes 12 minutes and work takes 27 minutes.",
        "I'm not sure. Can I start at 9:32 and finish by 10:00? It takes 22 minutes.",
        "Can I start at 9:32 and finish before 10:00? It takes 28 minutes.",
        "Translate 'Can I start at 9:32 and finish by 10:00? It takes 22 minutes.'",
        "Send this to Morgan. Can I start at 9:32 and finish by 10:00? It takes 22 minutes.",
        "Start a 12-minute timer at 7:52 and finish by 8:05. Right?",
    ],
)
def test_ambiguous_incomplete_or_different_request(text):
    assert time_check.answer(text) is None


def test_second_task_stays_with_normal_conversation(model_server, db):
    model_server.script(reply("Which reminder?"))
    events = turn(
        db,
        "I leave at 8:15. It takes 9 minutes. Can I arrive by 8:30? Remind me to pack.",
    )
    assert len(model_server.chats) == 1
    assert events[-1].text == "Which reminder?"


@pytest.mark.parametrize(
    "start,length,window",
    [
        ("9:45 AM", "40 minutes", "9:45 AM to 10:25 AM"),
        ("11:30 AM", "one hour", "11:30 AM to 12:30 PM"),
        ("12 PM", "two hours", "12 PM to 2 PM"),
        ("20:05", "90 minutes", "20:05 to 21:35"),
    ],
)
def test_one_mail_preview_can_supply_a_complete_interval(start, length, window):
    from assistant.agent.time_check import mail_interval

    preview = {
        "sender": "Asha Lee",
        "subject": "Ceramics studio tour",
        "text": f"Your appointment starts Friday, December 18 at {start}. It lasts {length}.",
    }
    result = mail_interval(
        "Check my email about the ceramics studio tour. When does it begin and end?",
        preview,
    )
    assert f"Friday, December 18, {window}." in result
    assert "email preview" in result


@pytest.mark.parametrize(
    "text",
    [
        "We are booked for Tuesday, November 31 at 10 AM. It lasts one hour.",
        "We were booked for Tuesday, November 10 at 10 AM. It lasts one hour.",
        "We are booked for Tuesday, November 10 at 10 AM. It lasts one hour. Moved to noon.",
        "We are booked for Tuesday, November 10 at 10 AM. It lasts one hour. Arrive at 9:15.",
        "We are booked for Tuesday, November 10 at 10 AM. It lasts one hour. Unless it rains.",
        "We are booked for Tuesday, November 10 at 10 AM. It lasts one hour. …",
        "We are booked for Tuesday, November 10 at 10 AM.",
        "We are booked for Tuesday, November 10 at 11 PM. It lasts two hours.",
        "We are booked for Tuesday, November 10 at 11:70 PM. It lasts one hour.",
    ],
)
def test_mail_interval_refuses_partial_conflicting_or_unclear_previews(text):
    from assistant.agent.time_check import mail_interval

    preview = {
        "sender": "events@example.org",
        "subject": "Bread making class",
        "text": text,
    }
    assert (
        mail_interval(
            "Check my email for the bread making class. What are the hours?", preview
        )
        is None
    )


def test_unmatched_sender_or_unrelated_question_leaves_the_ordinary_mail_answer():
    from assistant.agent.time_check import mail_interval

    preview = {
        "sender": "Kai",
        "subject": "Bread making class",
        "text": "We are booked for Tuesday, November 10 at 10 AM. It lasts one hour.",
    }
    for q in [
        "Find the email from Becca. What are the bread making class hours?",
        "Check my email for the bread making class. What hours and where is it?",
        "Check my email for the tea class. What hours did Kai book?",
        "Check my email from Kai about the bread making class. What should I bring?",
    ]:
        assert mail_interval(q, preview) is None
    assert mail_interval("What hours?", None) is None
