"""Reminders, Calendar and Clock as the page reads them (`app_view.Provider`): each tab
lists its rows by reference with the fields the page draws, a batch's cursor neither
skips nor repeats a row when the list changes between batches, items are read by id (a
gone one left out), and a reminder is marked done or not done by hand.

Every test runs on a fresh in-memory database; the suite pins today to 2024-05-15. No
model, no network.
"""

import json
from datetime import datetime

import pytest

from assistant import apps, calendar_view, clock, clock_view, reminders_view
from assistant.app_view import BadRequest, NotFound, Ref
from assistant.tools import store

REMINDERS = reminders_view.PROVIDER
CALENDAR = calendar_view.PROVIDER
CLOCK = clock_view.PROVIDER


@pytest.fixture
def conn(tmp_path, monkeypatch):
    """A fresh in-memory database with no events seeded."""
    monkeypatch.setattr(store, "CALENDAR_SEED", tmp_path / "no-seed.json")
    with store.temporary_database() as conn:
        yield conn


def remind(conn, text, date, time=None, done=0) -> str:
    rid = conn.execute(
        "INSERT INTO reminders (text,date,time,done) VALUES (?,?,?,?)",
        (text, date, time, done),
    ).lastrowid
    return f"reminder-{rid}"


def number(rid: str) -> int:
    """The number the store holds a reminder's page id (`remind`) by."""
    return int(rid.removeprefix("reminder-"))


def event(conn, event_id, title, start, end, location="") -> str:
    conn.execute(
        "INSERT INTO events (id,title,start,end,location) VALUES (?,?,?,?,?)",
        (event_id, title, start, end, location),
    )
    return f"event-{event_id}"


def in_store(eid: str) -> str:
    """The id the store holds an event's page id (`event`) by."""
    return eid.removeprefix("event-")


def page(listed) -> list[dict]:
    """A batch's rows as the page receives them, without their positions."""
    return [{"ref": item.ref.page(), **item.fields} for item in listed.items]


def ids(listed) -> list[str]:
    return [item.ref.id for item in listed.items]


def test_the_three_apps_are_offered_after_mail():
    assert apps.PROVIDERS["reminders"] is REMINDERS
    assert apps.PROVIDERS["calendar"] is CALENDAR
    assert apps.PROVIDERS["clock"] is CLOCK
    assert (REMINDERS.kinds, CALENDAR.kinds, CLOCK.kinds) == (
        ("reminder",),
        ("event", "reminder"),
        ("reminder",),
    )
    assert REMINDERS.actions == ("done", "undone", "edit", "delete")
    assert CALENDAR.actions == REMINDERS.actions
    assert CLOCK.actions == ()
    assert not any(p.opens or p.search for p in (REMINDERS, CALENDAR, CLOCK))


# ---------- Reminders ----------


def test_each_reminders_tab_lists_its_rows_with_their_fields(conn):
    late = remind(conn, "Call the bank", "2024-05-14", "17:00")
    today = remind(conn, "Submit the receipt", "2024-05-15", "16:00")
    untimed = remind(conn, "Water the plants", "2024-05-15")
    week = remind(conn, "Pay rent", "2024-05-18")
    later = remind(conn, "Renew the passport", "2024-06-30", "09:00")
    done = remind(conn, "Buy milk", "2024-05-15", done=1)

    first = REMINDERS.list(None, None, None)

    assert page(first) == [
        {
            "ref": {"kind": "reminder", "id": late},
            "text": "Call the bank",
            "when": "Tuesday, May 14 at 5:00 PM",
            "date": "2024-05-14",
            "time": "17:00",
            "done": False,
            "overdue": True,
            "note": None,
        },
        {
            "ref": {"kind": "reminder", "id": untimed},
            "text": "Water the plants",
            "when": "Wednesday, May 15",
            "date": "2024-05-15",
            "time": None,
            "done": False,
            "overdue": False,
            "note": None,
        },
        {
            "ref": {"kind": "reminder", "id": today},
            "text": "Submit the receipt",
            "when": "Wednesday, May 15 at 4:00 PM",
            "date": "2024-05-15",
            "time": "16:00",
            "done": False,
            "overdue": False,
            "note": None,
        },
    ]
    assert (first.what, first.next) == ("today", None)
    assert first.items[0].line == "Call the bank | Tuesday, May 14 at 5:00 PM | overdue"
    assert ids(REMINDERS.list("week", None, None)) == [untimed, today, week]
    assert ids(REMINDERS.list("later", None, None)) == [later]
    finished = REMINDERS.list("done", None, None)
    assert ids(finished) == [done] and finished.items[0].fields["done"] is True
    assert finished.what == "done"


def test_a_reminders_list_refuses_what_it_does_not_take(conn):
    with pytest.raises(BadRequest, match="tab"):
        REMINDERS.list("someday", None, None)
    with pytest.raises(BadRequest, match="query"):
        REMINDERS.list(None, "bank", None)
    for cursor in ("not json", json.dumps(["2024-05-15", "", "7"]), json.dumps([1])):
        with pytest.raises(BadRequest, match="cursor"):
            REMINDERS.list("today", None, cursor)


def test_a_reminders_cursor_neither_skips_nor_repeats_when_the_list_changes(conn):
    made = [
        remind(conn, f"Task {n}", "2024-05-15", f"{6 + n // 4:02d}:{n % 4 * 15:02d}")
        for n in range(30)
    ]
    first = REMINDERS.list("today", None, None)
    assert ids(first) == made[:25] and first.next is not None

    # between the batches: two already shown are done, one new comes before the
    # cursor, one new after it (by place in the list, a row would be skipped)
    conn.execute(
        "UPDATE reminders SET done=1 WHERE id IN (?,?)",
        [number(rid) for rid in made[:2]],
    )
    before = remind(conn, "Early one", "2024-05-15", "05:00")
    after = remind(conn, "Late one", "2024-05-15", "23:00")
    second = REMINDERS.list("today", None, first.next)

    assert ids(second) == [*made[25:], after]
    assert before not in ids(second) and second.next is None


def test_a_later_batchs_positions_run_on_from_the_batch_before_it(conn):
    # the page numbers the rows it holds from the first batch on: a row added or
    # removed before the cursor must not renumber the batch the person is reading next
    made = [
        remind(conn, f"Task {n}", "2024-05-15", f"{6 + n // 4:02d}:{n % 4 * 15:02d}")
        for n in range(30)
    ]
    first = REMINDERS.list("today", None, None)
    assert (first.first, len(first.items)) == (1, 25)

    remind(conn, "Early one", "2024-05-15", "05:00")  # one more before the cursor
    assert REMINDERS.list("today", None, first.next).first == 26
    conn.execute(
        "DELETE FROM reminders WHERE id IN (?,?)", [number(rid) for rid in made[:2]]
    )  # two fewer
    assert REMINDERS.list("today", None, first.next).first == 26

    events = [
        event(
            conn,
            str(n),
            f"Slot {n}",
            f"2024-05-15T{n // 2:02d}:{n % 2 * 30:02d}",
            f"2024-05-15T{n // 2:02d}:{n % 2 * 30 + 20:02d}",
        )
        for n in range(1, 31)
    ]
    shown = CALENDAR.list("today", None, None)
    conn.execute("DELETE FROM events WHERE id=?", (in_store(events[0]),))
    assert CALENDAR.list("today", None, shown.next).first == len(shown.items) + 1


def test_reminders_are_read_by_id_and_a_gone_one_is_left_out(conn):
    kept = remind(conn, "Call the bank", "2024-05-15", "09:00")
    gone = remind(conn, "Pay rent", "2024-05-16")
    conn.execute("DELETE FROM reminders WHERE id=?", (number(gone),))

    found = REMINDERS.get([kept, gone, str(number(kept)), "nonsense"])

    assert list(found) == [kept]
    assert found[kept].ref == Ref("reminder", kept)
    assert found[kept].fields["text"] == "Call the bank"
    assert REMINDERS.open(kept) is None


def test_a_reminder_is_marked_done_and_not_done_by_hand(conn):
    rid = remind(conn, "Call the bank", "2024-05-15", "09:00")

    def done() -> int:
        return conn.execute(
            "SELECT done FROM reminders WHERE id=?", (number(rid),)
        ).fetchone()[0]

    assert REMINDERS.act(rid, "done") == [Ref("reminder", rid)]
    assert done() == 1
    assert REMINDERS.act(rid, "undone") == [Ref("reminder", rid)]
    assert done() == 0
    with pytest.raises(BadRequest, match="action"):
        REMINDERS.act(rid, "archive")
    with pytest.raises(NotFound):
        REMINDERS.act("reminder-999", "done")
    with pytest.raises(NotFound):
        REMINDERS.act("x", "done")
    assert done() == 0


# ---------- Calendar ----------


def test_each_calendar_tab_lists_its_events_with_their_fields(conn):
    dentist = event(
        conn, "10", "Dentist", "2024-05-15T10:00", "2024-05-15T11:00", "12 Main St"
    )
    call = event(conn, "9", "Call with Theo", "2024-05-16T14:00", "2024-05-16T14:30")
    hike = event(conn, "3", "Hike", "2024-05-18T08:00", "2024-05-18T12:00")
    event(conn, "4", "Next month", "2024-06-15T08:00", "2024-06-15T09:00")

    today = CALENDAR.list(None, None, None)

    assert page(today) == [
        {
            "ref": {"kind": "event", "id": dentist},
            "title": "Dentist",
            "when": "10:00–11:00 AM",
            "date": "2024-05-15",
            "start": "10:00",
            "end": "11:00",
            "where": "12 Main St",
            "invited_by": None,
        }
    ]
    assert (today.what, today.next) == ("today", None)
    assert today.items[0].line == "Dentist | 10:00–11:00 AM | 12 Main St"
    tomorrow = CALENDAR.list("tomorrow", None, None)
    assert page(tomorrow) == [
        {
            "ref": {"kind": "event", "id": call},
            "title": "Call with Theo",
            "when": "2:00–2:30 PM",
            "date": "2024-05-16",
            "start": "14:00",
            "end": "14:30",
            "where": None,
            "invited_by": None,
        }
    ]
    week = CALENDAR.list("week", None, None)
    assert ids(week) == [dentist, call, hike]
    assert week.what == "this week"
    assert week.items[2].fields["when"] == "Saturday, May 18, 8:00 AM–12:00 PM"


def test_later_lists_every_event_after_this_week(conn):
    last = event(conn, "1", "Brunch", "2024-05-21T11:00", "2024-05-21T12:00")
    first = event(conn, "2", "Dentist", "2024-05-22T09:00", "2024-05-22T09:30")
    far = event(conn, "3", "Trip", "2026-02-01T08:00", "2026-02-01T09:00")
    assert ids(CALENDAR.list("week", None, None)) == [last]
    later = CALENDAR.list("later", None, None)
    assert (ids(later), later.what, later.next) == ([first, far], "later", None)


def test_a_calendar_cursor_neither_skips_nor_repeats_when_the_list_changes(conn):
    made = [
        event(
            conn,
            str(n),
            f"Slot {n}",
            f"2024-05-15T{n // 2:02d}:{n % 2 * 30:02d}",
            f"2024-05-15T{n // 2:02d}:{n % 2 * 30 + 20:02d}",
        )
        for n in range(1, 31)
    ]
    first = CALENDAR.list("today", None, None)
    assert ids(first) == made[:25] and first.next is not None

    conn.execute(
        "DELETE FROM events WHERE id IN (?,?)", [in_store(eid) for eid in made[3:5]]
    )
    event(conn, "40", "Before", "2024-05-15T00:01", "2024-05-15T00:10")
    event(conn, "41", "After", "2024-05-15T23:00", "2024-05-15T23:30")
    second = CALENDAR.list("today", None, first.next)

    assert ids(second) == [*made[25:], "event-41"]
    assert second.next is None
    with pytest.raises(BadRequest, match="cursor"):
        CALENDAR.list("today", None, "[]")
    with pytest.raises(BadRequest, match="tab"):
        CALENDAR.list("month", None, None)


def test_an_invitations_row_says_who_invited_and_an_own_events_says_none(conn):
    invited = event(conn, "1", "Team sync", "2024-05-15T09:00", "2024-05-15T09:30")
    own = event(conn, "2", "Dentist", "2024-05-15T10:00", "2024-05-15T11:00")
    quoted = event(conn, "3", "Retro", "2024-05-15T12:00", "2024-05-15T12:30")
    conn.execute(
        "UPDATE events SET organizer='dana@northwind.example' WHERE id=?",
        (in_store(invited),),
    )
    # Splash wrote it after reading someone else's text: no one invited the person
    conn.execute("UPDATE events SET quotes=1 WHERE id=?", (in_store(quoted),))

    rows = {item.ref.id: item for item in CALENDAR.list(None, None, None).items}

    assert rows[invited].fields["invited_by"] == "dana@northwind.example"
    assert (
        rows[invited].line
        == "Team sync | 9:00–9:30 AM | invited by dana@northwind.example"
    )
    assert rows[own].fields["invited_by"] is None
    assert rows[own].line == "Dentist | 10:00–11:00 AM"
    assert rows[quoted].fields["invited_by"] is None
    assert rows[quoted].outside_text


def test_events_are_read_by_id_and_take_only_an_edit_or_a_delete_by_hand(conn):
    kept = event(conn, "10", "Dentist", "2024-05-15T10:00", "2024-05-15T11:00")

    found = CALENDAR.get([kept, "event-11"])

    assert list(found) == [kept]
    assert found[kept].fields == {
        "title": "Dentist",
        "when": "Wednesday, May 15, 10:00–11:00 AM",
        "date": "2024-05-15",
        "start": "10:00",
        "end": "11:00",
        "where": None,
        "invited_by": None,
    }
    assert CALENDAR.open(kept) is None
    with pytest.raises(BadRequest, match="action"):
        CALENDAR.act(kept, "done")


# ---------- Clock ----------


def test_clock_lists_todays_reminders_still_to_come(conn, monkeypatch):
    now = datetime(2024, 5, 15, 12, 0).astimezone()
    monkeypatch.setattr(clock, "_wall_clock", lambda: now)
    remind(conn, "Past", "2024-05-15", "09:00")
    later = remind(conn, "Pick up the parcel", "2024-05-15", "17:00")
    sooner = remind(conn, "Call Sam", "2024-05-15", "13:30")
    remind(conn, "Untimed", "2024-05-15")
    remind(conn, "Done", "2024-05-15", "18:00", done=1)
    remind(conn, "Tomorrow", "2024-05-16", "10:00")

    listed = CLOCK.list(None, None, None)

    assert page(listed) == [
        {
            "ref": {"kind": "reminder", "id": sooner},
            "text": "Call Sam",
            "when": "1:30 PM",
        },
        {
            "ref": {"kind": "reminder", "id": later},
            "text": "Pick up the parcel",
            "when": "5:00 PM",
        },
    ]
    assert (listed.what, listed.next) == ("still to come today", None)
    assert listed.items[0].line == "Call Sam | 1:30 PM"
    assert list(CLOCK.get([later, "reminder-999"])) == [later]
    for refused, word in (
        (("today", None, None), "tab"),
        ((None, "x", None), "query"),
        ((None, None, "c"), "cursor"),
    ):
        with pytest.raises(BadRequest, match=word):
            CLOCK.list(*refused)
    with pytest.raises(BadRequest, match="action"):
        CLOCK.act(later, "done")
