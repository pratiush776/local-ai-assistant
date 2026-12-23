"""The compute tools: exact arithmetic (safely), date math, and the time now."""

from datetime import date

import pytest

from assistant import clock
from assistant.tools import compute
from assistant.tools.tool import Failure

calculate = compute.calculate.run
shift_date = compute.shift_date.run
days_between = compute.days_between.run


def failure(run, *args) -> str:
    """The message of the `Failure` that `run(*args)` raises."""
    with pytest.raises(Failure) as raised:
        run(*args)
    return str(raised.value)


def test_calculate_basic_and_exact():
    assert calculate("40 / 0.8") == "50"
    assert calculate("(100 - 20) * 1.5") == "120"
    assert calculate("100 * (1 - 0.2)") == "80"  # $100 after a 20% discount
    assert calculate("(12*60) - (11*60 + 15)") == "45"  # a duration in minutes
    assert calculate("2 ** 10") == "1024"
    assert calculate("sqrt(144)") == "12"
    # Python ints stay exact — a float64 calculator would round this.
    assert calculate("123456789 * 987654321") == "121932631112635269"


def test_calculate_float_rendering_is_clean():
    assert calculate("0.1 + 0.2") == "0.3"  # not 0.30000000000000004
    assert calculate("1 / 3").startswith("0.333")


def test_calculate_accepts_friendly_symbols():
    assert calculate("6 × 7") == "42"
    assert calculate("84 ÷ 2") == "42"
    assert calculate("2 ^ 5") == "32"


def test_calculate_fails_with_an_error_the_model_reads():
    assert failure(calculate, "1 / 0") == "Error: division by zero"
    assert failure(calculate, "") == "Error: empty expression"
    assert failure(calculate, "x" * 600).startswith("Error: expression too long")
    assert failure(calculate, "sqrt(-1)").startswith("Error:")  # math domain error
    assert failure(calculate, "1e308 * 10") == "Error: result is not a finite number"
    for attack in ("__import__('os').system('ls')", "(1).__class__", "9 ** 9 ** 9"):
        assert failure(calculate, attack).startswith("Error:"), attack


def test_shift_date_offsets_and_names_the_weekday():
    # OWN3's shape: the day before a date.
    out = shift_date("2024-05-15", -1)
    assert out.startswith("2024-05-14")
    assert date(2024, 5, 14).strftime("%A") in out
    assert shift_date("2024-05-15", 10).startswith("2024-05-25")
    assert failure(shift_date, "not-a-date", -1).startswith("Error:")
    assert failure(shift_date, "2024-05-15", "soon").startswith(
        "Error: days must be a whole number"
    )


def test_days_between_counts_days():
    assert days_between("2024-05-15", "2024-05-22").startswith("7 days")
    assert days_between("2024-05-22", "2024-05-15").startswith("-7 days")
    assert failure(days_between, "2024-05-15", "bad").startswith("Error:")


@pytest.mark.parametrize(
    "end, told",
    [
        ("2026-12-14", "-7 days: {today}, to Monday, December 14"),
        ("2026-12-20", "-1 day: {today}, to yesterday, Sunday, December 20"),
        ("2026-12-21", "0 days: {today}, to today, Monday, December 21"),
        ("2026-12-22", "1 day: {today}, to tomorrow, Tuesday, December 22"),
        (
            "2026-12-23",
            "2 days: {today}, to the day after tomorrow, Wednesday, December 23",
        ),
        ("2026-12-26", "5 days: {today}, to Saturday, December 26"),
        ("2026-12-28", "7 days: {today}, to Monday next week, December 28"),
        ("2026-12-29", "8 days: {today}, to Tuesday next week, December 29"),
        ("2027-01-03", "13 days: {today}, to Sunday next week, January 3, 2027"),
        ("2027-01-04", "14 days: {today}, to Monday, January 4, 2027"),
    ],
)
def test_the_days_counted_are_named_as_people_name_them(end, told):
    # from two bare dates the model said "tomorrow" about the day after it
    with clock.pinned("2026-12-21"):
        said = days_between("2026-12-21", end)
    assert said == told.format(today="from today, Monday, December 21")


def test_a_day_of_next_week_that_is_near_keeps_its_plain_name():
    with clock.pinned("2026-12-25"):  # a Friday
        said = days_between("2026-12-25", "2026-12-29")
    assert said == "4 days: from today, Friday, December 25, to Tuesday, December 29"
