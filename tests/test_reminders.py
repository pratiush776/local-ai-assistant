"""The reminders: a day, an optional time of day and a state; a list that filters; one
tool that changes a reminder and one that deletes it, each refused before the user is
asked when it can not be carried out, and each card showing what it affects.

The real tools run against a scratch database; the turn loop runs against the scripted
model server. No model, no network.
"""

import pytest
from fake_model_server import final, reply, tool_call

from assistant import surface
from assistant.agent import engine
from assistant.tools import registry, store
from assistant.tools.tool import Card, Failure, Row

NOT_A_DATE = (
    "'next thursday' is not a date. Give it as YYYY-MM-DD, for example 2024-05-15."
)
NOT_A_TIME = (
    '"4 o\'clock" is not a time. Give it as HH:MM on the 24-hour clock, '
    "for example 17:00."
)
NO_TEXT = "A reminder needs a text."
NOT_A_RANGE = "Give date and until as the first and the last day of a range."
NOTHING = "Nothing to change: give a new date, time or text, or done."


@pytest.fixture
def db(tmp_path, monkeypatch):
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


def test_the_body_of_add_keeps_its_own_checks(db):
    with pytest.raises(Failure, match="is not a date"):
        registry.get("add_reminder").run(text="x", date="next thursday")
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
        ({"until": "2024-05-16"}, NOT_A_RANGE),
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
        "When", "Thursday, May 16 at 5:30 PM", "Thursday, May 16 at 4:00 PM"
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
            Row("When", "Thursday, May 16 at 9:05 AM"),
        ),
        note=None,
        done="Reminder added",
        not_done="Not added",
        failed="Couldn't add the reminder",
    )
    assert card("add_reminder", text="x", date="2024-05-16").rows[1] == Row(
        "When", "Thursday, May 16"
    )
    # the year only when it is not this year (the clock is pinned to 2024)
    assert card("add_reminder", text="x", date="2025-12-10", time="16:00").rows[
        1
    ] == Row("When", "Wednesday, December 10, 2025 at 4:00 PM")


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
            Row("When", "Tuesday, May 21 at 5:00 PM", "Monday, May 20 at 4:00 PM"),
            Row("Status", "Done", "Not done"),
        ),
        note=None,
        done="Reminder changed",
        not_done="Not changed",
        failed="Couldn't change the reminder",
    )
    # named by its number, it shows as what it is; what does not change has no was
    assert card("update_reminder", reminder_id=1, time="").rows == (
        Row("Reminder", "Pay rent"),
        Row("When", "Monday, May 20", "Monday, May 20 at 4:00 PM"),
    )


def test_the_card_of_a_delete_names_the_reminder(db):
    add("Pay rent", "2024-05-20")

    assert card("delete_reminder", reminder_id=1) == Card(
        kind="reminder",
        title="Delete this reminder?",
        action="Delete reminder",
        rows=(Row("Reminder", "Pay rent"), Row("When", "Monday, May 20")),
        note="This can't be undone.",
        done="Reminder deleted",
        not_done="Not deleted",
        failed="Couldn't delete the reminder",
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
        {"label": "When", "value": "Thursday, May 16 at 5:00 PM", "was": "4:00 PM"},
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
        "This can't be undone.",
    ]
    # the turn waits BEFORE the delete runs, so the row is still there until approved
    assert stored() == [(1, "Pay rent", "2024-05-20", None, 0)]
