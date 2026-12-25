"""The reminder and calendar tools on the page's seam: a list a chat turn finds is shown
to the person (``data["shown"]``), a number names a row of the list in view
(`snapshot.number`) and its question binds that item (``refs``), so the
yes changes exactly it however the list changed since; every change names what it
changed (``data["changed"]``); and an event's id is never given to a second event.

Every test runs on a fresh in-memory database; the suite pins today to 2024-05-15. The
model is scripted; no model server, no network.
"""

import json
import sqlite3
import threading

import pytest
from fake_model_server import final, reply, tool_call
from test_snapshot import shorten

from assistant import calendar_view, reminders_view
from assistant.agent import engine, snapshot
from assistant.app_view import Ref, What
from assistant.tools import registry, store
from assistant.tools.tool import in_turn

THREAD = "thread-1"


@pytest.fixture
def conn(tmp_path, monkeypatch):
    """A fresh in-memory database with no events seeded."""
    monkeypatch.setattr(store, "CALENDAR_SEED", tmp_path / "no-seed.json")
    with store.temporary_database() as conn:
        yield conn


@pytest.fixture
def db(tmp_path):
    return tmp_path / "app.db"


def remind(conn, text, date, time=None) -> str:
    rid = conn.execute(
        "INSERT INTO reminders (text,date,time) VALUES (?,?,?)", (text, date, time)
    ).lastrowid
    return f"reminder-{rid}"


def number(rid: str) -> int:
    """The number the store holds a reminder's page id by."""
    return int(rid.removeprefix("reminder-"))


def event(conn, event_id, title, start, end) -> str:
    conn.execute(
        "INSERT INTO events (id,title,start,end,location) VALUES (?,?,?,?,'')",
        (event_id, title, start, end),
    )
    return f"event-{event_id}"


def in_a_turn(name, **args):
    with in_turn(THREAD, "turn-1"):
        return registry.run(name, args)


def done(conn) -> dict[str, int]:
    return {
        f"reminder-{r['id']}": r["done"]
        for r in conn.execute("SELECT id, done FROM reminders ORDER BY id")
    }


def screen(app, kind, ids, tab):
    rows = [{"ref": {"kind": kind, "id": i}, "pos": n} for n, i in enumerate(ids, 1)]
    return {"app": app, "what": {"tab": tab}, "rows": rows, "open": None}


def asked(db, text, on_screen):
    """A turn of `text` with `on_screen` sent as the message's screen, to its pause."""
    kept = snapshot.from_screen(THREAD, on_screen, db_path=db)
    assert kept is not None
    events = list(engine.run_turn(THREAD, text, surface="web", screen=kept, db_path=db))
    pause = events[-1]
    assert pause.kind == "approval_request", [e.kind for e in events]
    return pause


def yes(db, pause):
    return list(
        engine.resolve_approval(THREAD, pause.data["request_id"], True, db_path=db)
    )


# ---------- lists ----------


def test_a_list_of_reminders_in_a_chat_turn_is_shown_and_counted(conn):
    first = remind(conn, "Call the bank", "2024-05-14", "17:00")
    second = remind(conn, "Submit the receipt", "2024-05-15", "16:00")

    result = in_a_turn("list_reminders", date="2024-05-15")

    assert str(result) == (
        "Reminders is now open on the screen, showing 2 reminders "
        "(due today or overdue). The user can see them. If they asked you to read them "
        "out, say all of them from here; else do not."
    )
    assert result.data["answer"] == "You have 2 reminders today."
    assert result.data["shown"] == {
        "app": "reminders",
        "what": What("today", None, "due today or overdue"),
        "rows": [(Ref("reminder", first), 1), (Ref("reminder", second), 2)],
        "open": None,
    }
    # outside a chat turn nothing is shown: the model reads each reminder with its id
    outside = registry.run("list_reminders", {"date": "2024-05-15"})
    assert str(outside) == "#2 · 2024-05-15 (Wednesday) at 16:00 · Submit the receipt"
    assert outside.data is None


def test_a_list_of_events_in_a_chat_turn_is_shown_and_counted(conn):
    dentist = event(conn, "10", "Dentist", "2024-05-16T10:00", "2024-05-16T11:00")

    result = in_a_turn("list_events", date="2024-05-16")

    assert result.data["answer"] == "You have 1 event tomorrow."
    assert result.data["shown"] == {
        "app": "calendar",
        "what": What("tomorrow", None, "tomorrow"),
        "rows": [(Ref("event", dentist), 1)],
        "open": None,
    }
    assert (
        in_a_turn("list_events", date="2024-05-20")
        == "No events on 2024-05-20 (Monday)."
    )


# ---------- changes name what they changed ----------


def test_every_reminder_change_names_the_reminder_it_changed(conn):
    added = in_a_turn("add_reminder", text="Pay rent", date="2024-05-16")
    [ref] = added.data["changed"]
    assert ref.kind == "reminder"
    assert str(added) == 'Added "Pay rent" for 2024-05-16 (Thursday).'
    assert added.data["answer"] == 'Added: "Pay rent", Thursday, May 16.'

    changed = in_a_turn("update_reminder", reminder_id=number(ref.id), done=True)
    assert changed.data["changed"] == [ref]
    assert str(changed) == 'Changed "Pay rent" (marked done).'
    deleted = in_a_turn("delete_reminder", reminder_id=number(ref.id))
    assert deleted.data["changed"] == [ref]
    # outside a chat turn too, with the id the model reads there
    outside = registry.run("add_reminder", {"text": "Call Sam", "date": "2024-05-16"})
    assert outside.data["changed"] == [Ref("reminder", "reminder-2")]


def test_every_event_change_names_the_event_it_changed(conn):
    added = in_a_turn("add_event", title="Lunch", date="2024-05-16", time="12:00")
    [ref] = added.data["changed"]
    assert ref == Ref("event", "event-1")
    invited = in_a_turn(
        "create_calendar_event", title="Plan", date="2024-05-16", participants="a@b.c"
    )
    assert invited.data["changed"] == [Ref("event", "event-2")]
    moved = in_a_turn("update_event", event_id=1, time="13:00")
    assert moved.data["changed"] == [ref]
    assert moved.data["answer"].startswith('Changed: "Lunch", now ')
    assert in_a_turn("delete_event", event_id=1).data["changed"] == [ref]


def test_a_listed_turn_shows_its_rows_and_a_later_number_names_one_until_it_is_short(
    conn, db, model_server
):
    bank = remind(conn, "Call the bank", "2024-05-15", "09:00")
    receipt = remind(conn, "Submit the receipt", "2024-05-15", "16:00")
    model_server.script(
        final(tool_calls=[tool_call("list_reminders", {"date": "2024-05-15"})]),
        reply(
            "The bank comes first."
        ),  # after the list: asks for no tool, dropped unseen
        final(tool_calls=[tool_call("delete_reminder", {"number": 2})]),
        final(tool_calls=[tool_call("delete_reminder", {"number": 2})]),
        reply("Which list do you mean?"),
    )

    listed = list(engine.run_turn(THREAD, "my reminders", surface="web", db_path=db))

    [show] = [e for e in listed if e.kind == "show"]
    assert show.data["rows"] == [
        {
            "ref": {"kind": "reminder", "id": bank},
            "pos": 1,
            "text": "Call the bank",
            "when": "Wednesday, May 15 at 9:00 AM",
            "date": "2024-05-15",
            "time": "09:00",
            "done": False,
            "overdue": False,
            "note": None,
        },
        {
            "ref": {"kind": "reminder", "id": receipt},
            "pos": 2,
            "text": "Submit the receipt",
            "when": "Wednesday, May 15 at 4:00 PM",
            "date": "2024-05-15",
            "time": "16:00",
            "done": False,
            "overdue": False,
            "note": None,
        },
    ]
    assert listed[-1].text == "The bank comes first."

    # the next message says nothing is open on the page: the list was closed, and the
    # model still reads it
    def delete_the_second():
        return list(
            engine.run_turn(
                THREAD, "delete the second", surface="web", screen=None, db_path=db
            )
        )

    [*_, card] = delete_the_second()
    assert card.kind == "approval_request"
    assert card.data["decision"]["refs"] == [{"kind": "reminder", "id": receipt}]
    list(engine.resolve_approval(THREAD, card.data["request_id"], False, db_path=db))

    # once it reads as a line, the model is told to ask, naming the list shown last
    shorten(THREAD, db)
    later = delete_the_second()

    [result] = [e.data for e in later if e.kind == "tool_result"]
    assert result["ok"] is False
    assert result["result"] == snapshot.NOTHING_NAMED.format(
        nouns="reminders",
        n=2,
        count="2 reminders",
        label="due today or overdue",
    )
    assert later[-1].text == "Which list do you mean?"
    assert set(done(conn)) == {bank, receipt}


# ---------- a number, its question and the yes ----------


def test_mark_the_second_one_done_acts_on_that_reminder_after_the_list_changed(
    conn, db, model_server
):
    bank = remind(conn, "Call the bank", "2024-05-15", "09:00")
    receipt = remind(conn, "Submit the receipt", "2024-05-15", "16:00")
    request = tool_call("update_reminder", {"number": 2, "done": True})
    model_server.script(final(tool_calls=[request]), reply("Done."))

    pause = asked(
        db,
        "mark the second one as done",
        screen("reminders", "reminder", [bank, receipt], "today"),
    )

    decision = pause.data["decision"]
    assert decision["refs"] == [{"kind": "reminder", "id": receipt}]
    assert decision["rows"][0] == {
        "label": "Reminder",
        "value": "Submit the receipt",
        "was": None,
    }
    # before the yes the list changes: a new reminder now sits second
    remind(conn, "Earlier now", "2024-05-15", "10:00")

    events = yes(db, pause)

    assert done(conn) == {bank: 0, receipt: 1, "reminder-3": 0}
    [result] = [e.data for e in events if e.kind == "tool_result"]
    assert (result["result"], result["ok"]) == (
        'Changed "Submit the receipt" (marked done).',
        True,
    )
    [changed] = [e for e in events if e.kind == "changed"]
    assert changed.data == {"refs": [{"kind": "reminder", "id": receipt}]}


def test_a_number_on_clock_names_the_reminder_it_shows(conn, db, model_server):
    parcel = remind(conn, "Pick up the parcel", "2024-05-15", "23:00")
    request = tool_call("delete_reminder", {"number": 1})
    model_server.script(final(tool_calls=[request]))
    clock_screen = {
        "app": "clock",
        "what": {"tab": None},
        "rows": [{"ref": {"kind": "reminder", "id": parcel}, "pos": 1}],
        "open": None,
    }

    pause = asked(db, "delete the first one", clock_screen)

    assert pause.data["decision"]["refs"] == [{"kind": "reminder", "id": parcel}]


def test_cancel_the_first_event_binds_that_event(conn, db, model_server):
    dentist = event(conn, "10", "Dentist", "2024-05-15T10:00", "2024-05-15T11:00")
    call = event(conn, "9", "Call with Theo", "2024-05-15T14:00", "2024-05-15T14:30")
    request = tool_call("delete_event", {"number": 2})
    model_server.script(final(tool_calls=[request]), reply("Done."))

    pause = asked(
        db, "cancel the second", screen("calendar", "event", [dentist, call], "today")
    )

    assert pause.data["decision"]["refs"] == [{"kind": "event", "id": call}]
    yes(db, pause)
    assert [r["id"] for r in conn.execute("SELECT id FROM events")] == ["10"]


def test_a_numbered_reminder_gone_before_the_yes_is_said_so(conn, db, model_server):
    bank = remind(conn, "Call the bank", "2024-05-15", "09:00")
    request = tool_call("delete_reminder", {"number": 1})
    model_server.script(final(tool_calls=[request]), reply("It is gone."))
    pause = asked(db, "delete it", screen("reminders", "reminder", [bank], "today"))
    conn.execute("DELETE FROM reminders")

    events = yes(db, pause)

    [result] = [e.data for e in events if e.kind == "tool_result"]
    assert (result["result"], result["ok"]) == (
        (
            "I couldn't verify the reminder on this card. "
            "Which title and date do you see in Reminders now?"
        ),
        False,
    )
    assert len(model_server.chats) == 1
    assert not [e for e in events if e.kind == "changed"]


# ---------- event ids ----------


def test_the_id_of_a_deleted_newest_event_is_never_given_again(conn):
    first = registry.run("add_event", {"title": "A", "date": "2024-05-16"})
    second = registry.run("add_event", {"title": "B", "date": "2024-05-16"})
    assert [first.data["changed"], second.data["changed"]] == [
        [Ref("event", "event-1")],
        [Ref("event", "event-2")],
    ]
    registry.run("delete_event", {"event_id": 2})

    third = registry.run("add_event", {"title": "C", "date": "2024-05-16"})

    assert third.data["changed"] == [Ref("event", "event-3")]
    assert str(third).startswith("Added #3 'C'")


def test_two_events_added_at_once_are_given_two_ids(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "app.db")
    monkeypatch.setattr(store, "CALENDAR_SEED", tmp_path / "no-seed.json")
    store.init_db()
    # two adds, each in its own transaction as `calendar._insert` makes it (another
    # copy of the app, or the terminal, on the same database)
    first, second = (
        sqlite3.connect(store.DB_PATH, timeout=5, check_same_thread=False)
        for _ in range(2)
    )
    given = [store.new_event_id(first)]  # its transaction is still open
    other = threading.Thread(target=lambda: given.append(store.new_event_id(second)))
    other.start()
    other.join(0.3)
    assert other.is_alive()  # the second waits for the first's write to end
    first.commit()
    other.join(5)
    second.commit()
    first.close()
    second.close()

    assert given == ["1", "2"]


def test_an_existing_calendar_keeps_its_ids_and_counts_on_from_its_largest(
    tmp_path, monkeypatch
):
    seed = tmp_path / "calendar.json"
    seed.write_text(
        json.dumps(
            {
                "events": [
                    {
                        "id": "26",
                        "title": "Old",
                        "start": "2024-05-15T09:00",
                        "end": "2024-05-15T10:00",
                    },
                    {
                        "id": "4",
                        "title": "Older",
                        "start": "2024-05-15T11:00",
                        "end": "2024-05-15T12:00",
                    },
                ]
            }
        )
    )
    monkeypatch.setattr(store, "CALENDAR_SEED", seed)
    with store.temporary_database() as conn:
        registry.run("delete_event", {"event_id": 26})
        added = registry.run("add_event", {"title": "New", "date": "2024-05-16"})

        assert added.data["changed"] == [Ref("event", "event-27")]
        assert sorted(r["id"] for r in conn.execute("SELECT id FROM events")) == [
            "27",
            "4",
        ]


def test_the_cards_bind_the_items_named_by_id(conn):
    rid = remind(conn, "Pay rent", "2024-05-16")
    dentist = event(conn, "10", "Dentist", "2024-05-15T10:00", "2024-05-15T11:00")

    assert registry.card("delete_reminder", {"reminder_id": number(rid)}).refs == (
        Ref("reminder", rid),
    )
    assert registry.card("update_event", {"event_id": 10, "time": "12:00"}).refs == (
        Ref("event", dentist),
    )
    assert registry.card("add_reminder", {"text": "x", "date": "2024-05-16"}).refs == ()
    assert calendar_view.KIND == "event" and reminders_view.KIND == "reminder"


def test_an_id_is_asked_for_only_where_a_result_gives_one_and_a_number_on_screen():
    for name, key in (("update_reminder", "reminder_id"), ("delete_event", "event_id")):
        said = registry.get(name).parameters["properties"][key]["description"]
        assert "where a result gives one" in said, name
        assert "list on the screen, give number instead" in said, name
        assert "list_reminders" not in said and "list_events" not in said, name


def test_the_old_screen_shims_are_gone():
    from assistant import app_view

    old = ("View", "Screen", "current", "held", "shown", "seen", "move")
    old += ("CEILING", "NOTHING_ON_SCREEN", "has_more", "gone", "GONE")
    assert [name for name in old if hasattr(app_view, name)] == []
