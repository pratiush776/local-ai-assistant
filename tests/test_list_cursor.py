"""The cursor of an app's next batch (`app_view.cursor`, `app_view.place`), which
Reminders, Calendar, Knowledge and Mail's drafts and copy all keep their place by: what
one makes is read back as it was, and anything else is refused as ``cursor``."""

import json

import pytest

from assistant import app_view


def test_a_cursor_is_read_back_as_it_was_made():
    made = app_view.cursor(("2024-05-15", 9, "9"), 26)
    assert app_view.place(made, (str, int, str)) == (("2024-05-15", 9, "9"), 26)
    assert app_view.place(None, (str, int, str)) == (None, 1)


@pytest.mark.parametrize(
    "bad",
    [
        "not json",
        "null",
        "7",
        "[]",
        json.dumps(["2024-05-15", 9, "9"]),  # no position
        json.dumps(["2024-05-15", "9", "9", 26]),  # a value of another type
        json.dumps(["2024-05-15", True, "9", 26]),  # true is not a number here
        json.dumps(["2024-05-15", 9, "9", "26"]),
        json.dumps(["2024-05-15", 9, "9", 0]),  # positions start at 1
        json.dumps(["2024-05-15", 9, "9", 1, 2]),
        json.dumps({"a": 1, "b": 2, "c": 3, "d": 4}),
    ],
)
def test_anything_else_is_refused_as_cursor(bad):
    with pytest.raises(app_view.BadRequest, match="cursor"):
        app_view.place(bad, (str, int, str))
