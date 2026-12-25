"""The reminders: a day, an optional time of day and a state; a list that filters; one
tool that changes a reminder and one that deletes it, each refused before the user is
asked when it can not be carried out, and each card showing what it affects.

The real tools run against a scratch database; the turn loop runs against the scripted
model server. No model, no network.
"""

from datetime import datetime

import pytest
from fake_model_server import final, reply, tool_call

from assistant import clock, surface
from assistant.agent import engine, snapshot
from assistant.app_view import Ref, What
from assistant.conversations import record
from assistant.tools import registry, store
from assistant.tools.tool import Card, Failure, Row

NOT_A_DATE = (
    "'next thursday' is not a date. Give it as YYYY-MM-DD (Weekday), for example "
    "2024-05-15 (Wednesday)."
)
NOT_A_TIME = "\"4 o'clock\" is not a time. Give it like '10 PM' or '17:00'."
NO_TEXT = "A reminder needs a text."
NOT_A_RANGE = "Give date and until as the first and the last day of a range."
NOTHING = "Nothing to change: give a new date, time or text, or done."
NOT_MINUTES = "The minutes from now must be a whole number above zero."
TOO_FAR = "That is too far ahead."
NOT_SETTLED = (
    "Error: a reminder some minutes from now was not turned into one at a date and "
    "time when the request was received."
)


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setenv("ASSISTANT_LOCAL_TIME", clock.MORNING)  # all of today is ahead
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "assistant.db")
    monkeypatch.setattr(store, "CALENDAR_SEED", tmp_path / "no-seed.json")
    monkeypatch.setattr(store, "_db_ready", False)


def run(name, **args):
    return registry.run(name, args)


def ok(name, **args) -> str:
    out = run(name, **args)
    assert not out.failed, str(out)
    return str(out)


def failed(name, **args) -> str:
    out = run(name, **args)
    assert out.failed, str(out)
    return str(out)


def stored() -> list[tuple]:
    store.ensure_ready()
    with store.connect() as conn:
        return [
            tuple(r)
            for r in conn.execute(
                "SELECT id,text,date,time,done FROM reminders ORDER BY id"
            )
        ]


def add(text="Submit the receipt", date="2024-05-16", **more) -> str:
    return ok("add_reminder", text=text, date=date, **more)


# ---------- add ----------


def test_add_sets_a_reminder_with_its_weekday(db):
    assert add() == "Reminder #1 set for 2024-05-16 (Thursday): Submit the receipt"
    assert add("Call Sam", "2024-05-17", time="17:00") == (
        "Reminder #2 set for 2024-05-17 (Friday) at 17:00: Call Sam"
    )
    assert stored() == [
        (1, "Submit the receipt", "2024-05-16", None, 0),
        (2, "Call Sam", "2024-05-17", "17:00", 0),
    ]


def test_add_stores_the_time_and_the_text_normalised(db):
    assert add("  Call Sam \n", " 2024-05-16 ", time=" 9:05") == (
        "Reminder #1 set for 2024-05-16 (Thursday) at 09:05: Call Sam"
    )
    assert stored() == [(1, "Call Sam", "2024-05-16", "09:05", 0)]


def test_add_with_an_empty_time_sets_no_time(db):
    assert add(time="") == (
        "Reminder #1 set for 2024-05-16 (Thursday): Submit the receipt"
    )
    assert stored() == [(1, "Submit the receipt", "2024-05-16", None, 0)]


@pytest.mark.parametrize(
    ("args", "text"),
    [
        ({"text": "x", "date": "next thursday"}, NOT_A_DATE),
        ({"text": "x", "date": "2024-05-16", "time": "4 o'clock"}, NOT_A_TIME),
        ({"text": "  ", "date": "2024-05-16"}, NO_TEXT),
    ],
)
def test_add_refuses_what_it_can_not_read_before_anybody_is_asked(db, args, text):
    assert registry.check("add_reminder", args) == text
    assert failed("add_reminder", **args) == text
    assert stored() == []


@pytest.mark.parametrize(
    ("day", "time", "passed"),
    [
        ("2024-05-14", None, "Tuesday, May 14"),
        ("2024-05-15", "16:00", "Wednesday, May 15 at 4:00 PM"),
    ],
)
def test_nobody_is_reminded_at_a_time_that_has_passed(db, day, time, passed):
    why = f"{passed} has passed: it is Wednesday, May 15 at 9:05 PM now."
    asked = {"text": "Call Sam", "date": day, "time": time}
    asked = {name: value for name, value in asked.items() if value}
    add("Pay rent", "2024-05-16", time="16:00")
    with clock.pinned("2024-05-15", "21:05"):
        assert registry.check("add_reminder", asked) == why
        moved = {"reminder_id": 1, "date": day, "time": "16:00"}
        assert registry.check("update_reminder", moved) == (
            f"{passed.partition(' at ')[0]} at 4:00 PM has passed: it is Wednesday, "
            "May 15 at 9:05 PM now. The reminder is on Thursday, May 16 at 4:00 PM."
        )
        # later that day, and the day alone
        assert registry.check("add_reminder", asked | LATER) is None
        assert registry.check("update_reminder", {"reminder_id": 1} | LATER) is None
        assert (
            registry.check("add_reminder", {"text": "x", "date": "2024-05-15"}) is None
        )


LATER = {"date": "2024-05-15", "time": "22:00"}


def test_a_reminder_whose_time_has_passed_can_still_be_changed_otherwise(db):
    add("Call Sam", "2024-05-15", time="23:00")
    with clock.pinned("2024-05-16"):
        assert ok("update_reminder", reminder_id=1, text="Call Sam back")
        assert ok("update_reminder", reminder_id=1, done=True)
    assert stored() == [(1, "Call Sam back", "2024-05-15", "23:00", 1)]


def test_the_body_of_add_keeps_its_own_checks(db):
    with pytest.raises(Failure, match="is not a date"):
        registry.get("add_reminder").run(text="x", date="next thursday")
    assert stored() == []


# ---------- add, some minutes from now ----------


@pytest.fixture
def wall(monkeypatch):
    """The machine's clock, set by the test: `wall(hour, minute)`. The suite pins the
    day to 2024-05-15; the time of day is the machine's."""

    def set_to(hour, minute, second=0):
        monkeypatch.delenv("ASSISTANT_LOCAL_TIME", raising=False)
        moment = datetime(2026, 12, 4, hour, minute, second).astimezone()
        monkeypatch.setattr(clock, "_wall_clock", lambda: moment)

    return set_to


@pytest.mark.parametrize(
    ("now", "minutes", "day", "at"),
    [
        ((11, 50), 20, "2024-05-15", "12:10"),  # across noon
        ((11, 39, 50), 20, "2024-05-15", "11:59"),  # the seconds do not round up
        ((23, 50), 20, "2024-05-16", "00:10"),  # across midnight
        ((22, 15), 90, "2024-05-15", "23:45"),
        ((9, 0), "45", "2024-05-15", "09:45"),  # a number written as text
        ((23, 0), 1500, "2024-05-17", "00:00"),  # more than a day
    ],
)
def test_a_reminder_from_now_is_settled_into_add_reminder_at_that_moment(
    wall, now, minutes, day, at
):
    wall(*now)
    asked = {"text": "Call Sam", "minutes": minutes}
    assert registry.settle("add_reminder_from_now", asked, waiting=None) == {
        "name": "add_reminder",
        "arguments": {"text": "Call Sam", "date": day, "time": at},
    }
    assert asked == {"text": "Call Sam", "minutes": minutes}  # not changed in place


@pytest.mark.parametrize(
    "args",
    [
        {"text": "x", "minutes": 0},
        {"text": "x", "minutes": "soon"},
        {"text": "x", "minutes": 10**12},
        {"text": "x"},
        {"minutes": 20},
        {"text": "x", "minutes": 20, "time": "17:00"},
    ],
)
def test_a_request_settle_can_not_read_is_left_as_asked(wall, args):
    wall(11, 50)
    assert registry.settle("add_reminder_from_now", args, waiting=None) == {
        "name": "add_reminder_from_now",
        "arguments": args,
    }


@pytest.mark.parametrize(
    ("minutes", "text"),
    [
        (0, NOT_MINUTES),
        (-5, NOT_MINUTES),
        (2.5, NOT_MINUTES),
        (True, NOT_MINUTES),
        ("soon", NOT_MINUTES),
        (None, NOT_MINUTES),
        (10**12, TOO_FAR),
    ],
)
def test_minutes_it_can_not_read_are_refused_at_check(wall, db, minutes, text):
    wall(11, 50)
    name, args = registry.settled_operation(
        "add_reminder_from_now", {"text": "x", "minutes": minutes}, waiting=None
    )
    assert name == "add_reminder_from_now"
    assert registry.check(name, args) == text
    assert failed(name, **args) == text
    assert stored() == []


def test_a_reminder_from_now_that_was_not_settled_is_refused_not_counted_late(wall, db):
    wall(11, 50)
    args = {"text": "Call Sam", "minutes": 20}
    assert registry.check("add_reminder_from_now", args) == NOT_SETTLED
    assert failed("add_reminder_from_now", **args) == NOT_SETTLED
    with pytest.raises(Failure, match="was not turned into one"):
        registry.get("add_reminder_from_now").run(**args)
    assert stored() == []


# ---------- list ----------


@pytest.mark.parametrize(
    ("args", "text"),
    [
        ({}, "No reminders set."),
        ({"date": "2024-05-16"}, "No reminders on 2024-05-16 (Thursday)."),
        (
            {"date": "2024-05-16", "until": "2024-05-19"},
            "No reminders from 2024-05-16 to 2024-05-19.",
        ),
        ({"done": True}, "No reminders are done."),
    ],
)
def test_an_empty_list_says_what_was_asked(db, args, text):
    if args:  # one reminder, outside what is asked for
        add("Elsewhere", "2024-06-01")
    assert ok("list_reminders", **args) == text


def test_the_list_is_by_day_then_time_with_no_time_first_then_id(db):
    add("Late", "2024-05-16", time="17:00")
    add("Next day", "2024-05-17")
    add("Untimed", "2024-05-16")
    add("Early", "2024-05-16", time="09:00")
    add("Untimed too", "2024-05-16")
    add("Earlier day", "2024-05-15", time="23:00")

    assert ok("list_reminders").split("\n") == [
        "#6 · 2024-05-15 (Wednesday) at 23:00 · Earlier day",
        "#3 · 2024-05-16 (Thursday) · Untimed",
        "#5 · 2024-05-16 (Thursday) · Untimed too",
        "#4 · 2024-05-16 (Thursday) at 09:00 · Early",
        "#1 · 2024-05-16 (Thursday) at 17:00 · Late",
        "#2 · 2024-05-17 (Friday) · Next day",
    ]


def test_a_day_and_a_range_are_listed_whole_and_alone(db):
    add("Before", "2024-05-15")
    add("First", "2024-05-16")
    add("Last", "2024-05-18", time="08:00")
    add("After", "2024-05-19")

    assert ok("list_reminders", date="2024-05-16") == (
        "#2 · 2024-05-16 (Thursday) · First"
    )
    assert ok("list_reminders", date="2024-05-16", until="2024-05-18") == (
        "#2 · 2024-05-16 (Thursday) · First\n#3 · 2024-05-18 (Saturday) at 08:00 · Last"
    )
    assert ok("list_reminders", date="2024-05-16", until="2024-05-16") == (
        "#2 · 2024-05-16 (Thursday) · First"
    )


def test_until_alone_lists_from_today_to_it(db):
    with clock.pinned("2024-05-14"):
        add("Before", "2024-05-14")
    add("Today", "2024-05-15")  # the tests' today
    add("Last", "2024-05-17", time="08:00")
    add("After", "2024-05-18")

    assert ok("list_reminders", until="2024-05-17") == (
        "#2 · 2024-05-15 (Wednesday) · Today\n#3 · 2024-05-17 (Friday) at 08:00 · Last"
    )
    assert ok("list_reminders", until="2024-05-15") == (
        "#2 · 2024-05-15 (Wednesday) · Today"
    )


def test_done_reminders_leave_the_list_and_appear_with_done(db):
    add("Open", "2024-05-16")
    add("Finished", "2024-05-16", time="10:00")
    ok("update_reminder", reminder_id=2, done=True)

    assert ok("list_reminders") == "#1 · 2024-05-16 (Thursday) · Open"
    assert ok("list_reminders", date="2024-05-16") == (
        "#1 · 2024-05-16 (Thursday) · Open"
    )
    assert ok("list_reminders", done=True) == (
        "#2 · 2024-05-16 (Thursday) at 10:00 · Finished"
    )
    assert ok("list_reminders", done=True, date="2024-05-16") == (
        "#2 · 2024-05-16 (Thursday) at 10:00 · Finished"
    )
    assert ok("list_reminders", done=True, date="2024-05-17") == (
        "No reminders are done."
    )
    assert ok("list_reminders", done=False) == "#1 · 2024-05-16 (Thursday) · Open"


def test_the_21st_reminder_is_cut_and_the_list_says_how_to_get_it(db):
    for n in range(1, 22):
        add(f"R{n}", f"2024-06-{n:02d}")

    out = ok("list_reminders").split("\n")

    assert len(out) == 21
    assert out[0] == "#1 · 2024-06-01 (Saturday) · R1"
    assert out[19] == "#20 · 2024-06-20 (Thursday) · R20"
    assert out[20] == "[1 more not shown: give a date or a range.]"
    assert (
        len(ok("list_reminders", date="2024-06-01", until="2024-06-20").split("\n"))
        == 20
    )


@pytest.mark.parametrize(
    ("args", "text"),
    [
        ({"date": "next thursday"}, NOT_A_DATE),
        ({"date": "2024-05-16", "until": "next thursday"}, NOT_A_DATE),
        ({"until": "2024-05-14"}, NOT_A_RANGE),
        ({"date": "2024-05-16", "until": "2024-05-15"}, NOT_A_RANGE),
    ],
)
def test_a_list_it_can_not_read_is_a_failure(db, args, text):
    assert failed("list_reminders", **args) == text


# ---------- update ----------


@pytest.fixture
def receipt(db):
    """Reminder #1, 'Submit the receipt', Thursday at 16:00."""
    add(time="16:00")


@pytest.mark.parametrize(
    ("change", "said", "now", "row"),
    [
        (
            {"date": "2024-05-17"},
            "day 2024-05-16 → 2024-05-17",
            "2024-05-17 (Friday) at 16:00: Submit the receipt",
            (1, "Submit the receipt", "2024-05-17", "16:00", 0),
        ),
        (
            {"time": "17:00"},
            "time 16:00 → 17:00",
            "2024-05-16 (Thursday) at 17:00: Submit the receipt",
            (1, "Submit the receipt", "2024-05-16", "17:00", 0),
        ),
        (
            {"time": ""},
            "time removed",
            "2024-05-16 (Thursday): Submit the receipt",
            (1, "Submit the receipt", "2024-05-16", None, 0),
        ),
        (
            {"text": " Submit the taxi receipt "},
            "text changed",
            "2024-05-16 (Thursday) at 16:00: Submit the taxi receipt",
            (1, "Submit the taxi receipt", "2024-05-16", "16:00", 0),
        ),
        (
            {"done": True},
            "marked done",
            "2024-05-16 (Thursday) at 16:00: Submit the receipt",
            (1, "Submit the receipt", "2024-05-16", "16:00", 1),
        ),
        (
            {"date": "2024-05-17", "time": "9:30"},
            "day 2024-05-16 → 2024-05-17, time 16:00 → 09:30",
            "2024-05-17 (Friday) at 09:30: Submit the receipt",
            (1, "Submit the receipt", "2024-05-17", "09:30", 0),
        ),
        (
            {"done": True, "text": "Receipt", "time": "17:00", "date": "2024-05-20"},
            (
                "day 2024-05-16 → 2024-05-20, time 16:00 → 17:00, text changed, "
                "marked done"
            ),
            "2024-05-20 (Monday) at 17:00: Receipt",
            (1, "Receipt", "2024-05-20", "17:00", 1),
        ),
        (
            # what equals the stored value is not a change
            {"date": "2024-05-16", "time": "16:00", "text": "Receipt"},
            "text changed",
            "2024-05-16 (Thursday) at 16:00: Receipt",
            (1, "Receipt", "2024-05-16", "16:00", 0),
        ),
    ],
)
def test_update_changes_what_it_is_given_and_says_so(receipt, change, said, now, row):
    assert ok("update_reminder", reminder_id=1, **change) == (
        f"Reminder #1 changed ({said}). It is now {now}"
    )
    assert stored() == [row]


def test_update_adds_a_time_to_a_reminder_without_one(db):
    add()
    assert ok("update_reminder", reminder_id=1, time="17:00") == (
        "Reminder #1 changed (time added 17:00). It is now "
        "2024-05-16 (Thursday) at 17:00: Submit the receipt"
    )
    assert stored() == [(1, "Submit the receipt", "2024-05-16", "17:00", 0)]


def test_on_a_12_hour_clock_the_model_reads_24_hour_and_the_card_the_clocks_words(
    receipt, monkeypatch
):
    monkeypatch.setenv("ASSISTANT_CLOCK", "us")
    assert card("update_reminder", reminder_id=1, time="17:30").rows[1] == Row(
        "When",
        "Thursday, May 16 at 5:30 PM",
        "Thursday, May 16 at 4:00 PM",
        said="tomorrow at 5:30 PM",
    )
    assert ok("update_reminder", reminder_id=1, time="17:30") == (
        "Reminder #1 changed (time 16:00 → 17:30). It is now "
        "2024-05-16 (Thursday) at 17:30: Submit the receipt"
    )
    assert (
        ok("list_reminders")
        == "#1 · 2024-05-16 (Thursday) at 17:30 · Submit the receipt"
    )


def test_update_takes_the_id_as_the_model_writes_it(receipt):
    assert ok("update_reminder", reminder_id="1", done=True).startswith(
        "Reminder #1 changed (marked done)."
    )


@pytest.mark.parametrize(
    ("args", "text"),
    [
        ({"reminder_id": 99, "done": True}, "No reminder with id 99."),
        ({"reminder_id": "x", "done": True}, "No reminder with id x."),
        ({"reminder_id": 1}, NOTHING),
        ({"reminder_id": 1, "done": False}, NOTHING),
        ({"reminder_id": 1, "date": "next thursday"}, NOT_A_DATE),
        ({"reminder_id": 1, "time": "4 o'clock"}, NOT_A_TIME),
        ({"reminder_id": 1, "text": " "}, NO_TEXT),
        (
            {"reminder_id": 1, "date": "2024-05-16", "time": "16:00"},
            "Reminder #1 is already 2024-05-16 (Thursday) at 16:00: Submit the receipt",
        ),
        (
            {"reminder_id": 1, "text": " Submit the receipt "},
            "Reminder #1 is already 2024-05-16 (Thursday) at 16:00: Submit the receipt",
        ),
    ],
)
def test_update_refuses_what_it_can_not_do_before_anybody_is_asked(receipt, args, text):
    before = stored()
    assert registry.check("update_reminder", args) == text
    assert failed("update_reminder", **args) == text
    assert stored() == before


def test_marking_done_what_is_done_and_removing_no_time_change_nothing(db):
    add()
    ok("update_reminder", reminder_id=1, done=True)
    assert failed("update_reminder", reminder_id=1, done=True, time="") == (
        "Reminder #1 is already 2024-05-16 (Thursday): Submit the receipt"
    )


def test_the_body_of_update_keeps_its_own_checks(receipt):
    body = registry.get("update_reminder").run
    with pytest.raises(Failure, match="Nothing to change"):
        body(reminder_id=1)
    with pytest.raises(Failure, match="No reminder with id 99"):
        body(reminder_id=99, done=True)
    assert stored() == [(1, "Submit the receipt", "2024-05-16", "16:00", 0)]


# ---------- delete ----------


def test_delete_removes_exactly_that_row_and_echoes_it(db):
    add("Pay rent", "2024-05-20")
    add("Call Sam", "2024-05-22", time="10:00")

    assert ok("delete_reminder", reminder_id=1) == (
        "Deleted reminder #1 (2024-05-20: Pay rent)."
    )
    assert ok("list_reminders") == "#2 · 2024-05-22 (Wednesday) at 10:00 · Call Sam"


def test_delete_refuses_an_id_that_is_no_reminder_before_anybody_is_asked(db):
    add("Pay rent", "2024-05-20")
    assert registry.check("delete_reminder", {"reminder_id": 99}) == (
        "No reminder with id 99."
    )
    assert failed("delete_reminder", reminder_id=99) == "No reminder with id 99."
    assert stored() == [(1, "Pay rent", "2024-05-20", None, 0)]
    with pytest.raises(Failure, match="No reminder with id 99"):
        registry.get("delete_reminder").run(reminder_id=99)


def test_delete_takes_the_id_as_the_model_writes_it(db):
    add("Pay rent", "2024-05-20")
    assert ok("delete_reminder", reminder_id="1").startswith("Deleted reminder #1")


# ---------- the decision card ----------


def card(name, **args):
    return registry.card(name, args)


def test_the_card_of_a_new_reminder_shows_it_as_it_will_be_saved(db):
    assert card(
        "add_reminder", text=" Submit the receipt ", date="2024-05-16", time="9:05"
    ) == Card(
        kind="reminder",
        title="Add this reminder?",
        action="Add reminder",
        rows=(
            Row("Reminder", "Submit the receipt"),
            Row("When", "Thursday, May 16 at 9:05 AM", said="tomorrow at 9:05 AM"),
        ),
        note=None,
        done="Reminder added",
        not_done="Not added",
        failed="Couldn't add the reminder",
    )
    assert card("add_reminder", text="x", date="2024-05-16").rows[1] == Row(
        "When", "Thursday, May 16", said="tomorrow"
    )
    # the year only when it is not this year (the clock is pinned to 2024)
    assert card("add_reminder", text="x", date="2025-12-10", time="16:00").rows[
        1
    ] == Row(
        "When",
        "Wednesday, December 10, 2025 at 4:00 PM",
        said="Wednesday, December 10, 2025 at 4 PM",
    )


def test_the_card_of_a_change_shows_each_change_with_what_it_is_now(db):
    add("Pay rent", "2024-05-20", time="16:00")

    assert card(
        "update_reminder",
        reminder_id=1,
        text="Pay the rent",
        date="2024-05-21",
        time="17:00",
        done=True,
    ) == Card(
        kind="reminder",
        title="Change this reminder?",
        action="Change reminder",
        rows=(
            Row("Reminder", "Pay the rent", "Pay rent"),
            Row(
                "When",
                "Tuesday, May 21 at 5:00 PM",
                "Monday, May 20 at 4:00 PM",
                said="Tuesday at 5 PM",
            ),
            Row("Status", "Done", "Not done"),
        ),
        note=None,
        done="Reminder changed",
        not_done="Not changed",
        failed="Couldn't change the reminder",
        refs=(Ref("reminder", "reminder-1"),),
    )
    # named by its number, it shows as what it is; what does not change has no was
    assert card("update_reminder", reminder_id=1, time="").rows == (
        Row("Reminder", "Pay rent"),
        Row("When", "Monday, May 20", "Monday, May 20 at 4:00 PM", said="Monday"),
    )


def test_the_card_of_a_delete_names_the_reminder(db):
    add("Pay rent", "2024-05-20")

    assert card("delete_reminder", reminder_id=1) == Card(
        kind="reminder",
        title="Delete this reminder?",
        action="Delete reminder",
        rows=(
            Row("Reminder", "Pay rent"),
            Row("When", "Monday, May 20", said="Monday"),
        ),
        note=None,
        done="Reminder deleted",
        not_done="Not deleted",
        failed="Couldn't delete the reminder",
        refs=(Ref("reminder", "reminder-1"),),
    )
    # a number that names no reminder (the check refuses it before anybody is asked)
    assert card("delete_reminder", reminder_id=99).kind == "other"


# ---------- in the turn loop ----------


def test_a_date_add_can_not_read_ends_the_turn_with_the_plain_sentence(
    db, model_server, tmp_path
):
    model_server.script(
        final(
            tool_calls=[
                tool_call("add_reminder", {"text": "Receipt", "date": "next thursday"})
            ]
        ),
        reply("Which day is next Thursday?"),
    )

    events = list(
        engine.run_turn(
            "t-add", "remind me next thursday", surface="gui", db_path=tmp_path / "a.db"
        )
    )

    assert "approval_request" not in [e.kind for e in events]
    [result] = [e.data for e in events if e.kind == "tool_result"]
    assert (result["result"], result["ok"]) == (NOT_A_DATE, False)
    assert events[-1].kind == "done"
    assert events[-1].text == "Which day is next Thursday?"
    assert stored() == []


def test_the_turn_waits_on_an_update_with_the_reminder_as_it_is(
    receipt, model_server, tmp_path
):
    model_server.script(
        final(
            tool_calls=[
                tool_call("update_reminder", {"reminder_id": 1, "time": "17:00"})
            ]
        )
    )

    events = list(
        engine.run_turn(
            "t-update", "make it five", surface="gui", db_path=tmp_path / "a.db"
        )
    )

    pause = events[-1]
    assert (pause.kind, pause.text) == ("approval_request", "update_reminder")
    assert pause.data["decision"]["rows"] == [
        {"label": "Reminder", "value": "Submit the receipt", "was": None},
        {
            "label": "When",
            "value": "Thursday, May 16 at 5:00 PM",
            "was": "4:00 PM",
            "said": "tomorrow at 5 PM",
        },
    ]
    assert stored() == [(1, "Submit the receipt", "2024-05-16", "16:00", 0)]


def test_the_turn_waits_on_a_delete_with_the_reminder_it_names(
    db, model_server, tmp_path
):
    add("Pay rent", "2024-05-20")
    model_server.script(
        final(tool_calls=[tool_call("delete_reminder", {"reminder_id": 1})])
    )

    events = list(
        engine.run_turn(
            "t-delete",
            "delete my rent reminder",
            surface="gui",
            db_path=tmp_path / "a.db",
        )
    )

    pause = events[-1]
    assert (pause.kind, pause.text) == ("approval_request", "delete_reminder")
    assert surface.format_approval(pause.data["decision"]).splitlines() == [
        "Delete this reminder?",
        "  Reminder: Pay rent",
        "  When: Monday, May 20",
    ]
    # the turn waits BEFORE the delete runs, so the row is still there until approved
    assert stored() == [(1, "Pay rent", "2024-05-20", None, 0)]


def test_a_reminder_from_now_is_fixed_when_asked_and_the_yes_saves_that_time(
    db, wall, model_server, tmp_path
):
    log = tmp_path / "a.db"
    wall(23, 50)
    model_server.script(
        final(
            tool_calls=[
                tool_call("add_reminder_from_now", {"text": "Call Sam", "minutes": 20})
            ]
        ),
        reply("It's set."),
    )

    events = list(
        engine.run_turn("t-soon", "remind me in 20 minutes", surface="gui", db_path=log)
    )

    pause = events[-1]
    # it is asked as add_reminder, on add_reminder's card, at the settled time
    assert (pause.kind, pause.text) == ("approval_request", "add_reminder")
    assert pause.data["decision"]["title"] == "Add this reminder?"
    assert pause.data["decision"]["rows"] == [
        {"label": "Reminder", "value": "Call Sam", "was": None},
        {
            "label": "When",
            "value": "Thursday, May 16 at 12:10 AM",
            "was": None,
            "said": "tomorrow at 12:10 AM",
        },
    ]
    # the record keeps the settled request: what the model reads on its later calls
    [asked] = [
        e for e in record.entries("t-soon", db_path=log) if e.kind == "assistant"
    ]
    assert [(r["name"], r["arguments"]) for r in asked.payload["requests"]] == [
        ("add_reminder", {"text": "Call Sam", "date": "2024-05-16", "time": "00:10"})
    ]
    assert stored() == []

    wall(23, 58)  # the yes comes eight minutes later
    resumed = list(
        engine.resolve_approval("t-soon", pause.data["request_id"], True, db_path=log)
    )

    [result] = [e.data for e in resumed if e.kind == "tool_result"]
    assert (result["result"], result["ok"]) == (
        'Added "Call Sam" for 2024-05-16 (Thursday) at 00:10.',
        True,
    )
    assert stored() == [(1, "Call Sam", "2024-05-16", "00:10", 0)]


def test_a_callers_first_step_from_now_is_settled_as_the_models_is(
    db, wall, model_server, tmp_path
):
    log = tmp_path / "a.db"
    wall(11, 50)

    events = list(
        engine.run_turn(
            "t-first",
            "remind me",
            surface="gui",
            requests=[
                {
                    "name": "add_reminder_from_now",
                    "arguments": {"text": "Call Sam", "minutes": 20},
                }
            ],
            db_path=log,
        )
    )

    assert (events[-1].kind, events[-1].text) == ("approval_request", "add_reminder")
    [asked] = [
        e for e in record.entries("t-first", db_path=log) if e.kind == "assistant"
    ]
    assert [(r["name"], r["arguments"]) for r in asked.payload["requests"]] == [
        ("add_reminder", {"text": "Call Sam", "date": "2024-05-15", "time": "12:10"})
    ]


def test_a_reminder_from_now_it_can_not_read_is_refused_before_any_card(
    db, wall, model_server, tmp_path
):
    log = tmp_path / "a.db"
    wall(11, 50)
    model_server.script(
        final(
            tool_calls=[
                tool_call("add_reminder_from_now", {"text": "Call Sam", "minutes": 0})
            ]
        ),
        reply("How many minutes?"),
    )

    events = list(
        engine.run_turn("t-zero", "remind me in no time", surface="gui", db_path=log)
    )

    assert "approval_request" not in [e.kind for e in events]
    [result] = [e.data for e in events if e.kind == "tool_result"]
    assert (result["result"], result["ok"]) == (NOT_MINUTES, False)
    assert stored() == []


# ---------- a change aimed at the reminder still on its card ----------

AT_FOUR = {"text": "Submit the receipt", "date": "2024-05-16", "time": "16:00"}
NOT_A_NUMBER = "A reminder's number is a whole number, such as 2."
NOT_NAMED = (
    "Say which reminder: words of its text, or its number in the list on the screen."
)


def _asks(name, arguments):
    return final(tool_calls=[tool_call(name, arguments)])


def _say(log, text):
    return list(engine.run_turn("t-fix", text, surface="gui", db_path=log))


def _decide(log, pause, approved):
    return list(
        engine.resolve_approval(
            "t-fix", pause.data["request_id"], approved, db_path=log
        )
    )


def _asked(log) -> list[tuple]:
    """Every request the record holds, as (name, arguments)."""
    return [
        (r["name"], r["arguments"])
        for e in record.entries("t-fix", db_path=log)
        if e.kind == "assistant"
        for r in e.payload["requests"]
    ]


def _results(events) -> list[tuple]:
    return [(e.data["result"], e.data["ok"]) for e in events if e.kind == "tool_result"]


@pytest.mark.parametrize(
    ("change", "corrected", "rows"),
    [
        (
            {"time": "17:00"},
            {**AT_FOUR, "time": "17:00"},
            [
                {"label": "Reminder", "value": "Submit the receipt", "was": None},
                {
                    "label": "When",
                    "value": "Thursday, May 16 at 5:00 PM",
                    "was": "4:00 PM",
                    "said": "tomorrow at 5 PM",
                },
            ],
        ),
        (
            {"text": "Send the expense receipt to finance"},
            {**AT_FOUR, "text": "Send the expense receipt to finance"},
            [
                {
                    "label": "Reminder",
                    "value": "Send the expense receipt to finance",
                    "was": "Submit the receipt",
                },
                {
                    "label": "When",
                    "value": "Thursday, May 16 at 4:00 PM",
                    "was": None,
                    "said": "tomorrow at 4 PM",
                },
            ],
        ),
        (  # an id that names no reminder, and done, which a new reminder is not
            {"reminder_id": 7, "date": "2024-05-17", "done": True},
            {**AT_FOUR, "date": "2024-05-17"},
            [
                {"label": "Reminder", "value": "Submit the receipt", "was": None},
                {
                    "label": "When",
                    "value": "Friday, May 17 at 4:00 PM",
                    "was": "Thursday, May 16",
                    "said": "Friday at 4 PM",
                },
            ],
        ),
        (  # a number, with no list on the screen: it names no row
            {"number": 1, "text": "Send the expense receipt to finance"},
            {**AT_FOUR, "text": "Send the expense receipt to finance"},
            [
                {
                    "label": "Reminder",
                    "value": "Send the expense receipt to finance",
                    "was": "Submit the receipt",
                },
                {
                    "label": "When",
                    "value": "Thursday, May 16 at 4:00 PM",
                    "was": None,
                    "said": "tomorrow at 4 PM",
                },
            ],
        ),
        (
            {"number": 1, "time": "17:00"},
            {**AT_FOUR, "time": "17:00"},
            [
                {"label": "Reminder", "value": "Submit the receipt", "was": None},
                {
                    "label": "When",
                    "value": "Thursday, May 16 at 5:00 PM",
                    "was": "4:00 PM",
                    "said": "tomorrow at 5 PM",
                },
            ],
        ),
        (  # an empty time removes it
            {"time": ""},
            {"text": "Submit the receipt", "date": "2024-05-16"},
            [
                {"label": "Reminder", "value": "Submit the receipt", "was": None},
                {
                    "label": "When",
                    "value": "Thursday, May 16",
                    "was": "at 4:00 PM",
                    "said": "tomorrow",
                },
            ],
        ),
    ],
)
def test_a_change_aimed_at_the_reminder_still_on_its_card_corrects_the_card(
    db, model_server, tmp_path, change, corrected, rows
):
    log = tmp_path / "a.db"
    model_server.script(
        _asks("add_reminder", AT_FOUR),
        _asks("update_reminder", change),
        reply("Set."),
    )
    first = _say(log, "remind me thursday at four to submit the receipt")[-1]

    events = _say(log, "actually, change it")

    # the change is asked as a second add_reminder: the card replaced, with what the
    # earlier card said on each value that changed
    pause = events[-1]
    assert (pause.kind, pause.text) == ("approval_request", "add_reminder")
    decision = pause.data["decision"]
    assert decision["title"] == "Add this reminder?"
    assert decision["replaces"] == first.data["request_id"]
    assert decision["rows"] == rows
    assert _results(events) == []
    # recorded as that add_reminder: what the model reads on its later calls
    assert _asked(log) == [("add_reminder", AT_FOUR), ("add_reminder", corrected)]
    # one card waits, and the earlier one reads as replaced
    pending = engine.pending_approval("t-fix", db_path=log)
    assert pending["request_id"] == pause.data["request_id"]
    earlier, _ = engine.turns("t-fix", db_path=log)
    assert earlier["parts"][-1]["outcome"] == "replaced"
    assert stored() == []

    _decide(log, pause, True)

    assert stored() == [
        (1, corrected["text"], corrected["date"], corrected.get("time"), 0)
    ]


def test_a_change_that_names_a_stored_reminder_changes_it_while_an_add_waits(
    db, model_server, tmp_path
):
    log = tmp_path / "a.db"
    add("Pay rent", "2024-05-20")
    model_server.script(
        _asks("add_reminder", AT_FOUR),
        _asks("update_reminder", {"reminder_id": 1, "time": "09:00"}),
    )
    _say(log, "remind me thursday at four to submit the receipt")

    pause = _say(log, "and move the rent one to nine")[-1]

    assert (pause.kind, pause.text) == ("approval_request", "update_reminder")
    assert pause.data["decision"]["title"] == "Change this reminder?"
    assert pause.data["decision"]["replaces"] is None
    assert _asked(log)[-1] == ("update_reminder", {"reminder_id": 1, "time": "09:00"})


def _two_on_the_screen() -> snapshot.Snapshot:
    """Reminders #1 and #2 stored, and the Today list of them on the screen."""
    add("Pay rent", "2024-05-15")
    add("Call the bank", "2024-05-15")
    return snapshot.Snapshot(
        snapshot.new_id(),
        "screen",
        None,
        "reminders",
        What("today", None, "today"),
        ((Ref("reminder", "reminder-1"), 1), (Ref("reminder", "reminder-2"), 2)),
        None,
    )


def test_a_number_that_names_a_row_on_the_screen_changes_it_while_an_add_waits(
    db, model_server, tmp_path
):
    log = tmp_path / "a.db"
    on_screen = _two_on_the_screen()
    model_server.script(
        _asks("add_reminder", AT_FOUR),
        _asks("update_reminder", {"number": 1, "time": "09:00"}),
    )
    first = _say(log, "remind me thursday at four to submit the receipt")[-1]

    pause = list(
        engine.run_turn(
            "t-fix",
            "make the first one nine",
            surface="gui",
            screen=on_screen,
            db_path=log,
        )
    )[-1]

    # the row's reminder is changed, as without a card waiting
    assert (pause.kind, pause.text) == ("approval_request", "update_reminder")
    decision = pause.data["decision"]
    assert decision["title"] == "Change this reminder?"
    assert decision["replaces"] is None
    assert decision["rows"][0] == {
        "label": "Reminder",
        "value": "Pay rent",
        "was": None,
    }
    assert _asked(log) == [
        ("add_reminder", AT_FOUR),
        ("update_reminder", {"number": 1, "time": "09:00"}),
    ]
    # the add's card is left as it is: not replaced, nothing added
    earlier, _ = engine.turns("t-fix", db_path=log)
    assert earlier["parts"][-1]["outcome"] != "replaced"
    assert earlier["parts"][-1]["decision"]["request_id"] == first.data["request_id"]
    assert stored() == [
        (1, "Pay rent", "2024-05-15", None, 0),
        (2, "Call the bank", "2024-05-15", None, 0),
    ]


def test_a_number_past_the_rows_on_the_screen_corrects_the_card(
    db, model_server, tmp_path
):
    log = tmp_path / "a.db"
    on_screen = _two_on_the_screen()
    model_server.script(
        _asks("add_reminder", AT_FOUR),
        _asks("update_reminder", {"number": 5, "time": "17:00"}),
    )
    first = _say(log, "remind me thursday at four to submit the receipt")[-1]

    pause = list(
        engine.run_turn(
            "t-fix", "make it five", surface="gui", screen=on_screen, db_path=log
        )
    )[-1]

    assert (pause.kind, pause.text) == ("approval_request", "add_reminder")
    assert pause.data["decision"]["replaces"] == first.data["request_id"]
    assert _asked(log)[-1] == ("add_reminder", {**AT_FOUR, "time": "17:00"})

    _decide(log, pause, True)

    assert stored()[-1] == (3, "Submit the receipt", "2024-05-16", "17:00", 0)


def test_a_number_that_can_not_be_read_is_left_as_asked_while_an_add_waits(
    db, model_server, tmp_path
):
    log = tmp_path / "a.db"
    model_server.script(
        _asks("add_reminder", AT_FOUR),
        _asks("update_reminder", {"number": "first", "time": "17:00"}),
        reply("Which reminder?"),
    )
    _say(log, "remind me thursday at four to submit the receipt")

    events = _say(log, "make the first one five")

    assert "approval_request" not in [e.kind for e in events]
    assert _asked(log)[-1] == (
        "update_reminder",
        {"number": "first", "time": "17:00"},
    )
    assert _results(events) == [(NOT_A_NUMBER, False)]
    assert stored() == []


def test_a_change_with_an_argument_it_does_not_take_is_refused_while_an_add_waits(
    db, model_server, tmp_path
):
    log = tmp_path / "a.db"
    model_server.script(
        _asks("add_reminder", AT_FOUR),
        _asks("update_reminder", {"new_time": "17:00"}),
        reply("Which reminder?"),
    )
    _say(log, "remind me thursday at four to submit the receipt")

    events = _say(log, "make it five")

    assert "approval_request" not in [e.kind for e in events]
    assert _asked(log)[-1] == ("update_reminder", {"new_time": "17:00"})
    [(said, ok)] = _results(events)
    assert ok is False
    assert "has no argument 'new_time'" in said
    assert stored() == []


@pytest.mark.parametrize("declined", [False, True])
def test_a_change_that_names_no_reminder_is_refused_when_no_add_waits(
    db, model_server, tmp_path, declined
):
    log = tmp_path / "a.db"
    change = [_asks("update_reminder", {"time": "17:00"}), reply("Which one?")]
    if declined:  # an add was asked about, and the person said no
        model_server.script(_asks("add_reminder", AT_FOUR), *change)
        _decide(log, _say(log, "remind me thursday at four")[-1], False)
    else:
        model_server.script(*change)

    events = _say(log, "make it 5pm")

    assert "approval_request" not in [e.kind for e in events]
    assert _asked(log)[-1] == ("update_reminder", {"time": "17:00"})
    assert _results(events) == [(NOT_NAMED, False)]
    assert stored() == []


def test_a_change_after_the_corrected_card_was_answered_corrects_nothing(
    db, model_server, tmp_path
):
    log = tmp_path / "a.db"
    model_server.script(
        _asks("add_reminder", AT_FOUR),
        _asks("update_reminder", {"time": "17:00"}),
        # after the yes, in the same turn: the newest question is the turn's own
        _asks("update_reminder", {"time": "18:00"}),
        reply("Which reminder?"),
    )
    _say(log, "remind me thursday at four to submit the receipt")
    pause = _say(log, "make it 5pm")[-1]

    resumed = _decide(log, pause, True)

    assert "approval_request" not in [e.kind for e in resumed]
    assert _asked(log)[-1] == ("update_reminder", {"time": "18:00"})
    assert _results(resumed)[-1] == (NOT_NAMED, False)
    assert stored() == [(1, "Submit the receipt", "2024-05-16", "17:00", 0)]
