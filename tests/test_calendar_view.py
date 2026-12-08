"""Calendar as the third app on the framework (`assistant.calendar_view`): `list_events`,
when it is the only list-making tool of its turn and finds an event, shows its list,
tells the model only how many, and code writes the turn's one line; nothing found, or
another list tool in the turn, opens nothing; the rows are read from the view on every
later turn, and taint nothing; `update_event` and `delete_event` take a row's number,
ask with that row marked, and a yes lists the view again as a new version, as an add
does, and code writes the one line saying which event changed, with no id in the result
(the model answers after a no, a failure, or with no list on the screen); one view per
chat with the other apps; the tabs and the user's start; `screen` goes back and closes
Calendar; the web call.

Today is pinned to `TODAY` (a Friday); the events are a store of the test's. The model
is scripted; every test has its own database. Mail, where a test needs it, is the Gmail
double over a mailbox written per test.
"""

import json
import sys
import time
from contextlib import ExitStack

import pytest
from fake_model_server import final, reply, tool_call
from fastapi.testclient import TestClient

from assistant import app_view, calendar_view, mcp, reminders_view
from assistant.agent import engine, screen, security
from assistant.api import app as api
from assistant.context import builder
from assistant.conversations import record
from assistant.conversations import store as conversations
from assistant.mcp import demo, settings
from assistant.mcp.settings import Server
from assistant.tools import registry, store

TODAY = "2026-12-04"  # a Friday
TOMORROW = "2026-12-05"
HERE = "http://127.0.0.1:8000"

# (id, title, start, end, location)
EVENTS = [
    ("1", "Standup", "2026-12-04T09:00", "2026-12-04T09:30", ""),
    ("2", "Lunch with Sam", "2026-12-04T12:30", "2026-12-04T13:30", "Cafe Rio"),
    ("3", "Dentist", "2026-12-05T10:00", "2026-12-05T11:00", "Main St Clinic"),
    ("4", "Team sync", "2026-12-05T14:00", "2026-12-05T14:30", ""),
    ("5", "Book club", "2026-12-08T19:00", "2026-12-08T20:30", "Library"),
    ("6", "Flight home", "2026-12-20T07:00", "2026-12-20T10:00", ""),
]
SHOWN_TOMORROW = (
    "Calendar is now open on the screen, showing 2 events (tomorrow). The user can "
    "see them. Say one short line."
)
TOMORROW_SHOWN = (
    "Calendar is open on the screen. The user is looking at this list (2 events):\n"
    "1. Dentist | 10:00–11:00 AM | Main St Clinic\n"
    "2. Team sync | 2:00–2:30 PM\n"
    "The user can see this list: do not repeat it, say one short line. To change an "
    "event, give its number."
)
TABS = [
    {"id": "today", "label": "Today"},
    {"id": "tomorrow", "label": "Tomorrow"},
    {"id": "week", "label": "This week"},
]
RETIRED_CALENDAR = (
    "[An earlier Calendar list, no longer on the screen. Its numbers no longer apply.]"
)
RETIRED_REMINDERS = (
    "[An earlier Reminders list, no longer on the screen. Its numbers no longer apply.]"
)
NOT_NAMED = (
    "Say which event: its number in the list on the screen (number), or its id "
    "(event_id)."
)


@pytest.fixture(autouse=True)
def calendar(tmp_path, monkeypatch):
    """Today is `TODAY`, and the events are an empty store of the test's."""
    monkeypatch.setenv("ASSISTANT_TODAY", TODAY)
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "assistant.db")
    monkeypatch.setattr(store, "CALENDAR_SEED", tmp_path / "no-seed.json")
    monkeypatch.setattr(store, "_db_ready", False)
    store.ensure_ready()


def add(event_id, title, start, end, location=""):
    with store.connect() as conn:
        conn.execute(
            "INSERT INTO events (id,title,start,end,location,participants) "
            "VALUES (?,?,?,?,?,?)",
            (event_id, title, start, end, location, None),
        )


def stored(event_id):
    with store.connect() as conn:
        return conn.execute(
            "SELECT title,start,end FROM events WHERE id=?", (event_id,)
        ).fetchone()


@pytest.fixture
def seeded():
    for event in EVENTS:
        add(*event)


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


def listed(model_server, thread, db, arguments=None):
    """A first turn that shows tomorrow's events (code writes its answer)."""
    asked = {"date": TOMORROW} if arguments is None else arguments
    model_server.script(final(tool_calls=[tool_call("list_events", asked)]))
    return turn(thread, db, "what's on my calendar tomorrow?")


def last_request(model_server):
    return model_server.chats[-1].json["messages"]


def tool_contents(model_server, name="list_events"):
    return [
        m["content"]
        for m in last_request(model_server)
        if m["role"] == "tool" and m.get("tool_name") == name
    ]


def user_contents(model_server):
    return [m["content"] for m in last_request(model_server) if m["role"] == "user"]


def screen_events(thread, db):
    return [
        e.payload["data"]
        for e in record.entries(thread, db_path=db)
        if e.kind == "note" and e.payload["what"] == builder.SCREEN_EVENT
    ]


def row(n, title, when, where=None):
    return {"n": n, "title": title, "when": when, "where": where}


def list_call(arguments):
    return {
        "role": "assistant",
        "content": "",
        "tool_calls": [{"function": {"name": "list_events", "arguments": arguments}}],
    }


# ---------- a list shown ----------


def test_a_lone_list_shows_the_view_tells_only_how_many_and_code_ends_the_turn(
    seeded, model_server, thread, db
):
    events = listed(model_server, thread, db)

    assert len(model_server.chats) == 1  # the model is not asked for words
    [result] = results(events)
    assert (result.data["result"], result.data["ok"]) == (SHOWN_TOMORROW, True)
    assert "#" not in result.data["result"]
    [view] = views(events)
    assert view == {
        "app": "calendar",
        "version": 1,
        "title": "Tomorrow",
        "as_of": view["as_of"],
        "filter": {"tab": "tomorrow", "search": None},
        "tabs": TABS,
        "rows": [
            row(1, "Dentist", "10:00–11:00 AM", "Main St Clinic"),
            row(2, "Team sync", "2:00–2:30 PM"),
        ],
        "total": 2,
        "more": False,
        "window": {"first": 1, "last": 2},
        "open": None,
        "asking": None,
    }
    assert said(events) == "You have 2 events tomorrow."
    [done] = [e for e in events if e.kind == "done"]
    assert done.text == "You have 2 events tomorrow." and "stopped" not in done.data
    kept = screen.view_of(thread, db)
    assert isinstance(kept, calendar_view.View)
    assert [r.event_id for r in kept.rows] == ["3", "4"]
    # the user's own calendar: nothing fenced, nothing counted as a stranger's
    assert kept.fence is None
    assert result.data["untrusted"] is False
    assert engine._read_by([], record.entries(thread, db_path=db)) == []


@pytest.mark.parametrize(
    ("arguments", "answer", "title", "tab"),
    [
        ({"date": TODAY}, "You have 2 events today.", "Today", "today"),
        (
            {"date": TODAY, "until": "2026-12-10"},
            "You have 5 events this week.",
            "This week",
            "week",
        ),
        (
            {"date": "2026-12-08"},
            "You have 1 event on Tuesday, December 8.",
            "On Tuesday, December 8",
            None,
        ),
        (
            {"date": TODAY, "until": TOMORROW},
            "You have 4 events from Friday, December 4 to Saturday, December 5.",
            "From Friday, December 4 to Saturday, December 5",
            None,
        ),
    ],
)
def test_the_coded_line_and_the_tab_follow_what_was_asked(
    seeded, model_server, thread, db, arguments, answer, title, tab
):
    events = listed(model_server, thread, db, arguments)

    [view] = views(events)
    assert (view["title"], view["filter"]["tab"]) == (title, tab)
    assert said(events) == answer


def test_one_event_is_said_in_the_singular(seeded, model_server, thread, db):
    events = listed(model_server, thread, db, {"date": "2026-12-08"})
    [result] = results(events)
    assert result.data["result"] == (
        "Calendar is now open on the screen, showing 1 event (on Tuesday, December 8). "
        "The user can see them. Say one short line."
    )


def test_a_cut_list_says_how_many_matched_everywhere_it_is_said(
    model_server, thread, db
):
    for i in range(28):
        day = f"2026-12-{4 + i % 7:02d}"
        add(
            str(i + 1),
            f"Meeting {i + 1:02d}",
            f"{day}T{8 + i // 7:02d}:00",
            f"{day}T{8 + i // 7:02d}:30",
        )
    events = listed(model_server, thread, db, {"date": TODAY, "until": "2026-12-10"})

    [result] = results(events)
    assert result.data["result"] == (
        "Calendar is now open on the screen, showing the first 25 of 28 events (this "
        "week). The user can see them. Say one short line."
    )
    assert said(events) == "You have 28 events this week. Showing the first 25."
    [view] = views(events)
    assert (len(view["rows"]), view["total"], view["more"]) == (25, 28, True)

    model_server.script(reply("Ok."))
    turn(thread, db, "thanks")
    [shown] = tool_contents(model_server)
    assert shown.startswith(
        "Calendar is open on the screen. The user is looking at a list of 25 events. "
        "Rows 1 to 8 are on their screen now:\n1. Meeting 01 | "
    )

    # a change lists it again, the count with it
    model_server.script(final(tool_calls=[tool_call("delete_event", {"number": 1})]))
    events = turn(thread, db, "cancel the first")
    after = answered(model_server, thread, db, events, True)
    [view] = views(after)
    assert (len(view["rows"]), view["total"]) == (25, 27)


def test_a_list_of_several_days_names_each_events_day(seeded, model_server, thread, db):
    events = listed(model_server, thread, db, {"date": TODAY, "until": "2026-12-10"})
    [view] = views(events)
    assert [r["when"] for r in view["rows"]] == [
        "Friday, December 4, 9:00–9:30 AM",
        "Friday, December 4, 12:30–1:30 PM",
        "Saturday, December 5, 10:00–11:00 AM",
        "Saturday, December 5, 2:00–2:30 PM",
        "Tuesday, December 8, 7:00–8:30 PM",
    ]


def test_an_event_past_midnight_names_its_days_in_a_list_of_one_day(
    model_server, thread, db
):
    add("9", "Night shift", "2026-12-05T22:00", "2026-12-06T02:00")
    events = listed(model_server, thread, db)
    [view] = views(events)
    assert view["rows"] == [
        row(
            1,
            "Night shift",
            "Saturday, December 5 at 10:00 PM – Sunday, December 6 at 2:00 AM",
        )
    ]


def test_nothing_found_opens_nothing_and_the_model_answers(model_server, thread, db):
    model_server.script(
        final(tool_calls=[tool_call("list_events", {"date": TOMORROW})]),
        reply("Nothing tomorrow."),
    )
    events = turn(thread, db, "what's on my calendar tomorrow?")

    assert views(events) == []
    [result] = results(events)
    assert result.data["result"] == "No events on 2026-12-05 (Saturday)."
    assert said(events) == "Nothing tomorrow."  # the model's words
    assert screen.view_of(thread, db) is None

    # on a later turn its result is what it said, not a retired list
    model_server.script(reply("Ok."))
    turn(thread, db, "thanks")
    assert tool_contents(model_server) == ["No events on 2026-12-05 (Saturday)."]


def test_another_list_tool_in_the_turn_opens_nothing(seeded, model_server, thread, db):
    model_server.script(
        final(
            tool_calls=[
                tool_call("list_events", {"date": TOMORROW}),
                tool_call("list_reminders", {"date": TOMORROW}),
            ]
        ),
        reply("Two events and no reminders."),
    )
    events = turn(thread, db, "what is on tomorrow?")

    assert views(events) == []
    listing = next(e for e in results(events) if e.text == "list_events")
    assert "#3 · 10:00–11:00 · Dentist" in listing.data["result"]  # today's words
    assert "open on the screen" not in listing.data["result"]
    assert said(events) == "Two events and no reminders."
    assert screen.view_of(thread, db) is None


# ---------- changing an event by its number ----------


def asked_to(model_server, thread, db, name, arguments, text, marked=True):
    """The turn that asks first; `marked`: a row of the view is the one asked about."""
    model_server.script(final(tool_calls=[tool_call(name, arguments)]))
    events = turn(thread, db, text)
    assert events[-1].kind == "approval_request"
    assert (events[-2].kind == "view") is marked
    return events


def answered(model_server, thread, db, events, yes, words=None):
    """The user's decision on the question `events` ended with; `words`: the model's
    answer after it, None when code writes the turn's answer (no model call)."""
    calls = len(model_server.chats)
    if words is not None:
        model_server.script(reply(words))
    after = list(
        engine.resolve_approval(thread, events[-1].data["request_id"], yes, db_path=db)
    )
    assert len(model_server.chats) == calls + (words is not None)
    return after


def last_reply(thread, db):
    """The text of the thread's newest reply with text in the record: what the model
    reads."""
    entries = record.entries(thread, db_path=db)
    return [
        e.payload["text"]
        for e in entries
        if e.kind == "assistant" and e.payload["text"]
    ][-1]


def fact_line(events):
    """After a yes that ended the turn with no model call: the change's fact line,
    which the model reads as the turn's reply and ``done`` carries to be spoken. The
    person is shown only an acknowledgement, never the line."""
    [done] = [e for e in events if e.kind == "done"]
    assert said(events) in engine.ACKNOWLEDGEMENTS
    assert done.text == said(events) and "stopped" not in done.data
    assert done.data["spoken"] not in said(events)
    return done.data["spoken"]


# The request the model reads when the user, with tomorrow's list on the screen, asks
# to move the second event: the list the model made is read from the view.
MOVE_REQUEST_TAIL = [
    {"role": "user", "content": "what's on my calendar tomorrow?"},
    list_call({"date": TOMORROW}),
    {"role": "tool", "tool_name": "list_events", "content": TOMORROW_SHOWN},
    {"role": "assistant", "content": "You have 2 events tomorrow."},
    {"role": "user", "content": "move the second one to 3pm"},
]


def test_move_the_second_one_reads_the_rows_asks_with_it_marked_and_code_says_it(
    seeded, model_server, thread, db
):
    listed(model_server, thread, db)
    events = asked_to(
        model_server,
        thread,
        db,
        "update_event",
        {"number": 2, "time": "15:00"},
        "move the second one to 3pm",
    )
    assert last_request(model_server)[-5:] == MOVE_REQUEST_TAIL
    [asking] = views(events)
    assert (asking["version"], asking["asking"]) == (1, 2)
    decision = json.dumps(events[-1].data["decision"])
    assert "Team sync" in decision and "Saturday, December 5, 3:00\\u20133:30 PM" in (
        decision
    )

    after = answered(model_server, thread, db, events, True)
    [view] = views(after)
    assert (view["version"], view["asking"]) == (2, None)
    assert view["rows"] == [
        row(1, "Dentist", "10:00–11:00 AM", "Main St Clinic"),
        row(2, "Team sync", "3:00–3:30 PM"),
    ]
    assert tuple(stored("4")) == ("Team sync", "2026-12-05T15:00", "2026-12-05T15:30")
    [result] = results(after)
    # no id the model could take for a row's number
    assert (result.data["result"], result.data["ok"]) == (
        'Changed "Team sync" (time 14:00 → 15:00).',
        True,
    )
    # code says which event changed, as the question named it: no model call
    assert fact_line(after) == (
        'Changed: "Team sync", now Saturday, December 5, 3:00–3:30 PM.'
    )

    # the list as it is now is the newest result, directly before the next message
    model_server.script(reply("Ok."))
    turn(thread, db, "thanks")
    sent = last_request(model_server)
    assert sent[-3:] == [
        list_call({"date": TOMORROW}),
        {
            "role": "tool",
            "tool_name": "list_events",
            "content": "Calendar is open on the screen. The user is looking at this "
            "list (2 events):\n1. Dentist | 10:00–11:00 AM | Main St Clinic\n2. Team "
            "sync | 3:00–3:30 PM\nThe user can see this list: do not repeat it, say "
            "one short line. To change an event, give its number.",
        },
        {"role": "user", "content": "thanks"},
    ]
    assert tool_contents(model_server)[0] == RETIRED_CALENDAR
    assert not any("#" in m["content"] for m in sent if m["role"] == "tool")


def test_delete_by_number_asks_with_the_row_marked_and_a_yes_lists_it_again(
    seeded, model_server, thread, db
):
    listed(model_server, thread, db)
    events = asked_to(
        model_server, thread, db, "delete_event", {"number": 1}, "cancel the first one"
    )
    assert views(events)[-1]["asking"] == 1
    assert "Dentist" in json.dumps(events[-1].data["decision"])

    after = answered(model_server, thread, db, events, True)
    [view] = views(after)
    assert view["version"] == 2
    assert [r["title"] for r in view["rows"]] == ["Team sync"]
    assert stored("3") is None
    [result] = results(after)
    assert result.data["result"] == 'Deleted "Dentist".'
    assert fact_line(after) == 'Deleted: "Dentist".'

    # the list renumbered: the next number names the row as it is now
    events = asked_to(
        model_server, thread, db, "delete_event", {"number": 1}, "and that one"
    )
    assert "Team sync" in json.dumps(events[-1].data["decision"])
    after = answered(model_server, thread, db, events, True)
    assert fact_line(after) == 'Deleted: "Team sync".'
    assert views(after)[-1]["rows"] == []

    # an empty list says so, at the newest point
    model_server.script(reply("Your day is clear."))
    turn(thread, db, "anything left?")
    assert tool_contents(model_server) == [
        RETIRED_CALENDAR,
        RETIRED_CALENDAR,
        "Calendar is open on the screen. Its list (tomorrow) is empty.",
    ]


def test_an_add_lists_the_open_view_again_and_code_says_it(
    seeded, model_server, thread, db
):
    listed(model_server, thread, db)
    events = asked_to(
        model_server,
        thread,
        db,
        "add_event",
        {"title": "Brunch", "date": TOMORROW, "time": "12:00"},
        "add brunch at noon tomorrow",
        marked=False,
    )
    after = answered(model_server, thread, db, events, True)
    [view] = views(after)
    assert view["version"] == 2
    assert [r["title"] for r in view["rows"]] == ["Dentist", "Brunch", "Team sync"]
    [result] = results(after)
    assert result.data["result"] == (
        'Added "Brunch" on 2026-12-05 (Saturday) 12:00–13:00.'
    )
    assert fact_line(after) == 'Added: "Brunch", Saturday, December 5, 12:00–1:00 PM.'


def test_an_invite_lists_the_open_view_again_and_code_says_it(
    seeded, model_server, thread, db, monkeypatch
):
    monkeypatch.setattr(
        security, "known_contacts", lambda: frozenset({"pal@known.com"})
    )
    listed(model_server, thread, db)
    events = asked_to(
        model_server,
        thread,
        db,
        "create_calendar_event",
        {
            "title": "Sync",
            "date": TOMORROW,
            "time": "16:00",
            "duration_min": 30,
            "participants": "pal@known.com",
        },
        "set up a sync with my pal at 4",
        marked=False,
    )
    after = answered(model_server, thread, db, events, True)
    assert [r["title"] for r in views(after)[0]["rows"]] == [
        "Dentist",
        "Team sync",
        "Sync",
    ]
    [result] = results(after)
    assert result.data["result"] == (
        'Created "Sync" on 2026-12-05 (Saturday) 16:00–16:30 with pal@known.com.'
    )
    assert fact_line(after) == 'Added: "Sync", Saturday, December 5, 4:00–4:30 PM.'


def test_a_no_clears_the_asked_row_changes_nothing_and_the_model_answers(
    seeded, model_server, thread, db
):
    listed(model_server, thread, db)
    events = asked_to(
        model_server, thread, db, "delete_event", {"number": 2}, "cancel the second"
    )
    after = answered(model_server, thread, db, events, False, "Left it.")
    assert views(after)[-1]["asking"] is None
    assert views(after)[-1]["version"] == 1  # nothing changed: no new list
    assert stored("4") is not None
    assert said(after) == "Left it."


def test_a_change_that_fails_after_the_yes_is_answered_by_the_model(
    seeded, model_server, thread, db
):
    listed(model_server, thread, db)
    events = asked_to(
        model_server,
        thread,
        db,
        "update_event",
        {"number": 2, "time": "15:00"},
        "move the second one to 3pm",
    )
    with store.connect() as conn:  # gone before the yes
        conn.execute("DELETE FROM events WHERE id='4'")
    after = answered(model_server, thread, db, events, True, "It is gone already.")

    [result] = results(after)
    assert (result.data["result"], result.data["ok"]) == (
        '"Team sync" is no longer on the list.',
        False,
    )
    assert said(after) == "It is gone already."


# ---------- the numbers of one reply ----------


def asked_about(events):
    """The event the question `events` ended with is about."""
    [value] = [
        row["value"]
        for row in events[-1].data["decision"]["rows"]
        if row["label"] == "Event"
    ]
    return value


@pytest.mark.parametrize(
    ("first", "second"), [(True, True), (True, False), (False, True)]
)
def test_two_numbers_in_one_reply_name_the_events_the_model_saw(
    seeded, model_server, thread, db, first, second
):
    add("7", "Gym", "2026-12-05T18:00", "2026-12-05T19:00")
    listed(model_server, thread, db)  # 1. Dentist, 2. Team sync, 3. Gym
    model_server.script(
        final(
            tool_calls=[
                tool_call("delete_event", {"number": 1}),
                tool_call("delete_event", {"number": 2}),
            ]
        )
    )
    events = turn(thread, db, "cancel the first two")
    assert asked_about(events) == "Dentist"

    events = answered(model_server, thread, db, events, first)
    # the list on the screen may be renumbered since: 2 is still "Team sync", marked
    # where it is now
    assert events[-1].kind == "approval_request"
    assert asked_about(events) == "Team sync"
    assert views(events)[-1]["asking"] == (1 if first else 2)

    both = first and second
    after = answered(model_server, thread, db, events, second, None if both else "Ok.")
    assert (stored("3") is None) is first
    assert (stored("4") is None) is second
    assert stored("7") is not None
    if both:  # one line per change, in the order asked, for the model only
        line = 'Deleted: "Dentist". Deleted: "Team sync".'
        assert fact_line(after) == line == last_reply(thread, db)
    else:  # one was declined: the model has something to say
        assert said(after) == "Ok."


def test_an_event_a_number_named_that_is_gone_by_its_turn_is_refused_by_its_title(
    seeded, model_server, thread, db
):
    listed(model_server, thread, db)
    model_server.script(
        final(
            tool_calls=[
                tool_call("delete_event", {"number": 2}),
                tool_call("update_event", {"number": 2, "time": "16:00"}),
            ]
        )
    )
    events = turn(thread, db, "cancel the second, and move it to four")
    after = answered(model_server, thread, db, events, True, "It is cancelled.")

    assert [r.data["result"] for r in results(after)] == [
        'Deleted "Team sync".',
        '"Team sync" is no longer on the list.',
    ]
    assert not [e for e in after if e.kind == "approval_request"]
    assert tuple(stored("3")) == ("Dentist", "2026-12-05T10:00", "2026-12-05T11:00")
    assert said(after) == "It is cancelled."


def test_without_a_calendar_list_the_card_is_the_confirmation_and_reads_the_id(
    seeded, model_server, thread, db
):
    events = asked_to(
        model_server,
        thread,
        db,
        "update_event",
        {"event_id": 4, "time": "16:00"},
        "move the team sync to four",
        marked=False,
    )
    after = answered(model_server, thread, db, events, True)

    [result] = results(after)
    assert result.data["result"].startswith("Event #4 changed (time 14:00 → 16:00).")
    # the line made of the question's facts is the model's; the person sees the word
    assert fact_line(after) == last_reply(thread, db)
    assert "Team sync" in last_reply(thread, db)
    assert said(after) == "Done."


def test_naming_by_id_still_works_and_marks_its_row_when_it_is_on_the_screen(
    seeded, model_server, thread, db
):
    listed(model_server, thread, db)
    events = asked_to(
        model_server,
        thread,
        db,
        "update_event",
        {"event_id": 4, "time": "16:00"},
        "move the team sync to four",
    )
    assert views(events)[-1]["asking"] == 2

    after = answered(model_server, thread, db, events, True)
    assert views(after)[-1]["rows"][1] == row(2, "Team sync", "4:00–4:30 PM")
    assert fact_line(after) == (
        'Changed: "Team sync", now Saturday, December 5, 4:00–4:30 PM.'
    )


def test_the_line_quotes_the_title_plainly(model_server, thread, db):
    title = 'Say "happy birthday" to ' + "Grandma " * 12
    add("1", title, "2026-12-05T09:00", "2026-12-05T10:00")
    listed(model_server, thread, db)
    events = asked_to(
        model_server, thread, db, "delete_event", {"number": 1}, "drop it"
    )
    after = answered(model_server, thread, db, events, True)

    plain = " ".join(title.replace('"', "").split())[:80].rstrip()
    assert len(plain) == 80
    assert fact_line(after) == f'Deleted: "{plain}".'
    assert results(after)[0].data["result"] == f'Deleted "{plain}".'


@pytest.mark.parametrize(
    ("name", "arguments", "refused"),
    [
        (
            "update_event",
            {"number": 7, "time": "15:00"},
            "There is no event 7. The list on the screen has 2 events.",
        ),
        (
            "delete_event",
            {"number": 0},
            "There is no event 0. The list on the screen has 2 events.",
        ),
        ("delete_event", {"number": "two"}, "number is a whole number, such as 2."),
        ("delete_event", {}, NOT_NAMED),
        ("update_event", {"time": "15:00"}, NOT_NAMED),
    ],
)
def test_a_number_not_on_the_screen_is_refused_before_anything_is_asked(
    seeded, model_server, thread, db, name, arguments, refused
):
    listed(model_server, thread, db)
    model_server.script(
        final(tool_calls=[tool_call(name, arguments)]), reply("There is no such one.")
    )
    events = turn(thread, db, "change that one")

    [result] = results(events)
    assert (result.data["result"], result.data["ok"]) == (refused, False)
    assert not [e for e in events if e.kind == "approval_request"]
    assert views(events) == []


def test_without_a_calendar_list_a_number_names_nothing(seeded):
    refused = "There is no event 1. There is no list of events on the screen."
    assert registry.check("update_event", {"number": 1, "time": "15:00"}) == refused
    with app_view.held(app_view.Screen(None)):
        assert registry.check("delete_event", {"number": 1}) == refused


# ---------- one view per chat ----------


def test_a_list_of_one_app_replaces_the_others_view_and_retires_its_list(
    seeded, model_server, thread, db
):
    with store.connect() as conn:
        conn.execute(
            "INSERT INTO reminders (text,date,time) VALUES ('Pay rent', ?, '09:00')",
            (TOMORROW,),
        )
    model_server.script(
        final(tool_calls=[tool_call("list_reminders", {"date": TOMORROW})])
    )
    reminded = turn(thread, db, "what are my reminders tomorrow?")
    assert views(reminded)[0]["app"] == "reminders"

    events = listed(model_server, thread, db)
    [view] = views(events)
    assert (view["app"], view["version"]) == ("calendar", 2)
    assert said(events) == "You have 2 events tomorrow."

    model_server.script(reply("Ok."))
    turn(thread, db, "thanks")
    assert tool_contents(model_server, "list_reminders") == [RETIRED_REMINDERS]
    assert tool_contents(model_server) == [TOMORROW_SHOWN]

    # Reminders' numbers name nothing while Calendar is open
    model_server.script(
        final(tool_calls=[tool_call("delete_reminder", {"number": 1})]), reply("No.")
    )
    [refused] = results(turn(thread, db, "delete the first reminder"))
    assert refused.data["result"] == (
        "There is no reminder 1. There is no list of reminders on the screen."
    )

    # the user opens Reminders: it replaces Calendar, whose list is retired, and
    # Calendar's numbers name nothing
    started = screen.screen_click(thread, "start", "reminders", None, db_path=db)
    assert isinstance(started, reminders_view.View) and started.version == 3
    model_server.script(
        final(tool_calls=[tool_call("delete_event", {"number": 1})]), reply("No.")
    )
    [refused] = results(turn(thread, db, "cancel the first one"))
    assert refused.data["result"] == (
        "There is no event 1. There is no list of events on the screen."
    )
    assert tool_contents(model_server) == [RETIRED_CALENDAR]


# ---------- the user's clicks ----------


def test_the_user_opens_calendar_and_switches_tab_and_the_model_is_told(
    seeded, model_server, thread, db
):
    started = screen.screen_click(thread, "start", "calendar", None, db_path=db)
    assert isinstance(started, calendar_view.View)
    assert (started.version, started.title, started.tab) == (1, "Today", "today")
    assert [r.title for r in started.rows] == ["Standup", "Lunch with Sam"]

    tomorrow = screen.screen_click(thread, "tab", "tomorrow", 1, db_path=db)
    assert (tomorrow.version, tomorrow.title) == (2, "Tomorrow")
    assert screen_events(thread, db) == [
        {"event": "start"},
        {"event": "tab", "tab": "tomorrow", "label": "Tomorrow"},
    ]

    model_server.script(reply("Ok."))
    turn(thread, db, "and tomorrow?")
    # each list the user asked for is a list_events result of the screen's: the
    # newest one's rows are read in its place, the earlier one is retired
    assert tool_contents(model_server) == [RETIRED_CALENDAR, TOMORROW_SHOWN]
    assert user_contents(model_server)[-1] == (
        "[On the screen: the user switched the list to Tomorrow.]\nand tomorrow?"
    )


def test_the_user_opens_calendar_on_an_empty_day(model_server, thread, db):
    started = screen.screen_click(thread, "start", "calendar", None, db_path=db)
    assert (started.version, started.rows) == (1, ())

    model_server.script(reply("Nothing today."))
    turn(thread, db, "anything?")
    assert tool_contents(model_server) == [
        "Calendar is open on the screen. Its list (today) is empty."
    ]
    assert user_contents(model_server)[-1] == (
        "[On the screen: the user opened Calendar.]\nanything?"
    )


@pytest.mark.parametrize(
    ("action", "value", "version", "refused"),
    [
        ("tab", "today", 9, "stale"),
        ("open", 1, 1, "action"),
        ("done", 1, 1, "action"),
        ("search", "dentist", 1, "action"),
        ("tab", "unread", 1, "tab"),
    ],
)
def test_a_click_calendar_does_not_do_is_refused(
    seeded, model_server, thread, db, action, value, version, refused
):
    listed(model_server, thread, db)
    assert screen.screen_click(thread, action, value, version, db_path=db) == refused
    assert screen_events(thread, db) == []
    assert screen.screen_click(thread, "start", "calendar", None, db_path=db) == (
        "stale"
    )


# ---------- screen ----------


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


def test_screen_closes_calendar_and_code_ends_the_turn(
    mail, seeded, model_server, thread, db
):
    listed(model_server, thread, db)
    model_server.script(final(tool_calls=[tool_call("screen", {"action": "close"})]))
    events = turn(thread, db, "close it")

    [result] = results(events)
    assert (result.data["result"], result.data["ok"]) == ("Calendar is closed.", True)
    assert views(events) == [None]
    assert said(events) == "Closed Calendar."
    assert screen.view_of(thread, db) is None

    model_server.script(reply("Ok."))
    turn(thread, db, "thanks")
    assert tool_contents(model_server) == [RETIRED_CALENDAR]


def test_screen_back_refuses_with_no_event_open(mail, seeded, model_server, thread, db):
    listed(model_server, thread, db)
    model_server.script(
        final(tool_calls=[tool_call("screen", {"action": "back"})]),
        reply("The list is already showing."),
    )
    events = turn(thread, db, "go back")

    [result] = results(events)
    assert (result.data["result"], result.data["ok"]) == (
        "No event is open. The list is already showing.",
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


def test_start_opens_calendar_and_its_clicks_answer_with_their_codes(
    seeded, model_server, thread, db, client
):
    url = f"/v0/threads/{thread}/view"
    started = client.post(url, json={"action": "start", "app": "calendar"})
    assert started.status_code == 200
    view = started.json()["view"]
    assert view == {
        "app": "calendar",
        "version": 1,
        "title": "Today",
        "as_of": "2026-12-04T00:00:00Z",
        "filter": {"tab": "today", "search": None},
        "tabs": TABS,
        "rows": [
            row(1, "Standup", "9:00–9:30 AM"),
            row(2, "Lunch with Sam", "12:30–1:30 PM", "Cafe Rio"),
        ],
        "total": 2,
        "more": False,
        "window": {"first": 1, "last": 2},
        "open": None,
        "asking": None,
    }
    assert client.get(f"/v0/threads/{thread}").json()["view"] == view

    for click, error in [
        ({"action": "open", "row": 1, "version": 1}, "click"),
        ({"action": "tab", "tab": "later", "version": 1}, "tab"),
        ({"action": "done", "row": 1, "version": 1}, "click"),
    ]:
        refused = client.post(url, json=click)
        assert (refused.status_code, refused.json()) == (422, {"error": error}), click

    week = client.post(url, json={"action": "tab", "tab": "week", "version": 1})
    assert week.status_code == 200
    assert week.json()["view"]["filter"] == {"tab": "week", "search": None}
    assert len(week.json()["view"]["rows"]) == 5
    closed = client.post(url, json={"action": "close", "version": 2})
    assert (closed.status_code, closed.json()) == (200, {"view": None})


# ---------- a list to see, or a question about it ----------

# What the model reads after listing tomorrow for "who is in my client presentation
# tomorrow?": the rows numbered as on the screen, with who is invited and the note, and
# no ids; then the sentence asking for an answer.
PRESENTATION_DETAILS = (
    "Calendar is now open on the screen, showing 3 events (tomorrow):\n"
    "1. Dentist | 10:00–11:00 AM | Main St Clinic\n"
    "2. Team sync | 2:00–2:30 PM\n"
    "3. Client presentation | 3:00–4:00 PM | Room 4\n"
    "   with: Ana Ruiz, Ben Okafor\n"
    "   note: Bring the Q4 numbers\n"
    "The user can see this list on the screen. Answer their question in one or two "
    "sentences. Do not read the list out."
)


@pytest.fixture
def question(monkeypatch):
    """The small call says the person asked something about the list; the messages
    it read are kept, in order."""
    read = []

    def asked(message, **_):
        read.append(message)
        return "question"

    monkeypatch.setattr(screen, "show_or_question", asked)
    return read


def presentation():
    add("8", "Client presentation", "2026-12-05T15:00", "2026-12-05T16:00", "Room 4")
    with store.connect() as conn:
        conn.execute(
            "UPDATE events SET participants=?, description=? WHERE id='8'",
            ("Ana Ruiz, Ben Okafor", "Bring the Q4 numbers"),
        )


def test_a_list_only_to_see_is_shown_and_code_ends_the_turn(
    seeded, model_server, thread, db, monkeypatch
):
    read = []
    monkeypatch.setattr(
        screen, "show_or_question", lambda message, **_: read.append(message) or "show"
    )
    events = listed(model_server, thread, db)

    assert read == ["what's on my calendar tomorrow?"]
    assert said(events) == "You have 2 events tomorrow."
    assert len(model_server.chats) == 1


def test_a_question_about_the_list_opens_it_and_the_model_answers_from_its_details(
    seeded, model_server, thread, db, question
):
    presentation()
    model_server.script(
        final(tool_calls=[tool_call("list_events", {"date": TOMORROW})]),
        reply("Ana Ruiz and Ben Okafor."),
    )
    events = turn(thread, db, "who is in my client presentation tomorrow?")

    assert question == ["who is in my client presentation tomorrow?"]
    [view] = views(events)  # the app opens all the same
    assert [r["title"] for r in view["rows"]] == [
        "Dentist",
        "Team sync",
        "Client presentation",
    ]
    assert screen.view_of(thread, db).rows[2].title == "Client presentation"
    assert said(events) == "Ana Ruiz and Ben Okafor."  # the model's words
    assert tool_contents(model_server) == [PRESENTATION_DETAILS]
    assert "#" not in PRESENTATION_DETAILS  # no ids

    # from the next turn on the rows are shown from the view (no details), as for any
    # list
    model_server.script(reply("Ok."))
    turn(thread, db, "thanks")
    assert tool_contents(model_server) == [
        (
            "Calendar is open on the screen. The user is looking at this list "
            "(3 events):\n"
            "1. Dentist | 10:00–11:00 AM | Main St Clinic\n"
            "2. Team sync | 2:00–2:30 PM\n"
            "3. Client presentation | 3:00–4:00 PM | Room 4\n"
            "The user can see this list: do not repeat it, say one short line. To "
            "change an event, give its number."
        )
    ]


def test_a_list_that_finds_nothing_or_two_lists_ask_nothing(
    seeded, model_server, thread, db, question
):
    model_server.script(
        final(tool_calls=[tool_call("list_events", {"date": "2026-12-10"})]),
        reply("Nothing that day."),
    )
    turn(thread, db, "anything on the 10th?")
    model_server.script(
        final(
            tool_calls=[
                tool_call("list_events", {"date": TOMORROW}),
                tool_call("list_reminders", {"date": TOMORROW}),
            ]
        ),
        reply("Two events and no reminders."),
    )
    turn(thread, db, "what about tomorrow?")
    assert question == []


# ---------- more rows as the user scrolls ----------


def test_more_events_come_in_calendar_order_numbered_on(model_server, thread, db):
    for i in range(30):
        day = f"2026-12-{4 + i % 7:02d}"
        hour = f"{8 + i // 7:02d}"
        add(str(i + 1), f"Meeting {i + 1:02d}", f"{day}T{hour}:00", f"{day}T{hour}:30")
    listed(model_server, thread, db, {"date": TODAY, "until": "2026-12-10"})
    first = screen.view_of(thread, db)
    assert (len(first.rows), first.total, first.more) == (25, 30, True)

    grown = screen.screen_click(thread, "more", None, 1, db_path=db)
    assert (grown.version, len(grown.rows), grown.more) == (2, 30, False)
    assert grown.rows[:25] == first.rows
    assert [row.n for row in grown.rows] == list(range(1, 31))
    # the same order as one list of all of them
    whole = calendar_view._rows(calendar_view._asked(TODAY, "2026-12-10"), most=30)[0]
    assert [row.event_id for row in grown.rows] == [row.event_id for row in whole]
    assert screen.screen_click(thread, "more", None, 2, db_path=db) == grown
