"""Clock as an app on the framework (`assistant.clock_view`): only the user opens it (the
web call's "start"); it shows the time now and today's reminders still to come, the
model reads those reminders from the view on its next turn (never the time) with one
line saying the user opened it; no tool of the model opens it and `current_time` is
as it was; one view per chat with the other apps; its numbers name nothing to change;
the user and `screen` close it.

Today is pinned to `TODAY` (a Friday) and the time of day to `NOW`; the reminders are a
store of the test's. The model is scripted; every test has its own database. Mail,
where a test needs it, is the Gmail double over a mailbox written per test.
"""

import json
import sys
import time
from contextlib import ExitStack
from datetime import UTC, datetime

import pytest
from fake_model_server import final, reply, tool_call
from fastapi.testclient import TestClient

from assistant import app_view, clock, clock_view, mcp
from assistant.agent import engine, screen, security
from assistant.api import app as api
from assistant.context import builder
from assistant.conversations import record
from assistant.conversations import store as conversations
from assistant.mcp import demo, settings
from assistant.mcp.settings import Server
from assistant.tools import registry, store

TODAY = "2026-12-04"  # a Friday
NOW = datetime(2026, 12, 4, 14, 30, tzinfo=UTC)  # its time of day is the one read
HERE = "http://127.0.0.1:8000"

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
RETIRED_CLOCK = (
    "[An earlier Clock list, no longer on the screen. Its numbers no longer apply.]"
)
RETIRED_REMINDERS = (
    "[An earlier Reminders list, no longer on the screen. Its numbers no longer apply.]"
)
CLOCK_EMPTY = (
    "Clock is open on the screen. It shows the time; no reminders are still to come "
    "today."
)
CLOCK_CALL = {
    "role": "assistant",
    "content": "",
    "tool_calls": [{"function": {"name": "show_clock", "arguments": {}}}],
}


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


def turn(thread, db, text):
    return list(engine.run_turn(thread, text, surface="web", db_path=db))


def views(events):
    return [e.data["view"] for e in events if e.kind == "view"]


def said(events):
    return "".join(e.text for e in events if e.kind == "delta")


def results(events):
    return [e for e in events if e.kind == "tool_result"]


def started(thread, db):
    return screen.screen_click(thread, "start", "clock", None, db_path=db)


def last_request(model_server):
    return model_server.chats[-1].json["messages"]


def tool_contents(model_server, name="show_clock"):
    return [
        m["content"]
        for m in last_request(model_server)
        if m["role"] == "tool" and m.get("tool_name") == name
    ]


def screen_events(thread, db):
    return [
        e.payload["data"]
        for e in record.entries(thread, db_path=db)
        if e.kind == "note" and e.payload["what"] == builder.SCREEN_EVENT
    ]


# ---------- the user opens it ----------


def test_the_user_opens_clock_and_the_model_reads_the_reminders_still_to_come(
    seeded, model_server, thread, db
):
    view = started(thread, db)

    assert model_server.chats == []  # no model call
    assert isinstance(view, clock_view.View)
    assert view.page() == {
        "app": "clock",
        "version": 1,
        "title": "Clock",
        "as_of": "2026-12-04T00:00:00Z",
        "filter": {"tab": None, "search": None},
        "tabs": [],
        "rows": [
            {"n": 1, "text": "Call mom", "when": "3:00 PM"},
            {"n": 2, "text": "Pick up the parcel", "when": "5:00 PM"},
        ],
        "total": 2,
        "more": False,
        "window": {"first": 1, "last": 2},
        "open": None,
        "asking": None,
        "now": "Friday, December 4 at 2:30 PM",
    }
    assert screen.view_of(thread, db) == view
    assert screen_events(thread, db) == [{"event": "start"}]
    # the user's own reminders: nothing fenced, nothing counted as a stranger's
    assert view.fence is None
    assert engine._read_by([], record.entries(thread, db_path=db)) == []

    model_server.script(reply("Call mom is next, at 3."))
    turn(thread, db, "what's next?")
    sent = last_request(model_server)
    assert sent[-3:] == [
        CLOCK_CALL,
        {"role": "tool", "tool_name": "show_clock", "content": CLOCK_SHOWN},
        {
            "role": "user",
            "content": "[On the screen: the user opened Clock.]\nwhat's next?",
        },
    ]
    # the time it shows is the page's alone: the model reads it from current_time
    assert not any("2:30" in str(m["content"]) for m in sent)
    offered = [s["function"]["name"] for s in model_server.chats[-1].json["tools"]]
    assert "show_clock" not in offered


def test_clock_with_nothing_still_to_come_says_so(model_server, thread, db):
    with store.connect() as conn:
        conn.execute(
            "INSERT INTO reminders (text,date,time) VALUES ('Pay rent', ?, '09:00')",
            (TODAY,),
        )
    view = started(thread, db)
    assert (view.version, view.rows) == (1, ())
    assert view.page()["rows"] == []

    model_server.script(reply("Nothing else today."))
    turn(thread, db, "anything left?")
    assert tool_contents(model_server) == [CLOCK_EMPTY]


def test_a_cut_clock_says_how_many_are_still_to_come(model_server, thread, db):
    with store.connect() as conn:
        conn.executemany(
            "INSERT INTO reminders (text,date,time) VALUES (?, ?, ?)",
            [
                (f"Task {i + 1:02d}", TODAY, f"{15 + i // 6}:{i % 6 * 10:02d}")
                for i in range(21)
            ],
        )
    view = started(thread, db)
    page = view.page()
    assert (len(page["rows"]), page["total"], page["more"]) == (20, 21, False)
    [result] = [
        e.payload["result"]
        for e in record.entries(thread, db_path=db)
        if e.kind == "tool"
    ]
    assert result == (
        "Clock is now open on the screen, showing the first 20 of 21 reminders (still "
        "to come today). The user can see them. Say one short line."
    )

    # its list never grows: more gives it back as it is, and records nothing
    kept = len(record.entries(thread, db_path=db))
    assert screen.screen_click(thread, "more", None, 1, db_path=db) == view
    assert len(record.entries(thread, db_path=db)) == kept

    model_server.script(reply("Task 01 is next."))
    turn(thread, db, "what's next?")
    # the model reads the rows on the person's screen: before the page reports
    # them, the first 8
    [shown] = tool_contents(model_server)
    assert shown.startswith(
        "Clock is open on the screen. The user is looking at a list of 20 reminders. "
        "Rows 1 to 8 are on their screen now:\n1. Task 01 | 3:00 PM\n"
    )
    assert shown.endswith(
        "\n8. Task 08 | 4:10 PM\nThe user can see this. The other rows are a scroll "
        "away: the user may name any of the 20 by its number."
    )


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
    assert views(events) == []
    assert screen.view_of(thread, db) is None


def test_current_time_says_the_time_and_opens_nothing(seeded, model_server, thread, db):
    model_server.script(
        final(tool_calls=[tool_call("current_time", {})]), reply("It is 2:30 PM.")
    )
    events = turn(thread, db, "what time is it?")
    [result] = results(events)
    assert result.data["result"] == "2026-12-04 (Friday) at 14:30"
    assert views(events) == []
    assert said(events) == "It is 2:30 PM."
    assert screen.view_of(thread, db) is None


def test_show_clock_outside_a_chat_opens_nothing(seeded):
    result = registry.run("show_clock", {})
    assert (str(result), result.failed) == ("Clock opens only on the screen.", True)


# ---------- one view per chat ----------


def test_another_apps_list_replaces_clock_and_clock_replaces_it(
    seeded, model_server, thread, db
):
    started(thread, db)
    model_server.script(
        final(tool_calls=[tool_call("list_reminders", {"date": TODAY})])
    )
    listed = turn(thread, db, "what are my reminders today?")
    [view] = views(listed)
    assert (view["app"], view["version"]) == ("reminders", 2)

    model_server.script(reply("Ok."))
    turn(thread, db, "thanks")
    assert tool_contents(model_server) == [RETIRED_CLOCK]

    again = started(thread, db)
    assert isinstance(again, clock_view.View) and again.version == 3
    model_server.script(reply("Ok."))
    turn(thread, db, "and now?")
    assert tool_contents(model_server) == [RETIRED_CLOCK, CLOCK_SHOWN]
    assert tool_contents(model_server, "list_reminders") == [RETIRED_REMINDERS]


def test_clocks_numbers_name_nothing_to_change(seeded, model_server, thread, db):
    view = started(thread, db)
    with app_view.held(app_view.Screen(view)):
        assert registry.check("update_reminder", {"number": 1, "done": True}) == (
            "There is no reminder 1. There is no list of reminders on the screen."
        )
        assert registry.check("delete_event", {"number": 1}) == (
            "There is no event 1. There is no list of events on the screen."
        )


@pytest.mark.parametrize(
    ("action", "value", "version", "refused"),
    [
        ("done", 1, 1, "action"),
        ("open", 1, 1, "action"),
        ("search", "rent", 1, "action"),
        ("tab", "today", 1, "tab"),
        ("back", None, 9, "stale"),
    ],
)
def test_a_click_clock_does_not_do_is_refused(
    seeded, model_server, thread, db, action, value, version, refused
):
    started(thread, db)
    assert screen.screen_click(thread, action, value, version, db_path=db) == refused
    assert started(thread, db) == "stale"
    assert screen_events(thread, db) == [{"event": "start"}]


# ---------- closing ----------


def test_the_user_closes_clock_and_the_model_is_told(seeded, model_server, thread, db):
    started(thread, db)
    assert screen.screen_click(thread, "close", None, 1, db_path=db) is None
    assert screen.view_of(thread, db) is None

    model_server.script(reply("Ok."))
    turn(thread, db, "thanks")
    assert tool_contents(model_server) == [RETIRED_CLOCK]
    assert [m["content"] for m in last_request(model_server) if m["role"] == "user"][
        -1
    ] == "[On the screen: the user closed Clock.]\nthanks"


def _email(file_id: str, **fields) -> dict:
    return {
        "id": file_id,
        "timestamp": "2026-12-03T10:00:00",
        "sender": "Mark Davies <mark@example.com>",
        "recipients": ["owner@example.com"],
        "cc": [],
        "bcc": [],
        "subject": "Hello",
        "body": "Hello.",
        "status": "received",
        "read": True,
        **fields,
    }


@pytest.fixture
def mail(tmp_path, monkeypatch):
    """The Gmail double over one email, connected for the test (it brings `screen` to
    the menu)."""
    path = tmp_path / "mailbox.json"
    path.write_text(
        json.dumps({"account_email": "owner@example.com", "emails": [_email("hi")]})
    )
    args = ["-m", "gmail_double", "--mailbox", str(path), "--approval", "allowed"]
    server = Server(
        name="gmail",
        definition=settings.definition("gmail"),
        command=sys.executable,
        args=(*args, "--today", TODAY),
        env={"PYTHONPATH": str(demo.SOURCE)},
    )
    monkeypatch.setattr(security, "known_contacts", lambda: frozenset())
    with ExitStack() as stack:
        hub = stack.enter_context(mcp.connected([server]))
        deadline = time.monotonic() + server.connect_seconds
        while time.monotonic() < deadline and any(
            s.state == "starting" for s in hub.status()
        ):
            time.sleep(0.02)
        yield hub


def test_screen_closes_clock_and_code_ends_the_turn(
    mail, seeded, model_server, thread, db
):
    started(thread, db)
    model_server.script(final(tool_calls=[tool_call("screen", {"action": "close"})]))
    events = turn(thread, db, "close the clock")

    [result] = results(events)
    assert (result.data["result"], result.data["ok"]) == ("Clock is closed.", True)
    assert views(events) == [None]
    assert said(events) == "Closed Clock."
    assert screen.view_of(thread, db) is None


def test_screen_back_refuses_with_nothing_open_on_clock(
    mail, seeded, model_server, thread, db
):
    started(thread, db)
    model_server.script(
        final(tool_calls=[tool_call("screen", {"action": "back"})]),
        reply("Clock is showing."),
    )
    events = turn(thread, db, "go back")
    [result] = results(events)
    assert (result.data["result"], result.data["ok"]) == (
        "No reminder is open. The list is already showing.",
        False,
    )
    assert views(events) == []


# ---------- the web call ----------


@pytest.fixture
def client(db, monkeypatch):
    """The app, its start-up not run, with no read-ahead."""
    monkeypatch.setattr(engine, "read_ahead", lambda *a, **k: True)
    app = api.create_app(db_path=db, web_dist=db.parent / "none")
    return TestClient(app, base_url=HERE)


def test_start_opens_clock_through_the_web_call(
    seeded, model_server, thread, db, client
):
    url = f"/v0/threads/{thread}/view"
    opened = client.post(url, json={"action": "start", "app": "clock"})
    assert opened.status_code == 200
    view = opened.json()["view"]
    assert (view["app"], view["title"], view["tabs"]) == ("clock", "Clock", [])
    assert view["now"] == "Friday, December 4 at 2:30 PM"
    assert view["rows"] == [
        {"n": 1, "text": "Call mom", "when": "3:00 PM"},
        {"n": 2, "text": "Pick up the parcel", "when": "5:00 PM"},
    ]
    assert client.get(f"/v0/threads/{thread}").json()["view"] == view

    again = client.post(url, json={"action": "start", "app": "clock"})
    assert (again.status_code, again.json()) == (409, {"error": "stale"})
    tab = client.post(url, json={"action": "tab", "tab": "today", "version": 1})
    assert (tab.status_code, tab.json()) == (422, {"error": "tab"})
    closed = client.post(url, json={"action": "close", "version": 1})
    assert (closed.status_code, closed.json()) == (200, {"view": None})
