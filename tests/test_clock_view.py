"""Clock as an app (`assistant.clock_view`) in a chat turn, on the real store: only the
page opens it (no tool of the model does); with Clock on the person's screen, the model
reads today's reminders still to come beside the message (never the time, which
`current_time` gives); an empty Clock says so; it lists at most `clock_view.MOST`.

Today is pinned to `TODAY` (a Friday) and the time of day to `NOW`; the reminders are a
store of the test's. The model is scripted; every test has its own database.
"""

from datetime import UTC, datetime

import pytest
from fake_model_server import final, reply, tool_call, untimed

from assistant import clock, clock_view
from assistant.agent import engine, snapshot
from assistant.conversations import record
from assistant.conversations import store as conversations
from assistant.tools import registry, store

TODAY = "2026-12-04"  # a Friday
NOW = datetime(2026, 12, 4, 14, 30, tzinfo=UTC)  # its time of day is the one read

# (text, day, time, done)
REMINDERS = [
    ("Pay rent", TODAY, "09:00", False),  # earlier today
    ("Pick up the parcel", TODAY, "17:00", False),
    ("Call mom", TODAY, "15:00", False),
    ("Water the plants", TODAY, None, False),  # no time
    ("Gym", TODAY, "18:00", True),  # done
    ("Stand up", TODAY, "14:30", False),  # now, not later
    ("Dentist", "2026-12-05", "10:00", False),  # tomorrow
]
CLOCK_SHOWN = (
    "Clock is open on the screen. It shows the time and the user's reminders still to "
    "come today (2 reminders):\n"
    "1. Call mom | 3:00 PM\n"
    "2. Pick up the parcel | 5:00 PM\n"
    "The user can see this."
)
CLOCK_EMPTY = (
    "Clock is open on the screen. It shows the time; no reminders are still to come "
    "today."
)


@pytest.fixture(autouse=True)
def reminders(tmp_path, monkeypatch):
    """Today is `TODAY` at the time of day of `NOW`, and the reminders are an empty
    store of the test's."""
    monkeypatch.setenv("ASSISTANT_TODAY", TODAY)
    monkeypatch.setattr(clock, "_wall_clock", lambda: NOW)
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "assistant.db")
    monkeypatch.setattr(store, "CALENDAR_SEED", tmp_path / "no-seed.json")
    monkeypatch.setattr(store, "_db_ready", False)
    store.ensure_ready()


@pytest.fixture
def seeded():
    with store.connect() as conn:
        conn.executemany(
            "INSERT INTO reminders (text,date,time,done) VALUES (?,?,?,?)",
            [(text, day, at, int(done)) for text, day, at, done in REMINDERS],
        )


@pytest.fixture
def db(tmp_path):
    return tmp_path / "app.db"


@pytest.fixture
def thread(db):
    return conversations.create_thread(db_path=db)


def turn(thread, db, text, **screen):
    """A turn from a surface with no screen, or with the snapshot `screen["screen"]`
    as the message's screen."""
    return list(engine.run_turn(thread, text, surface="web", db_path=db, **screen))


def opened(thread, db):
    """Clock as the page shows it, as a message's screen says it: its whole list."""
    listed = clock_view.PROVIDER.list(None, None, None)
    return snapshot.from_screen(
        thread,
        {
            "app": "clock",
            "what": {"tab": None},
            "rows": [
                {"ref": item.ref.page(), "pos": n}
                for n, item in enumerate(listed.items, 1)
            ],
        },
        db_path=db,
    )


def said(events):
    return "".join(e.text for e in events if e.kind == "delta")


def results(events):
    return [e for e in events if e.kind == "tool_result"]


def last_request(model_server):
    return model_server.chats[-1].json["messages"]


def newest_message(model_server):
    return [
        m["content"] for m in untimed(last_request(model_server)) if m["role"] == "user"
    ][-1]


# ---------- the user opens it ----------


def test_with_clock_open_the_model_reads_the_reminders_still_to_come(
    seeded, model_server, thread, db
):
    model_server.script(reply("Call mom is next, at 3."))

    turn(thread, db, "what's next?", screen=opened(thread, db))

    assert newest_message(model_server) == f"{CLOCK_SHOWN}\n\nwhat's next?"
    # the time it shows is the page's alone: the model reads it from current_time
    sent = last_request(model_server)
    assert not any("2:30" in str(m["content"]) for m in sent)
    # the user's own reminders: nothing counted as a stranger's
    turn_id = record.entries(thread, db_path=db)[0].turn_id
    assert engine._read_by(record.turn_entries(thread, turn_id, db_path=db)) == []


def test_clock_open_with_no_rows_on_the_page_says_it_shows_the_time(
    model_server, thread, db
):
    # the page's Clock draws the time alone, so it reports no rows
    with store.connect() as conn:
        conn.execute(
            "INSERT INTO reminders (text,date,time) VALUES ('Pay rent', ?, '09:00')",
            (TODAY,),
        )
    model_server.script(reply("Nothing else today."))

    turn(thread, db, "anything left?", screen=opened(thread, db))

    assert newest_message(model_server) == f"{clock_view.FACE}\n\nanything left?"


def test_clock_shows_at_most_twenty_and_the_model_reads_them(model_server, thread, db):
    with store.connect() as conn:
        conn.executemany(
            "INSERT INTO reminders (text,date,time) VALUES (?, ?, ?)",
            [
                (f"Task {i + 1:02d}", TODAY, f"{15 + i // 6}:{i % 6 * 10:02d}")
                for i in range(21)
            ],
        )
    listed = clock_view.PROVIDER.list(None, None, None)
    assert (len(listed.items), listed.next) == (clock_view.MOST, None)
    model_server.script(reply("Task 01 is next."))

    turn(thread, db, "what's next?", screen=opened(thread, db))

    shown = newest_message(model_server)
    assert shown.startswith(
        "Clock is open on the screen. It shows the time and the user's reminders still "
        "to come today (20 reminders):\n1. Task 01 | 3:00 PM\n"
    )
    assert "\n20. Task 20 | 6:10 PM\nThe user can see this.\n\n" in shown
    assert "Task 21" not in shown


# ---------- no tool of the model opens it ----------


def test_no_tool_of_the_model_opens_clock(seeded, model_server, thread, db):
    assert "show_clock" not in registry.names()
    assert "show_clock" not in [m["function"]["name"] for m in registry.menu()]

    model_server.script(
        final(tool_calls=[tool_call("show_clock", {})]),
        reply("I can't open the clock."),
    )
    events = turn(thread, db, "open the clock")
    [result] = results(events)
    assert (result.data["result"], result.data["ok"]) == (
        "Tool 'show_clock' is not available in this run.",
        False,
    )
    assert [e for e in events if e.kind == "show"] == []
    assert snapshot.last(thread, db_path=db) is None


def test_current_time_says_the_time_and_opens_nothing(seeded, model_server, thread, db):
    model_server.script(
        final(tool_calls=[tool_call("current_time", {})]), reply("It is 2:30 PM.")
    )
    events = turn(thread, db, "what time is it?")
    [result] = results(events)
    assert result.data["result"] == "2026-12-04 (Friday) at 14:30"
    assert [e for e in events if e.kind == "show"] == []
    assert said(events) == "It is 2:30 PM."
    assert snapshot.last(thread, db_path=db) is None
