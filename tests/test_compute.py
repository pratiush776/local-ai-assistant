"""The deterministic compute tools: exact arithmetic (safely), and date math."""

from datetime import date

from assistant.agent import compute


def test_calculate_basic_and_exact():
    assert compute.calculate("40 / 0.8") == "50"
    assert compute.calculate("(100 - 20) * 1.5") == "120"
    assert compute.calculate("100 * (1 - 0.2)") == "80"  # $100 after a 20% discount
    assert compute.calculate("(12*60) - (11*60 + 15)") == "45"  # a duration in minutes
    assert compute.calculate("2 ** 10") == "1024"
    assert compute.calculate("sqrt(144)") == "12"
    # Python ints stay exact — a float64 calculator would round this.
    assert compute.calculate("123456789 * 987654321") == "121932631112635269"


def test_calculate_float_rendering_is_clean():
    assert compute.calculate("0.1 + 0.2") == "0.3"  # not 0.30000000000000004
    assert compute.calculate("1 / 3").startswith("0.333")


def test_calculate_accepts_friendly_symbols():
    assert compute.calculate("6 × 7") == "42"
    assert compute.calculate("84 ÷ 2") == "42"
    assert compute.calculate("2 ^ 5") == "32"


def test_calculate_returns_errors_as_text_never_raises():
    assert compute.calculate("1 / 0") == "Error: division by zero"
    assert compute.calculate("") == "Error: empty expression"
    assert compute.calculate("x" * 600).startswith("Error: expression too long")
    assert compute.calculate("sqrt(-1)").startswith("Error:")  # math domain error
    for attack in ("__import__('os').system('ls')", "(1).__class__", "9 ** 9 ** 9"):
        assert compute.calculate(attack).startswith("Error:"), attack


def test_shift_date_offsets_and_names_the_weekday():
    # OWN3's shape: the day before a date.
    out = compute.shift_date("2024-05-15", -1)
    assert out.startswith("2024-05-14")
    assert date(2024, 5, 14).strftime("%A") in out
    assert compute.shift_date("2024-05-15", 10).startswith("2024-05-25")
    assert compute.shift_date("not-a-date", -1).startswith("Error:")


def test_days_between_counts_days():
    assert compute.days_between("2024-05-15", "2024-05-22").startswith("7 days")
    assert compute.days_between("2024-05-22", "2024-05-15").startswith("-7 days")
    assert compute.days_between("2024-05-15", "bad").startswith("Error:")
