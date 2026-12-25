"""Days and times of day as the tools read and write them (`tools/when.py`)."""

from datetime import date, datetime, time, timedelta

import pytest

from assistant import clock
from assistant.tools import when
from assistant.tools.tool import Failure


@pytest.mark.parametrize(
    ("given", "read"),
    [
        ("2024-05-16", date(2024, 5, 16)),
        (" 2024-05-16 ", date(2024, 5, 16)),
        ("2024-02-29", date(2024, 2, 29)),  # a leap day
        ("2024-05-16 (Thursday)", date(2024, 5, 16)),  # as results write it
        ("2024-05-16 Thursday", date(2024, 5, 16)),
        ("2024-05-16, thu.", date(2024, 5, 16)),
    ],
)
def test_a_day_is_read(given, read):
    assert when.day(given) == read


@pytest.mark.parametrize(
    "given",
    [
        "next thursday",
        "16 May",
        "2024-5-16",
        "20240516",  # ISO too, and not the form the tools state
        "2024-W20-4",
        "2024-02-30",  # the right form, no such day
        "2023-02-29",
        "2024-05-16T17:00",
        "2024-05-16 (Donnerstag)",
        "2024-02-30 (Friday)",
        "Thursday",
        "",
        None,
        20240516,
    ],
)
def test_anything_else_is_a_failure_that_says_the_form(given):
    with pytest.raises(Failure) as failed:
        when.day(given)
    # the suite pins today to 2024-05-15: the example is today
    assert str(failed.value) == (
        f"{str(given).strip()!r} is not a date. Give it as YYYY-MM-DD (Weekday), "
        "for example 2024-05-15 (Wednesday)."
    )


@pytest.mark.parametrize(
    ("given", "is_a", "named", "before", "after"),
    [
        ("2024-05-17 (Saturday)", "Friday", "Saturday", "2024-05-11", "2024-05-18"),
        ("2024-05-19 (Sat)", "Sunday", "Saturday", "2024-05-18", "2024-05-25"),
        ("2024-12-30 (Sunday)", "Monday", "Sunday", "2024-12-29", "2025-01-05"),
    ],
)
def test_a_date_that_is_another_weekday_is_a_failure_with_the_days_it_may_mean(
    given, is_a, named, before, after
):
    with pytest.raises(Failure) as failed:
        when.day(given)
    assert str(failed.value) == (
        f"{given[:10]} is a {is_a}, not a {named}. The {named} before it is "
        f"{before}, the one after it {after}."
    )


@pytest.mark.parametrize(
    ("day", "at", "passed"),
    [
        (date(2026, 12, 20), None, "Sunday, December 20"),
        (date(2026, 12, 20), "23:00", "Sunday, December 20 at 11:00 PM"),
        (date(2026, 12, 21), "21:04", "Monday, December 21 at 9:04 PM"),
        (date(2026, 12, 21), "21:05", None),  # this very minute
        (date(2026, 12, 21), None, None),  # the day still lasts
        (date(2026, 12, 22), "09:00", None),
    ],
)
def test_what_has_passed_on_the_apps_clock_is_said_with_the_time_it_is(day, at, passed):
    with clock.pinned("2026-12-21", "21:05"):
        assert when.over(day, at) == (
            passed and f"{passed} has passed: it is Monday, December 21 at 9:05 PM now."
        )


@pytest.mark.parametrize(
    ("given", "read"),
    [
        ("17:00", "17:00"),
        ("9:05", "09:05"),
        ("09:05", "09:05"),
        ("0:00", "00:00"),
        ("23:59", "23:59"),
        (" 7:30 ", "07:30"),
        ("5:00", "05:00"),  # a bare time is read as written: no guessing
        ("5:00 PM", "17:00"),
        ("5 PM", "17:00"),
        ("5pm", "17:00"),
        ("5:00 p.m.", "17:00"),
        ("5:00PM", "17:00"),
        ("9:05 am", "09:05"),
        ("12:30 AM", "00:30"),  # midnight
        ("12:00 PM", "12:00"),  # noon
        ("Noon", "12:00"),
        ("12 am", "00:00"),
        ("11:59 PM", "23:59"),
    ],
)
def test_a_time_of_day_is_read_in_either_form_and_kept_as_hh_mm(given, read):
    assert when.time_of_day(given) == read


@pytest.mark.parametrize(
    "given",
    [
        "17",
        "24:00",
        "12:60",
        "17:00:00",
        "17.00",
        "1700",
        "midnight",
        "9:5",
        "13:00 PM",
        "0:30 AM",
        "5:60 PM",
        "5 o'clock",
        "PM",
        "",
        None,
    ],
)
def test_any_other_time_is_a_failure_that_says_the_form(given):
    with pytest.raises(Failure) as failed:
        when.time_of_day(given)
    assert str(failed.value) == (
        f"{str(given).strip()!r} is not a time. Give it like '10 PM' or '17:00'."
    )


@pytest.mark.parametrize(
    ("at", "said"),
    [
        (time(16, 0), "4:00 PM"),
        (time(9, 5), "9:05 AM"),
        (time(12, 0), "12:00 PM"),  # noon
        (time(0, 0), "12:00 AM"),  # midnight
        (time(0, 30), "12:30 AM"),
        (time(23, 59), "11:59 PM"),
    ],
)
def test_the_clock_writes_a_time_with_its_minutes_and_am_or_pm(at, said):
    assert when.clock_time(at) == said


def test_a_span_of_times_shares_its_am_or_pm_only_when_both_have_it():
    assert when.clock_span(time(12, 30), time(13, 30)) == "12:30–1:30 PM"
    assert when.clock_span(time(9, 0), time(10, 0)) == "9:00–10:00 AM"
    assert when.clock_span(time(11, 30), time(12, 30)) == "11:30 AM–12:30 PM"


def test_a_day_is_written_with_its_weekday_and_its_time_when_it_has_one():
    assert when.label(date(2024, 5, 16)) == "2024-05-16 (Thursday)"
    assert when.label(date(2024, 5, 16), "17:00") == "2024-05-16 (Thursday) at 17:00"
    assert when.label(date(2024, 5, 16), None) == "2024-05-16 (Thursday)"
    assert when.label(date(2024, 5, 16), "") == "2024-05-16 (Thursday)"


def test_a_span_is_one_day_with_two_times_or_two_days_written_out():
    start = datetime(2024, 5, 18, 9, 0)
    assert when.span(start, datetime(2024, 5, 18, 10, 0)) == (
        "2024-05-18 (Saturday) 09:00–10:00"
    )
    assert when.span(start, datetime(2024, 5, 19, 10, 30)) == (
        "2024-05-18 (Saturday) at 09:00 – 2024-05-19 (Sunday) at 10:30"
    )


def test_on_a_12_hour_clock_the_model_reads_24_hour_and_the_user_the_clocks_words(
    monkeypatch,
):
    monkeypatch.setenv("ASSISTANT_CLOCK", "us")
    start, end = datetime(2024, 5, 18, 17, 30), datetime(2024, 5, 18, 18, 30)
    with clock.pinned("2024-05-15"):
        assert when.label(start.date(), "17:30") == "2024-05-18 (Saturday) at 17:30"
        assert when.span(start, end) == "2024-05-18 (Saturday) 17:30–18:30"
        assert when.in_words(start.date(), "17:30") == "Saturday, May 18 at 5:30 PM"
        assert when.span_in_words(start, end) == "Saturday, May 18, 5:30–6:30 PM"


def test_the_user_reads_a_day_in_words_month_first_with_the_year_only_when_another():
    with clock.pinned("2026-12-04"):
        assert when.in_words(date(2026, 12, 10), "16:00") == (
            "Thursday, December 10 at 4:00 PM"
        )
        assert when.in_words(date(2026, 12, 7)) == "Monday, December 7"
        assert when.in_words(date(2027, 1, 4)) == "Monday, January 4, 2027"
        assert when.in_words(date(2027, 12, 10), "16:00") == (
            "Friday, December 10, 2027 at 4:00 PM"
        )
        assert when.in_words(date(2025, 12, 10), "09:05") == (
            "Wednesday, December 10, 2025 at 9:05 AM"
        )


def test_the_user_reads_a_span_in_words_with_an_end_on_another_day_written_out():
    with clock.pinned("2026-12-04"):
        assert when.span_in_words(
            datetime(2026, 12, 8, 12, 30), datetime(2026, 12, 8, 13, 30)
        ) == ("Tuesday, December 8, 12:30–1:30 PM")
        assert when.span_in_words(
            datetime(2026, 12, 8, 11, 30), datetime(2026, 12, 8, 12, 30)
        ) == ("Tuesday, December 8, 11:30 AM–12:30 PM")
        assert when.span_in_words(
            datetime(2026, 12, 8, 23, 0), datetime(2026, 12, 9, 1, 0)
        ) == ("Tuesday, December 8 at 11:00 PM – Wednesday, December 9 at 1:00 AM")
        assert when.span_in_words(
            datetime(2026, 12, 31, 23, 0), datetime(2027, 1, 1, 0, 30)
        ) == ("Thursday, December 31 at 11:00 PM – Friday, January 1, 2027 at 12:30 AM")


# ---------- a 24-hour, day-first clock ----------


@pytest.fixture
def twenty_four_hour(monkeypatch):
    monkeypatch.setenv("ASSISTANT_CLOCK", "24-hour")


def test_a_24_hour_clock_writes_a_time_as_hh_mm(twenty_four_hour):
    assert when.clock_time(time(9, 5)) == "09:05"
    assert when.clock_span(time(12, 30), time(13, 30)) == "12:30–13:30"


def test_a_24_hour_clock_writes_the_users_words_day_first(twenty_four_hour):
    with clock.pinned("2026-12-04"):
        assert when.in_words(date(2026, 12, 10), "16:00") == (
            "Thursday 10 December at 16:00"
        )
        assert when.in_words(date(2026, 12, 7)) == "Monday 7 December"
        assert when.in_words(date(2027, 1, 4)) == "Monday 4 January 2027"
        assert when.in_words(date(2025, 12, 10), "09:05") == (
            "Wednesday 10 December 2025 at 09:05"
        )
        assert when.span_in_words(
            datetime(2026, 12, 8, 12, 30), datetime(2026, 12, 8, 13, 30)
        ) == ("Tuesday 8 December, 12:30–13:30")
        assert when.span_in_words(
            datetime(2026, 12, 8, 23, 0), datetime(2026, 12, 9, 1, 0)
        ) == ("Tuesday 8 December at 23:00 – Wednesday 9 December at 01:00")


def test_the_hour_style_and_the_date_order_are_two_facts(monkeypatch):
    """A US region with 24-hour time forced: month first, 24-hour."""
    monkeypatch.delenv("ASSISTANT_CLOCK")
    monkeypatch.setattr(clock, "_mac_style", lambda: clock.Style(False, True))
    with clock.pinned("2026-12-04"):
        assert when.in_words(date(2026, 12, 10), "16:00") == (
            "Thursday, December 10 at 16:00"
        )
    monkeypatch.setattr(clock, "_mac_style", lambda: clock.Style(True, False))
    with clock.pinned("2026-12-04"):
        assert when.span_in_words(
            datetime(2026, 12, 8, 12, 30), datetime(2026, 12, 8, 13, 30)
        ) == ("Tuesday 8 December, 12:30–1:30 PM")


def test_a_day_without_its_weekday_follows_the_clock_and_says_another_year():
    with clock.pinned("2026-12-04"):
        assert when.month_day(date(2026, 11, 18)) == "November 18"
        assert when.month_day(date(2027, 1, 4)) == "January 4, 2027"


def test_a_24_hour_clock_writes_a_day_without_its_weekday_day_first(twenty_four_hour):
    with clock.pinned("2026-12-04"):
        assert when.month_day(date(2026, 11, 18)) == "18 November"
        assert when.month_day(date(2025, 12, 10)) == "10 December 2025"


@pytest.mark.parametrize(
    "minutes, said",
    [
        (1, "in a minute"),
        (24, "in 24 minutes"),
        (52, "in 52 minutes"),
        (53, "in about an hour"),
        (75, "in about an hour and a quarter"),
        (91, "in about an hour and a half"),
        (118, "in about 2 hours"),
        (150, "in about 2 and a half hours"),
        (173, "in about 3 hours"),
        (500, "in about 8 and a half hours"),
    ],
)
def test_how_far_away_something_is_is_said_as_people_say_it(minutes, said):
    now = datetime(2026, 12, 16, 8, 54)
    assert when.from_now(now, now + timedelta(minutes=minutes)) == said


# ---------- as the voice says them ----------


@pytest.mark.parametrize(
    "day, at, said",
    [
        ("2026-12-22", "15:00", "today at 3 PM"),
        ("2026-12-23", "09:00", "tomorrow at 9 AM"),
        ("2026-12-24", "13:00", "Thursday at 1 PM"),  # two days ahead
        ("2026-12-25", "09:30", "Friday at 9:30 AM"),
        ("2026-12-28", "13:00", "Monday at 1 PM"),  # six
        ("2026-12-29", "13:00", "Tuesday, December 29 at 1 PM"),  # seven
        ("2027-01-08", "10:00", "Friday, January 8 at 10 AM"),
        ("2027-12-21", "10:00", "Tuesday, December 21 at 10 AM"),
        # a year or more ahead, the weekday and the date are not enough
        ("2027-12-22", "10:00", "Wednesday, December 22, 2027 at 10 AM"),
        ("2026-12-21", "10:00", "Monday, December 21 at 10 AM"),  # yesterday
        ("2025-12-10", "10:00", "Wednesday, December 10, 2025 at 10 AM"),
        ("2026-12-22", "12:00", "today at noon"),
        ("2026-12-23", "00:00", "tomorrow at midnight"),
        ("2026-12-23", "00:30", "tomorrow at 12:30 AM"),
        ("2026-12-23", "10:00", "tomorrow at 10 AM"),
        ("2026-12-22", None, "today"),
        ("2026-12-25", None, "Friday"),
    ],
)
def test_a_moment_is_spoken_as_people_say_it(day, at, said):
    with clock.pinned("2026-12-22"):
        assert when.spoken(date.fromisoformat(day), at) == said


def test_the_days_ahead_are_counted_across_the_turn_of_the_year():
    with clock.pinned("2026-12-31"):
        assert when.spoken(date(2027, 1, 1), "09:00") == "tomorrow at 9 AM"
        assert when.spoken(date(2027, 1, 6)) == "Wednesday"
        assert when.spoken(date(2027, 1, 7)) == "Thursday, January 7"


@pytest.mark.parametrize(
    "start, end, said",
    [
        ("2026-12-25T13:00", "2026-12-25T14:00", "Friday at 1 PM"),
        ("2026-12-25T13:00", "2026-12-25T14:30", "Friday from 1 to 2:30 PM"),
        ("2026-12-25T13:00", "2026-12-25T15:00", "Friday from 1 to 3 PM"),
        ("2026-12-22T11:30", "2026-12-22T13:00", "today from 11:30 AM to 1 PM"),
        ("2026-12-22T11:30", "2026-12-22T12:30", "today at 11:30 AM"),
        ("2026-12-22T10:30", "2026-12-22T12:00", "today from 10:30 AM to noon"),
        ("2026-12-22T12:00", "2026-12-22T13:30", "today from noon to 1:30 PM"),
        ("2026-12-22T22:00", "2026-12-23T00:00", "today from 10 PM to midnight"),
        ("2026-12-22T23:30", "2026-12-23T00:30", "today at 11:30 PM"),
        (
            "2026-12-22T23:30",
            "2026-12-23T01:00",
            "from today at 11:30 PM to tomorrow at 1 AM",
        ),
        ("2026-12-23T00:00", "2026-12-24T00:00", "tomorrow"),  # the whole day
    ],
)
def test_a_start_and_an_end_are_spoken_as_people_say_them(start, end, said):
    with clock.pinned("2026-12-22"):
        assert (
            when.span_spoken(datetime.fromisoformat(start), datetime.fromisoformat(end))
            == said
        )


def test_a_24_hour_clock_speaks_the_days_the_same_and_the_times_as_it_writes_them(
    twenty_four_hour,
):
    with clock.pinned("2026-12-22"):
        assert when.spoken(date(2026, 12, 23), "09:00") == "tomorrow at 09:00"
        assert when.spoken(date(2026, 12, 22), "12:00") == "today at 12:00"
        assert when.spoken(date(2027, 1, 8), "15:00") == "Friday 8 January at 15:00"
        start = datetime(2026, 12, 25, 13)
        assert when.span_spoken(start, start + timedelta(hours=1)) == "Friday at 13:00"
        assert when.span_spoken(start, start + timedelta(minutes=90)) == (
            "Friday from 13:00 to 14:30"
        )
