"""Days and times of day as the tools read and write them (`tools/when.py`)."""

from datetime import date, datetime

import pytest

from assistant.tools import when
from assistant.tools.tool import Failure


@pytest.mark.parametrize(
    ("given", "read"),
    [
        ("2024-05-16", date(2024, 5, 16)),
        (" 2024-05-16 ", date(2024, 5, 16)),
        ("2024-02-29", date(2024, 2, 29)),  # a leap day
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
        f"{str(given).strip()!r} is not a date. Give it as YYYY-MM-DD, "
        "for example 2024-05-15."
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
    ],
)
def test_a_time_of_day_is_read_and_written_as_hh_mm(given, read):
    assert when.time_of_day(given) == read


@pytest.mark.parametrize(
    "given",
    [
        "5pm",
        "17",
        "24:00",
        "12:60",
        "17:00:00",
        "17.00",
        "1700",
        "noon",
        "9:5",
        "",
        None,
    ],
)
def test_any_other_time_is_a_failure_that_says_the_form(given):
    with pytest.raises(Failure) as failed:
        when.time_of_day(given)
    assert str(failed.value) == (
        f"{str(given).strip()!r} is not a time. Give it as HH:MM on the 24-hour clock, "
        "for example 17:00."
    )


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
