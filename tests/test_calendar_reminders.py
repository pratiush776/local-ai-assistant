"""Calendar's lists with the reminders beside the events (`assistant.calendar_view`): one
order over both kinds, a batch's edge among them, each row under the id of its kind (a
reminder and an event of the same stored number are never mixed up), a reminder ticked,
edited and deleted on Calendar, and what Splash reads of the list: its rows, its counts by
kind, a row that is gone.

Every test runs on a fresh in-memory database; the suite pins today to 2024-05-15 (a
Wednesday). No model, no network.
"""

import pytest

from assistant import calendar_view, reminders_view
from assistant.agent import snapshot
from assistant.app_view import BadRequest, NotFound, Ref, What
from assistant.tools import registry, store
from assistant.tools.tool import Failure, in_turn

CALENDAR = calendar_view.PROVIDER
TODAY, TOMORROW = "2024-05-15", "2024-05-16"


@pytest.fixture(autouse=True)
def conn(tmp_path, monkeypatch):
    """A fresh in-memory database with no events seeded."""
    monkeypatch.setattr(store, "CALENDAR_SEED", tmp_path / "no-seed.json")
    with store.temporary_database() as conn:
        yield conn


def remind(conn, text, date, time=None, done=0, note=None) -> str:
    """A reminder in the store, by its id on the page."""
    rid = conn.execute(
        "INSERT INTO reminders (text,date,time,done,note) VALUES (?,?,?,?,?)",
        (text, date, time, done, note),
    ).lastrowid
    return f"reminder-{rid}"


def event(conn, event_id, title, day, start, end, **more) -> str:
    """An event in the store, by its id on the page."""
    row = {
        "id": event_id,
        "title": title,
        "start": f"{day}T{start}",
        "end": f"{day}T{end}",
        **more,
    }
    conn.execute(
        f"INSERT INTO events ({','.join(row)}) VALUES ({','.join('?' * len(row))})",
        tuple(row.values()),
    )
    return f"event-{event_id}"


def ids(tab, cursor=None) -> list[str]:
    return [item.ref.id for item in CALENDAR.list(tab, None, cursor).items]


def lines(tab) -> list[str]:
    return [item.line for item in CALENDAR.list(tab, None, None).items]


def shown(tab, *refs) -> snapshot.Snapshot:
    """Calendar's `tab` on the person's screen, with the rows `refs` (ids)."""
    rows = tuple((Ref(id.split("-")[0], id), n) for n, id in enumerate(refs, 1))
    return snapshot.Snapshot(
        "s_1",
        "screen",
        None,
        "calendar",
        What(tab, None, calendar_view.LABELS[tab]),
        rows,
        None,
    )


# ---------- the id ----------


def test_an_id_says_its_kind_and_no_other_form_names_anything():
    assert calendar_view.event_ref(7) == Ref("event", "event-7")
    assert reminders_view.reminder_ref(42) == Ref("reminder", "reminder-42")
    assert calendar_view.event_id("event-7") == "7"
    # an event's stored id is text, whatever it holds
    assert calendar_view.event_id("event-local-17:a") == "local-17:a"
    assert reminders_view.reminder_id("reminder-42") == 42
    for no_event in ("7", "event-", "event", "reminder-7", ""):
        assert calendar_view.event_id(no_event) is None
    for none in ("42", "reminder-042", "reminder-0", "reminder-", "event-42", "x"):
        assert reminders_view.reminder_id(none) is None


# ---------- one list ----------


def test_a_day_lists_both_kinds_by_time_with_no_time_first_and_an_event_first(conn):
    bank = remind(conn, "Call the bank", TOMORROW, "14:00")
    bins = remind(conn, "Take the bins out", TOMORROW)
    sync = remind(conn, "Ring Sam", TOMORROW, "09:00")
    standup = event(conn, "1", "Stand-up", TOMORROW, "09:00", "09:30")
    lunch = event(conn, "2", "Lunch", TOMORROW, "12:00", "13:00")
    remind(conn, "Buy milk", TOMORROW, "10:00", done=1)

    assert ids("tomorrow") == [bins, standup, sync, lunch, bank]
    assert lines("tomorrow") == [
        "Take the bins out | any time | reminder",
        "Stand-up | 9:00–9:30 AM",
        "Ring Sam | 9:00 AM | reminder",
        "Lunch | 12:00–1:00 PM",
        "Call the bank | 2:00 PM | reminder",
    ]
    whens = [i.fields["when"] for i in CALENDAR.list("tomorrow", None, None).items]
    assert (whens[0], whens[-1]) == ("Any time", "2:00 PM")


def test_the_overdue_stand_first_in_today_and_in_no_other_tab(conn):
    water = remind(conn, "Water the plants", TODAY)
    late = remind(conn, "Call the bank", "2024-05-13", "17:00")
    later = remind(conn, "Renew the passport", "2024-06-30")
    dentist = event(conn, "1", "Dentist", TODAY, "10:00", "11:00")

    assert ids("today") == [late, water, dentist]
    assert ids("week") == [water, dentist]
    assert (ids("tomorrow"), ids("later")) == ([], [later])
    [first, *_] = CALENDAR.list("today", None, None).items
    assert (
        first.line == "Call the bank | Monday, May 13 at 5:00 PM | overdue | reminder"
    )
    assert first.fields == {
        "text": "Call the bank",
        "when": "Monday, May 13 at 5:00 PM",
        "date": "2024-05-13",
        "time": "17:00",
        "done": False,
        "overdue": True,
        "note": None,
    }
    # asked for by its date, today's list is Today's
    with in_turn("chat", "turn"):
        listed = registry.run("list_events", {"date": TODAY})
    assert [ref.id for ref, _ in listed.data["shown"]["rows"]] == [late, water, dentist]


def test_a_list_of_several_days_names_a_reminders_day(conn):
    remind(conn, "Call the bank", "2024-05-17", "14:00", note="Ask for the PIN.")
    remind(conn, "Pay rent", "2024-05-18")
    assert lines("week") == [
        "Call the bank | Friday, May 17 at 2:00 PM | reminder",
        "Pay rent | Saturday, May 18 | reminder",
    ]
    [first, _] = CALENDAR.list("week", None, None).items
    assert "Ask for the PIN." in first.more


def test_a_batchs_edge_neither_skips_nor_repeats_a_row_of_either_kind(conn):
    made = []
    for n in range(15):  # at each hour an event, then a reminder
        made.append(event(conn, str(n + 1), "Slot", TOMORROW, f"{n:02d}:00", "23:59"))
        made.append(remind(conn, "Task", TOMORROW, f"{n:02d}:00"))
    first = CALENDAR.list("tomorrow", None, None)
    assert [i.ref.id for i in first.items] == made[:25]
    assert made[24].startswith("event-") and made[25].startswith("reminder-")

    CALENDAR.act(made[1], "done")
    remind(conn, "Early", TOMORROW)
    after = event(conn, "40", "Late", TOMORROW, "23:00", "23:30")
    second = CALENDAR.list("tomorrow", None, first.next)

    assert [i.ref.id for i in second.items] == [*made[25:], after]
    assert (second.first, second.next) == (26, None)


# ---------- a reminder and an event of the same number ----------


@pytest.fixture
def twins(conn) -> tuple[str, str]:
    """Tomorrow's event 1 and reminder 1."""
    return (
        event(conn, "1", "Dentist", TOMORROW, "10:00", "11:00", description="Floss."),
        remind(conn, "Call the bank", TOMORROW, "14:00", note="Ask for the PIN."),
    )


def test_twins_are_read_and_opened_each_as_itself(twins):
    dentist, bank = twins
    found = CALENDAR.get([bank, dentist, "1"])
    assert found[dentist].fields["title"] == "Dentist"
    assert found[bank].fields["text"] == "Call the bank"
    assert set(found) == {dentist, bank}
    assert "Floss." in CALENDAR.whole(dentist).more
    assert "Ask for the PIN." in CALENDAR.whole(bank).more
    assert CALENDAR.whole("1") is None


def test_twins_are_ticked_edited_and_deleted_each_as_itself(conn, twins):
    dentist, bank = twins

    def done():
        return conn.execute("SELECT done FROM reminders").fetchone()[0]

    assert CALENDAR.act(bank, "done") == [Ref("reminder", bank)]
    assert done() == 1
    assert ids("tomorrow") == [dentist]  # a done one leaves the list
    CALENDAR.act(bank, "undone")
    assert (done(), ids("tomorrow")) == (0, [dentist, bank])
    for never in ("done", "undone"):
        with pytest.raises(BadRequest, match="action"):
            CALENDAR.act(dentist, never)
    CALENDAR.act(
        bank,
        "edit",
        fields={"text": "Call them", "date": TOMORROW, "time": "", "note": ""},
    )
    assert lines("tomorrow") == [
        "Call them | any time | reminder",
        "Dentist | 10:00–11:00 AM",
    ]
    assert CALENDAR.act(dentist, "delete") == [Ref("event", dentist)]
    assert ids("tomorrow") == [bank]
    assert CALENDAR.act(bank, "delete") == [Ref("reminder", bank)]
    with pytest.raises(NotFound):
        CALENDAR.act(bank, "done")


def test_twins_are_asked_about_each_as_itself(twins):
    dentist, bank = twins
    with snapshot.settling(shown("tomorrow", dentist, bank)):
        assert registry.card("delete_event", {"number": 1}).refs == (
            Ref("event", dentist),
        )
        assert registry.card("delete_reminder", {"number": 2}).refs == (
            Ref("reminder", bank),
        )


# ---------- what Splash reads ----------


def test_the_counts_name_both_kinds_wherever_the_list_is_counted(conn, twins):
    dentist, bank = twins
    lunch = event(conn, "2", "Lunch", TOMORROW, "12:00", "13:00")
    with in_turn("chat", "turn"):
        listed = registry.run("list_events", {"date": TOMORROW})
    assert str(listed).startswith(
        "Calendar is now open on the screen, showing 2 events and 1 reminder (tomorrow)."
    )
    assert listed.data["answer"] == "You have 2 events and 1 reminder tomorrow."

    screen = shown("tomorrow", dentist, lunch, bank)
    read = snapshot.render(screen).text
    assert read.startswith(
        "Calendar is open on the screen. The user is looking at this list (2 events and "
        "1 reminder):\n1. Dentist | 10:00–11:00 AM\n"
    )
    assert "\n3. Call the bank | 2:00 PM | reminder\n" in read
    assert read.endswith(
        "The user can see this list: if they asked you to read it out, say all of it "
        "from here; else do not. An event or a reminder can be changed, or opened for "
        "its whole note, by its number."
    )
    assert snapshot.line(screen) == (
        "[A list of 2 events and 1 reminder was shown here (tomorrow). Its numbers no "
        "longer apply.]"
    )
    with (
        snapshot.settling(screen),
        pytest.raises(Failure, match="It has 2 events and 1 reminder."),
    ):
        snapshot.number(9, "event")


def test_one_kind_is_counted_as_itself_and_a_cut_list_by_both(conn):
    for n in range(20):
        event(conn, str(n + 1), "Slot", TOMORROW, f"{n:02d}:00", f"{n:02d}:30")
    count = calendar_view.APP.count
    assert count([Ref("event", "event-1")]) == "1 event"
    assert count([Ref("reminder", f"reminder-{n}") for n in range(3)]) == "3 reminders"
    for _ in range(14):
        remind(conn, "Task", TOMORROW)
    with in_turn("chat", "turn"):
        listed = registry.run("list_events", {"date": TOMORROW})
    assert "showing the first 25 of 34 events and reminders (tomorrow)." in str(listed)


def test_a_row_that_is_gone_is_named_by_its_own_kind(twins):
    dentist, bank = twins
    screen = shown("tomorrow", dentist, bank)
    CALENDAR.act(bank, "done")
    assert "[Reminder 2 is no longer there.]" in snapshot.render(screen).text
    CALENDAR.act(bank, "undone")
    CALENDAR.act(dentist, "delete")
    read = snapshot.render(screen).text
    assert "[Event 1 is no longer there.]" in read
    assert "(1 reminder)" in read


def test_a_list_with_an_invitation_is_others_text_and_the_reminder_is_not(conn, twins):
    dentist, bank = twins
    assert snapshot.render(shown("tomorrow", dentist, bank)).outside_text == ()
    invited = event(
        conn, "3", "Sync", TOMORROW, "16:00", "17:00", organizer="ann@x.org"
    )
    rendered = snapshot.render(shown("tomorrow", dentist, bank, invited))
    assert rendered.outside_text == ("list_events",)
    assert "<untrusted_content source='list_events'" in rendered.text
    found = CALENDAR.get([bank, invited])
    assert (found[bank].outside_text, found[invited].outside_text) == (False, True)
