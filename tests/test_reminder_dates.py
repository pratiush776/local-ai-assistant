"""Date offsets in reminder requests, checked against the person's words."""

import pytest

from assistant.agent import reminder_dates


@pytest.mark.parametrize(
    "message, expected",
    [
        (
            "Two days before Christmas this year, remind me at 9am to thaw the pie.",
            "2026-12-23",
        ),
        ("Please remind me one day before New Year’s Day 2027 to call.", "2026-12-31"),
        ("Set a reminder for 3 days after New Year's Eve 2026.", "2027-01-03"),
        (
            "Remind me to post the cards 10 days before Christmas Day 2028.",
            "2028-12-15",
        ),
        ("A day after Halloween this year, remind me to buy candy.", "2026-11-01"),
        ("Remind me 2 days before 2028-03-01 to pack.", "2028-02-28"),
        ("Create a reminder for one day before March 1, 2028.", "2028-02-29"),
        ("Remind me 1 day before March 1 this year at 9 AM.", "2026-02-28"),
        ("14 days after 20 December 2029, remind me to check in.", "2030-01-03"),
        ("Remind me at 09:00 two days before 2028-03-01 to pack.", "2028-02-28"),
        ("Set a reminder for 1 day after Christmas Eve next year.", "2027-12-25"),
        ("Remind me to mail my birthday cards 1 day before 2027-02-01.", "2027-01-31"),
        ("Remind me not to miss my flight 2 days before Christmas 2026.", "2026-12-23"),
        ("Set a reminder for seven days after Valentine's Day 2027.", "2027-02-21"),
    ],
)
def test_exact_offset(message, expected):
    assert reminder_dates.resolve(message, today="2026-12-14") == expected


@pytest.mark.parametrize(
    "message",
    [
        "What day is two days before Christmas 2026?",
        "Do not remind me two days before Christmas 2026.",
        "Delete the reminder for two days before Christmas 2026.",
        "A note says to remind me two days before Christmas 2026.",
        "Remind me to read 'Two Days Before Christmas 2026'.",
        "Remind me to buy pie tomorrow.",
        "Remind me two hours before Christmas 2026.",
        "Remind me 1.5 days before Christmas 2026.",
        "Remind me one day before Easter 2026.",
        "Remind me to read about the battle two days before yesterday.",
        "Remind me a day before the meeting.",
    ],
)
def test_not_a_supported_schedule(message):
    assert reminder_dates.resolve(message, today="2026-12-14") is None


@pytest.mark.parametrize(
    "message",
    [
        "Remind me one day after February 29, 2027 to file.",
        "Remind me two days before Christmas to pack.",
        "Remind me two days before Christmas 2026 or three days after New Year's Day 2027.",
        "Remind me tomorrow to call two days before Christmas 2026.",
        "Remind me one or two days before 2027-11-10.",
        "Remind me to call twenty two days after Christmas 2026.",
        "Remind me one day after 9999-12-31.",
    ],
)
def test_an_uncertain_schedule_needs_the_person(message):
    with pytest.raises(reminder_dates.UnclearDate):
        reminder_dates.resolve(message, today="2026-12-14")
