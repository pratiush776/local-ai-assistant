"""Reminder action checks on real reminder rows, without a model or network."""

import pytest

from assistant.agent import snapshot
from assistant.agent.reminder_action import clarification
from assistant.app_view import Ref
from assistant.tools import registry, store


@pytest.fixture
def reminders():
    with store.temporary_database() as conn:
        conn.executemany(
            "INSERT INTO reminders (text, date) VALUES (?, ?)",
            [
                ("Return library books", "2026-12-15"),
                ("Return library books", "2026-12-18"),
                ("Call mom", "2026-12-18"),
                ("Call the bank", "2026-12-18"),
            ],
        )
        yield conn


def checked(message, tool, **args):
    assert registry.check(tool, args) is None
    return clarification(message, tool, args)


REMOVE = "Please remove only the Tuesday reminder to return library books. Leave Friday alone."


@pytest.mark.parametrize(
    "request_text",
    [
        REMOVE,
        "Delete the reminder to call the bank.",
        "Could you please cancel this reminder?",
        "Remove my reminder to complete the registration.",
    ],
)
def test_deletion_is_not_completion(reminders, request_text):
    question = checked(request_text, "update_reminder", reminder_id=1, done=True)
    assert "delete" in question and "done" in question


@pytest.mark.parametrize(
    "request_text",
    [
        "Mark my reminder as completed.",
        "Check off this reminder!",
        "Please mark the Tuesday reminder done.",
        "Complete the reminder to delete the old photos.",
    ],
)
def test_completion_is_not_deletion(reminders, request_text):
    assert checked(request_text, "delete_reminder", reminder_id=1)
    reminders.execute("UPDATE reminders SET text='Delete the old photos' WHERE id=1")
    assert checked(request_text, "update_reminder", reminder_id=1, done=True) is None


@pytest.mark.parametrize(
    "request_text",
    [REMOVE, "Delete the reminder for Tuesday.", "Delete Tuesday’s reminder."],
)
def test_selected_day_must_match_and_names_are_not_unique(reminders, request_text):
    assert checked(request_text, "delete_reminder", reminder_id=1) is None
    assert checked(request_text, "delete_reminder", reminder_id=2)
    assert reminders.execute("SELECT COUNT(*) FROM reminders").fetchone()[0] == 4


def test_only_a_verified_title_can_proceed_to_approval(reminders):
    text = "Delete the reminder to call the bank."
    assert checked(text, "delete_reminder", reminder_id=3)
    assert checked(text, "delete_reminder", reminder_id=4) is None
    assert checked("Delete the reminder to phone mom", "delete_reminder", reminder_id=3)


def test_snapshot_number_wins_over_id_as_it_does_on_the_approval_card(reminders):
    seen = snapshot.Snapshot(
        "s",
        "screen",
        None,
        "reminders",
        None,
        ((Ref("reminder", "2"), 1), (Ref("reminder", "1"), 2)),
        None,
    )
    with snapshot.settling(seen):
        assert checked(REMOVE, "delete_reminder", reminder_id=1, number=1)
        assert checked(REMOVE, "delete_reminder", reminder_id=2, number=2) is None


def test_explicit_read_only_instruction_stops_writes_and_allows_reading(reminders):
    text = "Which days do I return the books? Just check, leave everything as it is."
    assert checked(text, "add_reminder", text="Books", date="2026-12-15")
    assert checked(text, "delete_reminder", reminder_id=1)
    assert checked(text, "update_reminder", reminder_id=1, done=True)
    assert checked(text, "list_reminders") is None


def test_negation(reminders):
    assert checked("Please don’t delete my reminder.", "delete_reminder", reminder_id=3)
    assert checked("Do not mark it done.", "update_reminder", reminder_id=3, done=True)
    assert (
        checked(
            "Don't delete it, mark it done.",
            "update_reminder",
            reminder_id=3,
            done=True,
        )
        is None
    )
    assert checked("Don't delete it, mark it done.", "delete_reminder", reminder_id=3)


@pytest.mark.parametrize(
    ("message", "tool", "args"),
    [
        (
            "Remind me to delete the photos.",
            "add_reminder",
            {"text": "Delete the photos", "date": "2026-12-18"},
        ),
        (
            "Remove the reminder's note.",
            "update_reminder",
            {"reminder_id": 3, "note": "Another note"},
        ),
        (
            "Change my reminder to delete the video.",
            "update_reminder",
            {"reminder_id": 3, "text": "Delete the video"},
        ),
        (
            "Delete this reminder and mark another done.",
            "update_reminder",
            {"reminder_id": 3, "done": True},
        ),
    ],
)
def test_other_requests_are_left_to_the_normal_approval(reminders, message, tool, args):
    assert checked(message, tool, **args) is None


@pytest.mark.parametrize(
    "request_text",
    [
        "Do not create a reminder. Just suggest a short label I could use for a reminder to back up my photos.",
        "Just give my share, no reminders.",
        "Don't delete it.",
        "Do not mark my reminder as done.",
    ],
)
def test_a_standalone_prohibition_cannot_be_converted_to_another_write(
    reminders, request_text
):
    assert checked(request_text, "delete_reminder", reminder_id=3)
    assert checked(request_text, "update_reminder", reminder_id=3, done=True)
    assert checked(request_text, "add_reminder", text="Pay rent", date="2026-12-15")


def test_an_exact_title_shared_by_two_items_needs_a_further_cue(reminders):
    text = "Delete my reminder to return library books."
    assert checked(text, "delete_reminder", reminder_id=1)
    assert checked(text, "delete_reminder", reminder_id=2)
    assert checked(
        "Delete the Tuesday reminder to call the bank.",
        "delete_reminder",
        reminder_id=1,
    )
    assert checked(REMOVE, "delete_reminder", reminder_id=1) is None
    reminders.execute(
        "INSERT INTO reminders (text, date) VALUES (?, ?)",
        ("Return library books", "2026-12-22"),
    )
    assert checked(REMOVE, "delete_reminder", reminder_id=1)
