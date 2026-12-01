"""The days a phrase names (`jobs/dates.py`): every rule, and where the rules refuse."""

import json
from datetime import date

import pytest

from assistant.evals import suggest_eval
from assistant.jobs.dates import days_named

MON_13_MAY = date(2024, 5, 13)
THU_16_MAY = date(2024, 5, 16)
WED_3_JUL = date(2024, 7, 3)
THU_29_AUG = date(2024, 8, 29)
FRI_27_DEC = date(2024, 12, 27)
TUE_25_FEB = date(2025, 2, 25)


def days(phrase: str, written: date) -> list[str]:
    return [day.isoformat() for day in days_named(phrase, written)]


@pytest.mark.parametrize(
    ("phrase", "written", "expected"),
    [
        # A date written out.
        ("2024-06-04 between 9:00 and 11:00", MON_13_MAY, ["2024-06-04"]),
        ("on June 10th 2024 at 1 PM", MON_13_MAY, ["2024-06-10"]),
        ("June 10, 2024", MON_13_MAY, ["2024-06-10"]),
        ("10 June 2024", MON_13_MAY, ["2024-06-10"]),
        ("May 24 at 7 pm", MON_13_MAY, ["2024-05-24"]),
        ("21 June", MON_13_MAY, ["2024-06-21"]),
        ("the 21st of June", MON_13_MAY, ["2024-06-21"]),
        ("on the third of June at 4 pm", MON_13_MAY, ["2024-06-03"]),
        ("June the third", MON_13_MAY, ["2024-06-03"]),
        ("on September 14th", MON_13_MAY, ["2024-09-14"]),
        ("Sat May 18 @ 8am", MON_13_MAY, ["2024-05-18"]),
        ("Sept. 3", MON_13_MAY, ["2024-09-03"]),
        ("see you june 10th", MON_13_MAY, ["2024-06-10"]),
        ("June 10th 2025", MON_13_MAY, ["2025-06-10"]),
        ("June 10, 2025", MON_13_MAY, ["2025-06-10"]),
        ("Thursday at 3 may work", MON_13_MAY, ["2024-05-16"]),  # "may", the word
        # A time of day after the month is not the day.
        ("Friday 7 June 9:30", MON_13_MAY, ["2024-06-07"]),
        ("Friday 7 June 9.30am", MON_13_MAY, ["2024-06-07"]),
        ("Friday 7 June 9 am", MON_13_MAY, ["2024-06-07"]),
        ("June 9 at 10 a.m.", MON_13_MAY, ["2024-06-09"]),
        # With no year, a month and a day mean the nearest such day, before or after.
        ("on January 3rd", FRI_27_DEC, ["2025-01-03"]),
        ("Friday, January 3 at noon", FRI_27_DEC, ["2025-01-03"]),
        ("the meeting on May 6", MON_13_MAY, ["2024-05-06"]),
        ("December 30", date(2025, 1, 2), ["2024-12-30"]),
        # Exactly as far behind as ahead (183 days each way): ahead.
        ("August 1", date(2024, 1, 31), ["2024-08-01"]),
        # Month first and day first.
        ("by 6/14", MON_13_MAY, ["2024-06-14"]),
        ("14/6", MON_13_MAY, ["2024-06-14"]),
        ("6/14/2024", MON_13_MAY, ["2024-06-14"]),
        ("6/14/24", MON_13_MAY, ["2024-06-14"]),
        ("6/14/2025", MON_13_MAY, ["2025-06-14"]),
        ("6/14/25", MON_13_MAY, ["2025-06-14"]),
        ("on 6/7", MON_13_MAY, ["2024-06-07", "2024-07-06"]),
        # A day of the month alone: the next such day.
        ("by the 30th", MON_13_MAY, ["2024-05-30"]),
        ("on the 13th", MON_13_MAY, ["2024-05-13"]),
        ("on the 2nd at 10 am", THU_29_AUG, ["2024-09-02"]),
        ("the 31st", date(2024, 6, 1), ["2024-07-31"]),
        ("on the 12th of next month", MON_13_MAY, ["2024-06-12"]),
        ("the 12th of next month", date(2024, 5, 3), ["2024-06-12"]),  # not 12 May
        ("the 5th of next month", FRI_27_DEC, ["2025-01-05"]),
        # A weekday beside a day has to agree with it.
        ("at 8 AM on Saturday 18th", MON_13_MAY, ["2024-05-18"]),
        ("Monday the 2nd, 9 sharp", THU_29_AUG, ["2024-09-02"]),
        ("on Saturday 1st", TUE_25_FEB, ["2025-03-01"]),
        ("Tue 21st, 6:30 pm", MON_13_MAY, ["2024-05-21"]),
        ("on Wednesday 22 May at 5:15 pm", MON_13_MAY, ["2024-05-22"]),
        ("on Thursday May 23 at 2 pm", MON_13_MAY, ["2024-05-23"]),
        ("on Saturday 17th", MON_13_MAY, []),
        ("Friday, May 18", MON_13_MAY, []),
        ("Monday 2024-06-04", MON_13_MAY, []),
        ("on Saturday the 11th", MON_13_MAY, []),  # the next 11th is a Tuesday
        ("Friday, February 30", MON_13_MAY, []),  # no such day: not "Friday" instead
        # The old day and the new one: the day number picks between the weekdays.
        ("from Wednesday to Friday the 17th", MON_13_MAY, ["2024-05-17"]),
        # A count from the day of writing.
        ("today at 5", WED_3_JUL, ["2024-07-03"]),
        ("tonight at 7:30", WED_3_JUL, ["2024-07-03"]),
        ("this evening", WED_3_JUL, ["2024-07-03"]),
        ("tomorrow at 9", WED_3_JUL, ["2024-07-04"]),
        ("Tomorrow morning", date(2024, 12, 31), ["2025-01-01"]),
        ("the day after tomorrow", WED_3_JUL, ["2024-07-05"]),
        ("in three days", THU_29_AUG, ["2024-09-01"]),
        ("in 10 days", MON_13_MAY, ["2024-05-23"]),
        ("in a week", MON_13_MAY, ["2024-05-20"]),
        ("two weeks from today", MON_13_MAY, ["2024-05-27"]),
        ("3 days from now", MON_13_MAY, ["2024-05-16"]),
        ("in three days, on Sunday morning", THU_29_AUG, ["2024-09-01"]),
        ("in three days, on Monday", THU_29_AUG, []),
        ("tomorrow, Thursday", WED_3_JUL, ["2024-07-04"]),
        ("tomorrow, Friday", WED_3_JUL, []),
        # A date decides over a count beside it.
        ("I heard today that it is on May 24", MON_13_MAY, ["2024-05-24"]),
        # A weekend: both its days; "next" allows the one after too.
        ("this weekend", WED_3_JUL, ["2024-07-06", "2024-07-07"]),
        ("over the weekend", date(2024, 7, 6), ["2024-07-06", "2024-07-07"]),
        ("this weekend", date(2024, 7, 7), ["2024-07-07"]),
        (
            "next weekend",
            date(2024, 5, 14),
            ["2024-05-18", "2024-05-19", "2024-05-25", "2024-05-26"],
        ),
        ("this weekend, on Saturday morning", WED_3_JUL, ["2024-07-06"]),
        # A weekday alone: the next one.
        ("on Thursday at 3", MON_13_MAY, ["2024-05-16"]),
        ("by Friday", MON_13_MAY, ["2024-05-17"]),
        ("Sunday", THU_29_AUG, ["2024-09-01"]),
        ("this Friday at 9 am", date(2024, 5, 14), ["2024-05-17"]),
        ("this coming Friday", date(2024, 5, 14), ["2024-05-17"]),
        ("SATURDAY", MON_13_MAY, ["2024-05-18"]),
        ("Thurs.", MON_13_MAY, ["2024-05-16"]),
        # Written on that weekday: today, or a week on. "This" means today.
        ("Thursday at 4", THU_16_MAY, ["2024-05-16", "2024-05-23"]),
        ("this Thursday", THU_16_MAY, ["2024-05-16"]),
        # "Next Friday": the coming one or the one after.
        ("next Friday around 4", MON_13_MAY, ["2024-05-17", "2024-05-24"]),
        ("next Friday", date(2024, 5, 17), ["2024-05-24"]),
        # "Next week" moves a weekday into the week after this one.
        ("on Wednesday next week, 10 am", THU_16_MAY, ["2024-05-22"]),
        ("Wednesday next week", MON_13_MAY, ["2024-05-22"]),  # not this week's
        ("next week on Monday", date(2024, 5, 19), ["2024-05-20"]),
        ("a week from Friday", MON_13_MAY, ["2024-05-24"]),
        ("two weeks from Friday", MON_13_MAY, ["2024-05-31"]),
        # A day gone by names nothing ahead and checks nothing.
        ("last Tuesday", MON_13_MAY, []),
        ("last Tuesday; the next one is Thursday May 23", MON_13_MAY, ["2024-05-23"]),
        # A day ruled out does not say which day it is.
        ("on Saturday? Not this Saturday, the one after", WED_3_JUL, []),
        ("not on Friday", MON_13_MAY, []),
    ],
)
def test_the_days_a_phrase_names(phrase, written, expected):
    assert days(phrase, written) == expected


@pytest.mark.parametrize(
    "phrase",
    [
        "",
        "sometime soon",
        "when you get a chance",
        "next week",  # a week, not a day
        "by the end of the month",
        "in June",
        "at 3",
        "at 8 AM",
        "between 9:00 and 11:00",
        "8:30",
        "2 tickets for 4 people",
        "her 30th birthday",
        "the 2nd floor",
        "you may bring 3 friends",  # "may" is a word here, not the month
        "we sat in the sun",  # nor are these weekdays
        "February 30",
        "13/13",
        "2024-13-40",
        "open 24/7",
    ],
)
def test_a_phrase_with_no_day_names_none(phrase):
    assert days(phrase, MON_13_MAY) == []


def test_24_7_is_never_read_as_the_24th_of_july():
    assert days("24/7", date(2024, 7, 1)) == []
    assert days("24/7/2024", date(2024, 7, 1)) == ["2024-07-24"]


def test_an_ordinal_that_counts_something_else_is_not_a_day():
    assert days("her 30th birthday party on Saturday", MON_13_MAY) == ["2024-05-18"]


def test_the_days_come_back_sorted_and_once_each():
    assert days("Saturday, Sat May 18, 18th", MON_13_MAY) == ["2024-05-18"]
    assert days("May 24 or May 17", MON_13_MAY) == ["2024-05-17", "2024-05-24"]


def test_a_leap_day_is_read_only_where_it_exists():
    assert days("February 29", date(2024, 2, 1)) == ["2024-02-29"]
    assert days("February 29", date(2025, 2, 1)) == ["2024-02-29"]
    assert days("the 29th", date(2025, 2, 1)) == ["2025-03-29"]


# ---- the rules against the eval's own answer key -------------------------------------


def _cases(*, limit: bool) -> list:
    return [
        pytest.param(case, id=case["id"])
        for case in suggest_eval.load_cases()
        if "phrase" in case and bool(case.get("limit")) is limit
    ]


def _day_proposed(case: dict) -> str | None:
    """What the suggester's date step makes of the case's reference phrase."""
    today = date.fromisoformat(case["today"])
    written = date.fromisoformat(case["sent"][:10])
    ahead = [day for day in days_named(case["phrase"], written) if day >= today]
    return ahead[0].isoformat() if ahead else None


@pytest.mark.parametrize("case", _cases(limit=False))
def test_the_reference_phrase_of_every_eval_case_gives_a_right_day(case):
    proposed = _day_proposed(case)
    if case["dates"]:
        assert proposed in case["dates"]
    else:
        assert proposed is None


@pytest.mark.parametrize("case", _cases(limit=True))
def test_the_known_limits_stay_known(case):
    """Where the right day depends on words outside the phrase, the rules give a wrong
    day or none. If this starts failing the limit is gone: drop the case's mark."""
    assert _day_proposed(case) not in case["dates"]


def test_the_answer_key_is_sound():
    cases = suggest_eval.load_cases()
    assert len({case["id"] for case in cases}) == len(cases)
    for case in cases:
        today = date.fromisoformat(case["today"])
        assert today >= date.fromisoformat(case["sent"][:10]), case["id"]
        assert all(date.fromisoformat(d) >= today for d in case["dates"]), case["id"]
        if "phrase" in case:
            assert case["phrase"] in case["subject"] + "\n" + case["body"], case["id"]
    assert json.dumps(cases)  # plain data
