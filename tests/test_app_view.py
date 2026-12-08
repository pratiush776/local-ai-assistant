"""The one app framework (`assistant.app_view`) with Reminders as its second app
(`assistant.reminders_view`): a chat has at most one view, and a list one app shows
replaces another app's, whose list is then retired by name; `list_reminders`, when it
is the only list-making tool of its turn and finds a reminder, shows its list, tells
the model only how many, and code writes the turn's one line; nothing found, or
another list tool in the turn, opens nothing; the rows are read from the view on every
later turn, and taint nothing; `update_reminder` and `delete_reminder` take a row's
number, ask with that row marked, and a yes lists the view again as a new version, as
an add does, and code writes the one line saying which reminder changed, with no id in
the result (the model answers after a no, a failure, or with no list on the screen);
the user's done and undone clicks mark the reminder at once and are one
line for the model; the tabs; `screen` goes back and closes Reminders; the web call's
`start` names its app.

Today is pinned to `TODAY` (a Friday); the reminders are a store of the test's. The
model is scripted; every test has its own database. Mail, where a test needs it, is the
Gmail double over a mailbox written per test.
"""

import json
import sys
import time
from contextlib import ExitStack
from dataclasses import replace

import httpx
import pytest
from fake_model_server import final, reply, tool_call
from fastapi.testclient import TestClient

from assistant import app_view, mail_view, mcp, reminders_view
from assistant.agent import engine, screen, security

# The small call itself, as the engine has it before the suite's fake takes its place.
from assistant.agent.screen import show_or_question as asked_show_or_question
from assistant.api import app as api
from assistant.context import builder
from assistant.conversations import record
from assistant.conversations import store as conversations
from assistant.mcp import demo, settings
from assistant.mcp.settings import Server
from assistant.tools import registry, store
from assistant.tools.tool import ToolResult

TODAY = "2026-12-04"  # a Friday
HERE = "http://127.0.0.1:8000"

# (text, day, time, done)
REMINDERS = [
    ("Call the bank", "2026-12-02", None, False),  # overdue
    ("Pay rent", "2026-12-04", "09:00", False),
    ("Pick up the parcel", "2026-12-04", "17:00", False),
    ("Dentist", "2026-12-08", None, False),  # this week
    ("Renew the passport", "2027-01-15", None, False),  # later
    ("Buy milk", "2026-12-03", None, True),  # done
]
SHOWN_TODAY = (
    "Reminders is now open on the screen, showing 3 reminders (due today or "
    "overdue). The user can see them. Say one short line."
)
TODAY_ROWS = (
    "1. Call the bank | Wednesday, December 2 | overdue\n"
    "2. Pay rent | Friday, December 4 at 9:00 AM\n"
    "3. Pick up the parcel | Friday, December 4 at 5:00 PM"
)
TODAY_SHOWN = (
    "Reminders is open on the screen. The user is looking at this list (3 "
    f"reminders):\n{TODAY_ROWS}\nThe user can see this list: do not repeat it, say "
    "one short line. To change a reminder, give its number."
)
TABS = [
    {"id": "today", "label": "Today"},
    {"id": "week", "label": "This week"},
    {"id": "later", "label": "Later"},
    {"id": "done", "label": "Done"},
]
RETIRED_REMINDERS = (
    "[An earlier Reminders list, no longer on the screen. Its numbers no longer apply.]"
)


@pytest.fixture(autouse=True)
def reminders(tmp_path, monkeypatch):
    """Today is `TODAY`, and the reminders are an empty store of the test's."""
    monkeypatch.setenv("ASSISTANT_TODAY", TODAY)
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "assistant.db")
    monkeypatch.setattr(store, "CALENDAR_SEED", tmp_path / "no-seed.json")
    monkeypatch.setattr(store, "_db_ready", False)
    store.ensure_ready()


def add(text, day, at=None, done=False) -> int:
    with store.connect() as conn:
        return conn.execute(
            "INSERT INTO reminders (text,date,time,done) VALUES (?,?,?,?)",
            (text, day, at, int(done)),
        ).lastrowid


def stored(reminder_id):
    with store.connect() as conn:
        return conn.execute(
            "SELECT text,date,time,done FROM reminders WHERE id=?", (reminder_id,)
        ).fetchone()


@pytest.fixture
def seeded():
    """`REMINDERS`, stored: their ids by text."""
    return {text: add(text, day, at, done) for text, day, at, done in REMINDERS}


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
    """A first turn that shows today's reminders (code writes its answer)."""
    asked = {"date": TODAY} if arguments is None else arguments
    model_server.script(final(tool_calls=[tool_call("list_reminders", asked)]))
    return turn(thread, db, "what are my reminders today?")


def last_request(model_server):
    return model_server.chats[-1].json["messages"]


def tool_contents(model_server, name="list_reminders"):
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


def row(n, text, when, done=False, overdue=False):
    return {"n": n, "text": text, "when": when, "done": done, "overdue": overdue}


# ---------- a list shown ----------


def test_a_lone_list_shows_the_view_tells_only_how_many_and_code_ends_the_turn(
    seeded, model_server, thread, db
):
    events = listed(model_server, thread, db)

    assert len(model_server.chats) == 1  # the model is not asked for words
    [result] = results(events)
    assert (result.data["result"], result.data["ok"]) == (SHOWN_TODAY, True)
    [view] = views(events)
    assert view == {
        "app": "reminders",
        "version": 1,
        "title": "Today",
        "as_of": view["as_of"],
        "filter": {"tab": "today", "search": None},
        "tabs": TABS,
        "rows": [
            row(1, "Call the bank", "Wednesday, December 2", overdue=True),
            row(2, "Pay rent", "Friday, December 4 at 9:00 AM"),
            row(3, "Pick up the parcel", "Friday, December 4 at 5:00 PM"),
        ],
        "total": 3,
        "more": False,
        "window": {"first": 1, "last": 3},
        "open": None,
        "asking": None,
    }
    assert said(events) == "You have 3 reminders today."
    [done] = [e for e in events if e.kind == "done"]
    assert done.text == "You have 3 reminders today." and "stopped" not in done.data
    kept = screen.view_of(thread, db)
    assert isinstance(kept, reminders_view.View)
    assert [r.reminder_id for r in kept.rows] == [
        seeded["Call the bank"],
        seeded["Pay rent"],
        seeded["Pick up the parcel"],
    ]
    # the user's own text: nothing fenced, nothing counted as a stranger's
    assert kept.fence is None
    assert result.data["untrusted"] is False
    assert engine._read_by([], record.entries(thread, db_path=db)) == []


@pytest.mark.parametrize(
    ("arguments", "answer", "title", "tab"),
    [
        (
            {"date": TODAY, "until": "2026-12-10"},
            "Here are 3 reminders (for the next 7 days).",
            "This week",
            "week",
        ),
        ({"done": True}, "Here is 1 reminder (done).", "Done", "done"),
        (
            {"date": "2026-12-08"},
            "Here is 1 reminder (on Tuesday, December 8).",
            "On Tuesday, December 8",
            None,
        ),
        ({}, "Here are 5 reminders (not done).", "Not done", None),
    ],
)
def test_the_coded_line_and_the_tab_follow_what_was_asked(
    seeded, model_server, thread, db, arguments, answer, title, tab
):
    events = listed(model_server, thread, db, arguments)

    [view] = views(events)
    assert (view["title"], view["filter"]["tab"]) == (title, tab)
    assert said(events) == answer


def test_one_reminder_today_is_said_in_the_singular(model_server, thread, db):
    add("Pay rent", TODAY, "09:00")
    events = listed(model_server, thread, db)
    [result] = results(events)
    assert result.data["result"] == (
        "Reminders is now open on the screen, showing 1 reminder (due today or "
        "overdue). The user can see them. Say one short line."
    )
    assert said(events) == "You have 1 reminder today."


@pytest.mark.parametrize(
    ("arguments", "what", "answer"),
    [
        (
            {"date": TODAY},
            "due today or overdue",
            "You have 28 reminders today. Showing the first 25.",
        ),
        (
            {},
            "not done",
            "You have 28 reminders (not done). Showing the first 25.",
        ),
    ],
)
def test_a_cut_list_says_how_many_matched_everywhere_it_is_said(
    model_server, thread, db, arguments, what, answer
):
    for i in range(28):
        add(f"Task {i + 1:02d}", TODAY, f"{8 + i // 4:02d}:{i % 4 * 15:02d}")
    events = listed(model_server, thread, db, arguments)

    [result] = results(events)
    assert result.data["result"] == (
        "Reminders is now open on the screen, showing the first 25 of 28 reminders "
        f"({what}). The user can see them. Say one short line."
    )
    assert said(events) == answer
    [view] = views(events)
    assert (len(view["rows"]), view["total"], view["more"]) == (25, 28, True)

    model_server.script(reply("Ok."))
    turn(thread, db, "thanks")
    [shown] = tool_contents(model_server)
    assert shown.startswith(
        "Reminders is open on the screen. The user is looking at a list of 25 "
        "reminders. Rows 1 to 8 are on their screen now:\n1. Task 01 | "
    )

    # a change lists it again, the count with it
    model_server.script(final(tool_calls=[tool_call("delete_reminder", {"number": 1})]))
    events = turn(thread, db, "delete the first")
    after = answered(model_server, thread, db, events, True)
    [view] = views(after)
    assert (len(view["rows"]), view["total"]) == (25, 27)
    model_server.script(reply("Ok."))
    turn(thread, db, "thanks")
    assert tool_contents(model_server)[-1].startswith(
        "Reminders is open on the screen. The user is looking at a list of 25 "
        "reminders. Rows 1 to 8 are on their screen now:\n1. Task 02 | "
    )


def test_the_next_turn_reads_the_rows_from_the_view_in_place_of_the_result(
    seeded, model_server, thread, db
):
    listed(model_server, thread, db)
    model_server.script(reply("Ok."))
    turn(thread, db, "thanks")
    assert tool_contents(model_server) == [TODAY_SHOWN]

    # the rows are the view's as it is now: a reminder marked done leaves them, and
    # the list is read again at the newest point, the first one retired
    screen.screen_click(thread, "done", 1, 1, db_path=db)
    model_server.script(reply("Ok."))
    turn(thread, db, "and now?")
    [retired, shown] = tool_contents(model_server)
    assert retired == RETIRED_REMINDERS
    assert "Call the bank" not in shown
    assert "1. Pay rent | Friday, December 4 at 9:00 AM\n" in shown
    assert shown.startswith(
        "Reminders is open on the screen. The user is looking at this list "
        "(2 reminders):"
    )


def test_nothing_found_opens_nothing_and_the_model_answers(model_server, thread, db):
    model_server.script(
        final(tool_calls=[tool_call("list_reminders", {"date": TODAY})]),
        reply("Nothing is due today."),
    )
    events = turn(thread, db, "what are my reminders today?")

    assert views(events) == []
    [result] = results(events)
    assert result.data["result"] == "No reminders on 2026-12-04 (Friday)."
    assert said(events) == "Nothing is due today."  # the model's words
    assert screen.view_of(thread, db) is None

    # on a later turn its result is what it said, not a retired list
    model_server.script(reply("Ok."))
    turn(thread, db, "thanks")
    assert tool_contents(model_server) == ["No reminders on 2026-12-04 (Friday)."]


def test_another_list_tool_in_the_turn_opens_nothing(seeded, model_server, thread, db):
    model_server.script(
        final(
            tool_calls=[
                tool_call("list_reminders", {"date": TODAY}),
                tool_call("list_events", {"date": TODAY}),
            ]
        ),
        reply("Two reminders today and no events."),
    )
    events = turn(thread, db, "what is on today?")

    assert views(events) == []
    reminders = next(e for e in results(events) if e.text == "list_reminders")
    assert "Pay rent" in reminders.data["result"]
    assert "open on the screen" not in reminders.data["result"]
    assert said(events) == "Two reminders today and no events."
    assert screen.view_of(thread, db) is None


# ---------- changing a reminder by its number ----------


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


def test_update_by_number_asks_with_the_row_marked_and_a_yes_lists_it_again(
    seeded, model_server, thread, db
):
    listed(model_server, thread, db)
    events = asked_to(
        model_server,
        thread,
        db,
        "update_reminder",
        {"number": 2, "done": True},
        "mark the second one as done",
    )
    [asking] = views(events)
    assert (asking["version"], asking["asking"]) == (1, 2)
    assert "Pay rent" in json.dumps(events[-1].data["decision"])

    after = answered(model_server, thread, db, events, True)
    [view] = views(after)
    assert (view["version"], view["asking"]) == (2, None)
    assert [r["text"] for r in view["rows"]] == ["Call the bank", "Pick up the parcel"]
    assert stored(seeded["Pay rent"])["done"] == 1
    [result] = results(after)
    # no id the model could take for a row's number
    assert (result.data["result"], result.data["ok"]) == (
        'Changed "Pay rent" (marked done).',
        True,
    )
    assert [e.kind for e in after].index("view") > [e.kind for e in after].index(
        "tool_result"
    )
    # code says which reminder changed, as the question named it: no model call
    assert fact_line(after) == 'Done: "Pay rent".'

    # the list renumbered: the next number names the row as it is now
    events = asked_to(
        model_server,
        thread,
        db,
        "delete_reminder",
        {"number": 2},
        "delete the second one",
    )
    assert "Pick up the parcel" in json.dumps(events[-1].data["decision"])
    after = answered(model_server, thread, db, events, True)
    assert fact_line(after) == 'Deleted: "Pick up the parcel".'
    assert [r["text"] for r in views(after)[-1]["rows"]] == ["Call the bank"]


def list_call(arguments):
    return {
        "role": "assistant",
        "content": "",
        "tool_calls": [
            {"function": {"name": "list_reminders", "arguments": arguments}}
        ],
    }


def test_after_approved_changes_the_list_as_it_is_now_is_the_newest_result(
    seeded, model_server, thread, db
):
    listed(model_server, thread, db)
    for asked, text in [
        ({"number": 2, "done": True}, "mark the second one as done"),
        ({"number": 1}, "delete the first one"),
    ]:
        name = "update_reminder" if "done" in asked else "delete_reminder"
        events = asked_to(model_server, thread, db, name, asked, text)
        after = answered(model_server, thread, db, events, True)
        # the version rises with the change; the page sees nothing else
        assert views(after)[-1]["asking"] is None
    assert screen.view_of(thread, db).version == 3

    model_server.script(reply("Which day?"))
    turn(thread, db, "move the last one to Saturday")

    sent = last_request(model_server)
    assert sent[-8:] == [
        {"role": "tool", "tool_name": "list_reminders", "content": RETIRED_REMINDERS},
        {"role": "user", "content": "delete the first one"},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {"function": {"name": "delete_reminder", "arguments": {"number": 1}}}
            ],
        },
        {
            "role": "tool",
            "tool_name": "delete_reminder",
            "content": 'Deleted "Call the bank".',
        },
        {"role": "assistant", "content": 'Deleted: "Call the bank".'},
        list_call({"date": TODAY}),
        {
            "role": "tool",
            "tool_name": "list_reminders",
            "content": "Reminders is open on the screen. The user is looking at this "
            "list (1 reminder):\n1. Pick up the parcel | Friday, December 4 at 5:00 "
            "PM\nThe user can see this list: do not repeat it, say one short line. To "
            "change a reminder, give its number.",
        },
        {"role": "user", "content": "move the last one to Saturday"},
    ]
    # every earlier list is retired: the model's own and the one after the first change
    assert tool_contents(model_server)[:-1] == [RETIRED_REMINDERS] * 2
    # the lists code made are no turns of the page, and show nothing
    assert [t["user"] for t in engine.turns(thread, db_path=db)] == [
        "what are my reminders today?",
        "mark the second one as done",
        "delete the first one",
        "move the last one to Saturday",
    ]
    # the person was shown an acknowledgement for each change, never the same twice in
    # a row; the model read each change's line (above)
    assert [m["content"] for m in engine.history(thread, db_path=db)][3:6] == [
        "Done.",
        "delete the first one",
        "All set.",
    ]


def test_after_the_users_row_action_the_list_as_it_is_now_is_the_newest_result(
    seeded, model_server, thread, db
):
    listed(model_server, thread, db)
    after = screen.screen_click(thread, "done", 2, 1, db_path=db)
    assert after.version == 2

    model_server.script(reply("Ok."))
    turn(thread, db, "what is left?")

    sent = last_request(model_server)
    assert sent[-3:] == [
        list_call({"date": TODAY}),
        {
            "role": "tool",
            "tool_name": "list_reminders",
            "content": "Reminders is open on the screen. The user is looking at this "
            "list (2 reminders):\n1. Call the bank | Wednesday, December 2 | overdue\n"
            "2. Pick up the parcel | Friday, December 4 at 5:00 PM\nThe user can see "
            "this list: do not repeat it, say one short line. To change a reminder, "
            "give its number.",
        },
        {
            "role": "user",
            "content": '[On the screen: the user marked reminder 2 as done: "Pay '
            'rent".]\nwhat is left?',
        },
    ]
    assert tool_contents(model_server)[0] == RETIRED_REMINDERS
    assert [t["user"] for t in engine.turns(thread, db_path=db)] == [
        "what are my reminders today?",
        "what is left?",
    ]
    # the next click is on the list as it is now
    assert screen.view_of(thread, db).version == 2
    assert screen.screen_click(thread, "done", 1, 2, db_path=db).version == 3


def screen_calls(thread, db):
    return [
        e
        for e in record.entries(thread, db_path=db)
        if e.kind == "note" and e.payload["what"] == screen.SCREEN_CALL
    ]


def test_two_changes_in_one_reply_list_it_once_after_the_last(
    seeded, model_server, thread, db
):
    listed(model_server, thread, db)
    model_server.script(
        final(
            tool_calls=[
                tool_call("update_reminder", {"number": 2, "done": True}),
                tool_call("delete_reminder", {"number": 1}),
            ]
        )
    )
    events = turn(thread, db, "mark the second one done and delete the first")
    events = answered(model_server, thread, db, events, True)
    assert events[-1].kind == "approval_request"  # the second change asks in turn
    answered(model_server, thread, db, events, True)
    assert len(screen_calls(thread, db)) == 1

    model_server.script(reply("Which day?"))
    turn(thread, db, "move the last one to Saturday")
    sent = last_request(model_server)
    assert [m["role"] for m in sent[-6:]] == [
        "tool",  # update_reminder
        "tool",  # delete_reminder
        "assistant",  # the line code wrote
        "assistant",
        "tool",
        "user",
    ]
    assert sent[-3:-1] == [
        list_call({"date": TODAY}),
        {
            "role": "tool",
            "tool_name": "list_reminders",
            "content": "Reminders is open on the screen. The user is looking at this "
            "list (1 reminder):\n1. Pick up the parcel | Friday, December 4 at 5:00 "
            "PM\nThe user can see this list: do not repeat it, say one short line. To "
            "change a reminder, give its number.",
        },
    ]
    assert tool_contents(model_server)[0] == RETIRED_REMINDERS


def test_a_row_action_on_a_list_whose_request_is_not_in_the_record_keeps_the_view(
    seeded, model_server, thread, db, caplog
):
    listed(model_server, thread, db)
    lost = replace(screen.view_of(thread, db), request_id="not-in-the-record")
    record.append_note(thread, None, app_view.NOTE, lost.data(), db_path=db)

    after = screen.screen_click(thread, "done", 2, 1, db_path=db)
    kept = screen.view_of(thread, db)
    assert (kept.version, kept.request_id) == (2, "not-in-the-record")
    assert kept.rows == after.rows and len(kept.rows) == 2
    assert screen_calls(thread, db) == []
    assert "not in the record" in caplog.text


def test_delete_by_number_asks_with_the_row_marked_and_a_yes_lists_it_again(
    seeded, model_server, thread, db
):
    listed(model_server, thread, db)
    events = asked_to(
        model_server,
        thread,
        db,
        "delete_reminder",
        {"number": 1},
        "delete the first one",
    )
    assert views(events)[-1]["asking"] == 1

    after = answered(model_server, thread, db, events, True)
    [view] = views(after)
    assert view["version"] == 2
    assert [r["text"] for r in view["rows"]] == ["Pay rent", "Pick up the parcel"]
    assert stored(seeded["Call the bank"]) is None
    [result] = results(after)
    assert result.data["result"] == 'Deleted "Call the bank".'
    assert fact_line(after) == 'Deleted: "Call the bank".'


def test_a_no_clears_the_asked_row_changes_nothing_and_the_model_answers(
    seeded, model_server, thread, db
):
    listed(model_server, thread, db)
    events = asked_to(
        model_server, thread, db, "delete_reminder", {"number": 3}, "delete the third"
    )
    after = answered(model_server, thread, db, events, False, "Left it.")
    assert views(after)[-1]["asking"] is None
    assert views(after)[-1]["version"] == 1  # nothing changed: no new list
    assert stored(seeded["Pick up the parcel"]) is not None
    assert said(after) == "Left it."


def test_a_change_that_fails_after_the_yes_is_answered_by_the_model(
    seeded, model_server, thread, db
):
    listed(model_server, thread, db)
    events = asked_to(
        model_server,
        thread,
        db,
        "update_reminder",
        {"number": 2, "done": True},
        "mark the second one as done",
    )
    with store.connect() as conn:  # gone before the yes
        conn.execute("DELETE FROM reminders WHERE id=?", (seeded["Pay rent"],))
    after = answered(model_server, thread, db, events, True, "It is gone already.")

    [result] = results(after)
    assert (result.data["result"], result.data["ok"]) == (
        '"Pay rent" is no longer on the list.',
        False,
    )
    assert said(after) == "It is gone already."


# ---------- the numbers of one reply ----------


def asked_about(events):
    """The reminder the question `events` ended with is about."""
    [value] = [
        row["value"]
        for row in events[-1].data["decision"]["rows"]
        if row["label"] == "Reminder"
    ]
    return value


@pytest.mark.parametrize(
    ("first", "second"), [(True, True), (True, False), (False, True)]
)
def test_two_numbers_in_one_reply_name_the_reminders_the_model_saw(
    seeded, model_server, thread, db, first, second
):
    listed(model_server, thread, db)
    model_server.script(
        final(
            tool_calls=[
                tool_call("delete_reminder", {"number": 1}),
                tool_call("delete_reminder", {"number": 2}),
            ]
        )
    )
    events = turn(thread, db, "delete the first two")
    assert asked_about(events) == "Call the bank"

    events = answered(model_server, thread, db, events, first)
    # the list on the screen may be renumbered since: 2 is still "Pay rent", marked
    # where it is now
    assert events[-1].kind == "approval_request"
    assert asked_about(events) == "Pay rent"
    assert views(events)[-1]["asking"] == (1 if first else 2)

    both = first and second
    after = answered(model_server, thread, db, events, second, None if both else "Ok.")
    assert (stored(seeded["Call the bank"]) is None) is first
    assert (stored(seeded["Pay rent"]) is None) is second
    assert stored(seeded["Pick up the parcel"]) is not None
    if both:  # one line per change, in the order asked, for the model only
        line = 'Deleted: "Call the bank". Deleted: "Pay rent".'
        assert fact_line(after) == line == last_reply(thread, db)
    else:  # one was declined: the model has something to say
        assert said(after) == "Ok."


def test_a_reminder_a_number_named_that_is_gone_by_its_turn_is_refused_by_its_text(
    seeded, model_server, thread, db
):
    listed(model_server, thread, db)
    model_server.script(
        final(
            tool_calls=[
                tool_call("delete_reminder", {"number": 2}),
                tool_call("update_reminder", {"number": 2, "done": True}),
            ]
        )
    )
    events = turn(thread, db, "delete the second, and mark it done")
    after = answered(model_server, thread, db, events, True, "It is deleted.")

    assert [r.data["result"] for r in results(after)] == [
        'Deleted "Pay rent".',
        '"Pay rent" is no longer on the list.',
    ]
    assert not [e for e in after if e.kind == "approval_request"]
    # nothing else touched: the reminder now numbered 2 is as it was
    assert stored(seeded["Pick up the parcel"])["done"] == 0
    assert stored(seeded["Call the bank"])["done"] == 0
    assert said(after) == "It is deleted."


def test_a_number_in_the_reply_that_shows_the_first_list_names_nothing(
    seeded, model_server, thread, db
):
    model_server.script(
        final(
            tool_calls=[
                tool_call("list_reminders", {"date": TODAY}),
                tool_call("delete_reminder", {"number": 1}),
            ]
        ),
        reply("Which one?"),
    )
    events = turn(thread, db, "show today's reminders and delete the first")

    # the model saw no list when it wrote the number: not the one shown since
    assert [r.data["result"] for r in results(events)][1] == (
        "There is no reminder 1. There is no list of reminders on the screen."
    )
    assert not [e for e in events if e.kind == "approval_request"]
    assert stored(seeded["Call the bank"]) is not None


def test_without_a_reminders_list_the_card_is_the_confirmation_and_reads_the_id(
    seeded, model_server, thread, db
):
    events = asked_to(
        model_server,
        thread,
        db,
        "add_reminder",
        {"text": "Water the plants", "date": TODAY},
        "remind me to water the plants",
        marked=False,
    )
    after = answered(model_server, thread, db, events, True)

    [result] = results(after)
    assert result.data["result"].startswith("Reminder #")
    # the model reads the line made of the question's facts; the person is shown the
    # settled question and an acknowledgement, and the stream carries no fact
    line = "Reminder added: Water the plants, Friday, December 4."
    assert fact_line(after) == line == last_reply(thread, db)
    assert said(after) == "Done."
    assert "Water" not in "".join(e.text for e in after if e.kind != "tool_call")
    [part] = engine.turns(thread, db_path=db)[-1]["parts"][-1:]
    assert part == {"type": "text", "text": "Done."}
    assert builder_reads(model_server, thread, db)[-1] == {
        "role": "assistant",
        "content": line,
    }


def builder_reads(model_server, thread, db):
    """The messages the model reads on the next turn of the thread."""
    model_server.script(reply("Ok."))
    turn(thread, db, "thanks")
    return last_request(model_server)[:-1]


def test_the_line_quotes_the_text_plainly(model_server, thread, db):
    text = 'Say "happy birthday" to ' + "Grandma " * 12
    add(text, TODAY)
    listed(model_server, thread, db)
    events = asked_to(
        model_server, thread, db, "delete_reminder", {"number": 1}, "delete it"
    )
    after = answered(model_server, thread, db, events, True)

    plain = " ".join(text.replace('"', "").split())[:80].rstrip()
    assert len(plain) == 80
    assert fact_line(after) == f'Deleted: "{plain}".'
    assert results(after)[0].data["result"] == f'Deleted "{plain}".'


def test_naming_by_id_still_works_and_marks_its_row_when_it_is_on_the_screen(
    seeded, model_server, thread, db
):
    listed(model_server, thread, db)
    parcel = seeded["Pick up the parcel"]
    events = asked_to(
        model_server,
        thread,
        db,
        "update_reminder",
        {"reminder_id": parcel, "time": "18:00"},
        "move the parcel to six",
    )
    assert views(events)[-1]["asking"] == 3

    after = answered(model_server, thread, db, events, True)
    [view] = views(after)
    assert view["version"] == 2
    assert view["rows"][2] == row(
        3, "Pick up the parcel", "Friday, December 4 at 6:00 PM"
    )
    [result] = results(after)
    assert result.data["result"] == 'Changed "Pick up the parcel" (time 17:00 → 18:00).'
    assert fact_line(after) == (
        'Changed: "Pick up the parcel", now Friday, December 4 at 6:00 PM.'
    )


@pytest.mark.parametrize(
    ("name", "arguments", "refused"),
    [
        (
            "update_reminder",
            {"number": 7, "done": True},
            "There is no reminder 7. The list on the screen has 3 reminders.",
        ),
        (
            "delete_reminder",
            {"number": 0},
            "There is no reminder 0. The list on the screen has 3 reminders.",
        ),
        (
            "delete_reminder",
            {},
            (
                "Say which reminder: its number in the list on the screen (number), "
                "or its id (reminder_id)."
            ),
        ),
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


def test_without_a_reminders_list_a_number_names_nothing(seeded):
    refused = "There is no reminder 1. There is no list of reminders on the screen."
    assert registry.check("update_reminder", {"number": 1, "done": True}) == refused
    with app_view.held(app_view.Screen(None)):
        assert registry.check("delete_reminder", {"number": 1}) == refused


def test_an_add_lists_the_open_view_again(seeded, model_server, thread, db):
    listed(model_server, thread, db)
    events = asked_to(
        model_server,
        thread,
        db,
        "add_reminder",
        {"text": "Water the plants", "date": TODAY, "time": "12:00"},
        "remind me to water the plants at noon",
        marked=False,
    )
    after = answered(model_server, thread, db, events, True)
    [view] = views(after)
    assert view["version"] == 2
    assert [r["text"] for r in view["rows"]] == [
        "Call the bank",
        "Pay rent",
        "Water the plants",
        "Pick up the parcel",
    ]
    [result] = results(after)
    assert result.data["result"] == (
        'Added "Water the plants" for 2026-12-04 (Friday) at 12:00.'
    )
    assert fact_line(after) == (
        'Added: "Water the plants", Friday, December 4 at 12:00 PM.'
    )


# ---------- the user's clicks ----------


def test_the_user_marks_a_row_done_and_the_model_is_told_in_one_line(
    seeded, model_server, thread, db
):
    listed(model_server, thread, db)
    calls = len(model_server.chats)

    after = screen.screen_click(thread, "done", 2, 1, db_path=db)

    assert len(model_server.chats) == calls  # no model call
    assert isinstance(after, reminders_view.View) and after.version == 2
    assert [r.text for r in after.rows] == ["Call the bank", "Pick up the parcel"]
    assert stored(seeded["Pay rent"])["done"] == 1
    assert screen_events(thread, db) == [{"event": "done", "n": 2, "text": "Pay rent"}]
    assert screen.view_of(thread, db) == after

    model_server.script(reply("Nice."))
    turn(thread, db, "thanks")
    assert user_contents(model_server)[-1] == (
        '[On the screen: the user marked reminder 2 as done: "Pay rent".]\nthanks'
    )


def test_the_user_marks_a_done_row_not_done(seeded, model_server, thread, db):
    listed(model_server, thread, db, {"done": True})
    after = screen.screen_click(thread, "undone", 1, 1, db_path=db)

    assert after.version == 2 and after.rows == ()
    assert stored(seeded["Buy milk"])["done"] == 0
    model_server.script(reply("Ok."))
    turn(thread, db, "oops")
    assert user_contents(model_server)[-1] == (
        '[On the screen: the user marked reminder 1 as not done: "Buy milk".]\noops'
    )
    # an empty list says so, at the newest point
    assert tool_contents(model_server) == [
        RETIRED_REMINDERS,
        "Reminders is open on the screen. Its list (done) is empty.",
    ]


def test_the_click_line_loses_quotes_and_is_cut():
    text = 'Say "happy birthday" to ' + "Grandma " * 20
    line = reminders_view.APP.event_line({"event": "done", "n": 4, "text": text})
    words = " ".join(text.replace('"', "").split())[:80].rstrip()
    assert line == f'[On the screen: the user marked reminder 4 as done: "{words}".]'
    assert len(words) == 80 and '"' not in words


def test_the_last_reminder_marked_done_leaves_an_empty_list_the_model_reads(
    model_server, thread, db
):
    add("Pay rent", TODAY, "09:00")
    listed(model_server, thread, db)
    after = screen.screen_click(thread, "done", 1, 1, db_path=db)
    assert (after.version, after.rows) == (2, ())

    model_server.script(reply("All done."))
    turn(thread, db, "anything left?")
    assert tool_contents(model_server) == [
        RETIRED_REMINDERS,
        "Reminders is open on the screen. Its list (due today or overdue) is empty.",
    ]


@pytest.mark.parametrize(
    ("action", "value", "version", "refused"),
    [
        ("done", 2, 9, "stale"),
        ("done", 9, 1, "row"),
        ("open", 1, 1, "action"),
        ("search", "bank", 1, "action"),
        ("tab", "unread", 1, "tab"),
    ],
)
def test_a_click_reminders_does_not_do_is_refused(
    seeded, model_server, thread, db, action, value, version, refused
):
    listed(model_server, thread, db)
    assert screen.screen_click(thread, action, value, version, db_path=db) == refused
    assert screen_events(thread, db) == []


def test_the_user_switches_tab_and_the_model_reads_that_list(
    seeded, model_server, thread, db
):
    listed(model_server, thread, db)
    week = screen.screen_click(thread, "tab", "week", 1, db_path=db)

    assert (week.version, week.title, week.tab) == (2, "This week", "week")
    assert [r.text for r in week.rows] == ["Pay rent", "Pick up the parcel", "Dentist"]
    assert screen_events(thread, db) == [
        {"event": "tab", "tab": "week", "label": "This week"}
    ]
    later = screen.screen_click(thread, "tab", "later", 2, db_path=db)
    assert [r.text for r in later.rows] == ["Renew the passport"]
    week = screen.screen_click(thread, "tab", "week", 3, db_path=db)

    model_server.script(reply("Ok."))
    turn(thread, db, "and the dentist?")
    # the list the user asked for is a list_reminders result of the screen's: its
    # rows are read in its place, and the earlier lists are retired
    assert tool_contents(model_server) == [
        RETIRED_REMINDERS,
        RETIRED_REMINDERS,
        RETIRED_REMINDERS,
        (
            "Reminders is open on the screen. The user is looking at this list (3 "
            "reminders):\n"
            "1. Pay rent | Friday, December 4 at 9:00 AM\n"
            "2. Pick up the parcel | Friday, December 4 at 5:00 PM\n"
            "3. Dentist | Tuesday, December 8\n"
            "The user can see this list: do not repeat it, say one short line. To "
            "change a reminder, give its number."
        ),
    ]
    assert user_contents(model_server)[-1] == (
        "[On the screen: the user switched the list to This week.]\nand the dentist?"
    )


# ---------- Mail and Reminders: one view ----------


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
    """The Gmail double over two emails, connected for the test (it brings `screen`
    to the menu)."""
    path = tmp_path / "mailbox.json"
    emails = [_email("hike", subject="Hiking Saturday"), _email("bill", read=False)]
    path.write_text(
        json.dumps({"account_email": "owner@example.com", "emails": emails})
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


def test_a_list_of_one_app_replaces_the_others_view_and_retires_its_list(
    mail, seeded, model_server, thread, db
):
    model_server.script(final(tool_calls=[tool_call("find_emails", {})]))
    mailed = turn(thread, db, "show me my mail")
    assert views(mailed)[0]["app"] == "mail"
    assert engine._read_by([], record.entries(thread, db_path=db)) == ["find_emails"]

    events = listed(model_server, thread, db)
    [view] = views(events)
    assert (view["app"], view["version"]) == ("reminders", 2)
    assert said(events) == "You have 3 reminders today."
    # Mail's rows left the screen, and with them what the chat had read of strangers
    assert engine._read_by([], record.entries(thread, db_path=db)) == []

    model_server.script(reply("Ok."))
    turn(thread, db, "thanks")
    assert tool_contents(model_server, "find_emails") == [builder.RETIRED_LIST]
    assert tool_contents(model_server) == [TODAY_SHOWN]

    # Mail's numbers name nothing while Reminders is open, and Reminders' none in Mail
    model_server.script(
        final(tool_calls=[tool_call("read_email", {"number": 1})]), reply("No.")
    )
    [refused] = results(turn(thread, db, "open the first email"))
    assert refused.data["result"] == (
        "There is no email 1. There is no list of emails on the screen."
    )

    # the user opens Mail: it replaces Reminders, whose list is retired
    started = screen.screen_click(thread, "start", "mail", None, db_path=db)
    assert isinstance(started, mail_view.View) and started.version == 3
    model_server.script(
        final(tool_calls=[tool_call("delete_reminder", {"number": 1})]), reply("No.")
    )
    [refused] = results(turn(thread, db, "delete the first one"))
    assert refused.data["result"] == (
        "There is no reminder 1. There is no list of reminders on the screen."
    )
    assert tool_contents(model_server) == [RETIRED_REMINDERS]
    assert user_contents(model_server)[-1] == (
        "[On the screen: the user opened Mail.]\ndelete the first one"
    )

    # and Reminders again, replacing Mail
    back = screen.screen_click(thread, "start", "reminders", None, db_path=db)
    assert isinstance(back, reminders_view.View)
    assert (back.version, back.tab) == (4, "today")
    assert screen.screen_click(thread, "start", "reminders", None, db_path=db) == (
        "stale"
    )


def test_a_list_the_screen_could_not_make_is_logged_by_its_tool_not_its_text(
    thread, db, monkeypatch, caplog
):
    # What a tool says is the chat's: a log line outlives the chat's delete.
    real = registry.run
    said = "zqsaid5e1f the list of Ann's medicines"

    def failing(name, arguments):
        if name == "list_reminders":
            return ToolResult(said, failed=True)
        return real(name, arguments)

    monkeypatch.setattr(registry, "run", failing)

    assert isinstance(
        screen.screen_click(thread, "start", "reminders", None, db_path=db), str
    )

    assert "list_reminders failed" in caplog.text
    assert "zqsaid5e1f" not in caplog.text


def test_screen_closes_reminders_and_code_ends_the_turn(
    mail, seeded, model_server, thread, db
):
    listed(model_server, thread, db)
    calls = len(model_server.chats)
    model_server.script(final(tool_calls=[tool_call("screen", {"action": "close"})]))
    events = turn(thread, db, "close it")

    assert len(model_server.chats) == calls + 1
    [result] = results(events)
    assert (result.data["result"], result.data["ok"]) == ("Reminders is closed.", True)
    assert views(events) == [None]
    assert said(events) == "Closed Reminders."
    assert screen.view_of(thread, db) is None

    model_server.script(reply("Ok."))
    turn(thread, db, "thanks")
    assert tool_contents(model_server) == [RETIRED_REMINDERS]

    started = screen.screen_click(thread, "start", "reminders", None, db_path=db)
    assert isinstance(started, reminders_view.View) and started.version == 2


@pytest.mark.parametrize(
    ("action", "refused"),
    [
        ("back", "No reminder is open. The list is already showing."),
        ("jump", "action is one of back, close."),
    ],
)
def test_screen_refuses_what_reminders_does_not_have(
    mail, seeded, model_server, thread, db, action, refused
):
    listed(model_server, thread, db)
    model_server.script(
        final(tool_calls=[tool_call("screen", {"action": action})]),
        reply("The list is already showing."),
    )
    events = turn(thread, db, "go back")

    [result] = results(events)
    assert (result.data["result"], result.data["ok"]) == (refused, False)
    assert views(events) == []
    assert said(events) == "The list is already showing."


# ---------- the web call ----------


@pytest.fixture
def client(db, monkeypatch):
    """The app, its start-up not run, with no read-ahead."""
    monkeypatch.setattr(engine, "read_ahead", lambda *a, **k: True)
    app = api.create_app(db_path=db, web_dist=db.parent / "none")
    return TestClient(app, base_url=HERE)


def test_start_names_its_app_and_reminders_clicks_answer_with_their_codes(
    seeded, model_server, thread, db, client
):
    url = f"/v0/threads/{thread}/view"
    bad = client.post(url, json={"action": "start", "app": "weather"})
    assert (bad.status_code, bad.json()) == (422, {"error": "app"})

    started = client.post(url, json={"action": "start", "app": "reminders"})
    assert started.status_code == 200
    view = started.json()["view"]
    assert (view["app"], view["version"], view["title"]) == ("reminders", 1, "Today")
    assert len(view["rows"]) == 3
    assert client.get(f"/v0/threads/{thread}").json()["view"] == view
    assert screen_events(thread, db) == [{"event": "start"}]

    again = client.post(url, json={"action": "start", "app": "reminders"})
    assert (again.status_code, again.json()) == (409, {"error": "stale"})
    for click, error in [
        ({"action": "open", "row": 1, "version": 1}, "click"),
        ({"action": "search", "query": "bank", "version": 1}, "click"),
        ({"action": "tab", "tab": "unread", "version": 1}, "tab"),
        ({"action": "tab", "tab": "inbox", "version": 1}, "tab"),
        ({"action": "done", "version": 1}, "row"),
    ]:
        refused = client.post(url, json=click)
        assert (refused.status_code, refused.json()) == (422, {"error": error}), click

    done = client.post(url, json={"action": "done", "row": 1, "version": 1})
    assert done.status_code == 200
    assert done.json()["view"]["version"] == 2
    assert [r["text"] for r in done.json()["view"]["rows"]] == [
        "Pay rent",
        "Pick up the parcel",
    ]
    assert {key for r in done.json()["view"]["rows"] for key in r} == {
        "n",
        "text",
        "when",
        "done",
        "overdue",
    }  # no ids
    week = client.post(url, json={"action": "tab", "tab": "week", "version": 2})
    assert week.json()["view"]["filter"] == {"tab": "week", "search": None}
    closed = client.post(url, json={"action": "close", "version": 3})
    assert (closed.status_code, closed.json()) == (200, {"view": None})


def test_a_chat_is_listed_once_the_user_has_sent_a_message_in_it(
    seeded, model_server, thread, db, client
):
    def listed():
        return [t["thread_id"] for t in client.get("/v0/threads").json()["threads"]]

    blank = client.post("/v0/threads").json()["thread_id"]
    url = f"/v0/threads/{thread}/view"
    started = client.post(url, json={"action": "start", "app": "reminders"})
    assert started.status_code == 200
    done = client.post(url, json={"action": "done", "row": 1, "version": 1})
    assert done.status_code == 200
    week = client.post(url, json={"action": "tab", "tab": "week", "version": 2})
    assert week.status_code == 200
    # The clicks recorded what code made for them, and no message from the user.
    kinds = {e.kind for e in record.entries(thread, db_path=db)}
    assert "assistant" in kinds and "user" not in kinds

    assert listed() == []
    opened = client.get(f"/v0/threads/{thread}").json()
    assert (opened["turns"], opened["view"]["app"]) == ([], "reminders")
    assert (opened["title"], opened["naming"]) == ("", False)  # not named either
    assert client.get(f"/v0/threads/{blank}").json()["turns"] == []

    model_server.script(reply("Hello."))
    turn(thread, db, "hello")
    assert listed() == [thread]


# ---------- a list to see, or a question about it ----------

# The instruction of the small call, as it was sampled: kept byte for byte.
SAMPLED_SHOW_OR_QUESTION = """\
The user said something to their assistant. The assistant looked up a list (emails, calendar events or reminders) and that whole list is now on the user's screen. Decide whether the list on the screen is already the full answer.
show = yes: they asked what there is, or to see, open, list or check it. Seeing the list answers them. Examples: "show me my emails", "what's on my calendar tomorrow?", "what are my reminders today?", "any unread mail?", "what do I have this week?".
question = no: they asked about one particular thing and need a sentence back: yes or no, who, when, what time, how many, what does it say, is there one about something. Examples: "am I free at 3pm tomorrow?", "who is in the 2pm meeting?", "did Lily email me?", "how many unread emails do I have?".
Answer with exactly one word: show or question."""
TODAY_DETAILS = (
    "Reminders is now open on the screen, showing 3 reminders (due today or overdue):"
    f"\n{TODAY_ROWS}\n{builder.LIST_ANSWER_TAIL}"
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


def test_the_small_call_reads_the_message_alone_after_its_sampled_instruction(
    model_server,
):
    model_server.script(reply(" Question.\n"))
    kind = asked_show_or_question("did Lily email me?", model="m", turn_id="t")

    assert kind == "question"
    assert screen.SHOW_OR_QUESTION == SAMPLED_SHOW_OR_QUESTION
    [call] = model_server.chats
    assert call.json["messages"] == [
        {"role": "system", "content": SAMPLED_SHOW_OR_QUESTION},
        {"role": "user", "content": "did Lily email me?"},
    ]
    assert call.purpose == "show_or_question"
    assert (call.json["think"], call.json["options"]["temperature"]) == (False, 0)
    assert call.json["options"]["num_predict"] == 8
    assert "tools" not in call.json and "format" not in call.json


@pytest.mark.parametrize(
    "answer",
    [
        reply("show"),
        reply("Show."),
        reply("questions"),
        reply("It is a question."),
        reply(""),
    ],
)
def test_any_reply_but_question_is_show(model_server, answer):
    model_server.script(answer)
    kind = asked_show_or_question("did Lily email me?", model="m", turn_id="t")
    assert kind == "show"


@pytest.mark.parametrize(
    "answer",
    [httpx.Response(500, json={"error": "busy"}), httpx.ConnectError("down")],
)
def test_a_call_that_could_not_be_made_is_question(model_server, answer):
    # An answer said over a list costs a sentence; a question left unanswered costs the answer.
    model_server.script(answer)
    kind = asked_show_or_question("did Lily email me?", model="m", turn_id="t")
    assert kind == "question"


def test_a_list_only_to_see_is_shown_and_code_ends_the_turn(
    seeded, model_server, thread, db, monkeypatch
):
    read = []
    monkeypatch.setattr(
        screen, "show_or_question", lambda message, **_: read.append(message) or "show"
    )
    events = listed(model_server, thread, db)

    assert read == ["what are my reminders today?"]  # the message, exactly
    assert said(events) == "You have 3 reminders today."
    assert len(model_server.chats) == 1
    assert results(events)[0].data["result"] == SHOWN_TODAY


def test_a_question_about_the_list_opens_it_and_the_model_answers_from_its_rows(
    seeded, model_server, thread, db, question
):
    model_server.script(
        final(tool_calls=[tool_call("list_reminders", {"date": TODAY})]),
        reply("Yes: call the bank, which is overdue."),
    )
    events = turn(thread, db, "is there one about the bank?")

    assert question == ["is there one about the bank?"]
    [view] = views(events)  # the app opens all the same
    assert [r["text"] for r in view["rows"]] == [
        "Call the bank",
        "Pay rent",
        "Pick up the parcel",
    ]
    assert said(events) == "Yes: call the bank, which is overdue."  # the model's
    # the model read the rows, numbered as on the screen, with no ids
    assert tool_contents(model_server) == [TODAY_DETAILS]
    assert "#" not in TODAY_DETAILS

    # from the next turn on the rows are shown from the view, as for any list
    model_server.script(reply("Ok."))
    turn(thread, db, "thanks")
    assert tool_contents(model_server) == [TODAY_SHOWN]


def test_a_question_after_a_click_reads_the_message_without_the_clicks_line(
    seeded, model_server, thread, db, question
):
    listed(model_server, thread, db)
    screen.screen_click(thread, "tab", "week", 1, db_path=db)
    model_server.script(
        final(tool_calls=[tool_call("list_reminders", {"date": TODAY})]),
        reply("No."),
    )
    turn(thread, db, "anything about milk?")
    assert question == ["what are my reminders today?", "anything about milk?"]
    assert user_contents(model_server)[-1].startswith("[On the screen:")


# ---------- more rows as the user scrolls ----------


def many(count):
    """`count` reminders due today, "Task 01" the earliest, ten minutes apart."""
    for i in range(count):
        add(f"Task {i + 1:02d}", TODAY, f"{8 + i // 6:02d}:{i % 6 * 10:02d}")


def test_more_reminders_come_in_their_order_and_a_change_lists_as_many_again(
    model_server, thread, db
):
    many(70)
    first = screen.screen_click(thread, "start", "reminders", None, db_path=db)
    assert (len(first.rows), first.total, first.more) == (25, 70, True)

    grown = screen.screen_click(thread, "more", None, 1, db_path=db)
    assert (grown.version, len(grown.rows), grown.total, grown.more) == (
        2,
        50,
        70,
        True,
    )
    assert grown.rows[:25] == first.rows
    assert [(row.n, row.text) for row in grown.rows[24:27]] == [
        (25, "Task 25"),
        (26, "Task 26"),
        (27, "Task 27"),
    ]
    assert screen_events(thread, db)[-1] == {"event": "more", "loaded": 50}
    screen.screen_window(thread, 30, 38, 2, db_path=db)

    # a change lists it again: as many rows as it held, the rows on the screen kept
    after = screen.screen_click(thread, "done", 40, 2, db_path=db)
    assert (len(after.rows), after.total, after.more) == (50, 69, True)
    assert after.row(40).text == "Task 41"
    assert after.page()["window"] == {"first": 30, "last": 38}
    model_server.script(reply("Ok."))
    turn(thread, db, "ok")
    shown = tool_contents(model_server)[-1]
    assert shown.startswith(
        "Reminders is open on the screen. The user is looking at a list of 50 "
        "reminders. Rows 30 to 38 are on their screen now:\n30. Task 30 | "
    )
    assert "\n38. Task 38 | " in shown and "Task 29" not in shown
    assert shown.endswith(
        "To change a reminder, give its number. The other rows are a scroll away: the "
        "user may name any of the 50 by its number."
    )


def test_a_reminders_list_stops_at_the_ceiling_and_at_its_end(thread, db, monkeypatch):
    many(40)
    screen.screen_click(thread, "start", "reminders", None, db_path=db)
    monkeypatch.setattr(app_view, "CEILING", 30)
    grown = screen.screen_click(thread, "more", None, 1, db_path=db)
    assert (len(grown.rows), grown.total, grown.more) == (30, 40, False)
    assert screen.screen_click(thread, "more", None, 2, db_path=db) == grown

    monkeypatch.setattr(app_view, "CEILING", 200)
    other = conversations.create_thread(db_path=db)
    screen.screen_click(other, "start", "reminders", None, db_path=db)
    end = screen.screen_click(other, "more", None, 1, db_path=db)
    assert (len(end.rows), end.more, end.rows[-1].text) == (40, False, "Task 40")


def test_a_refresh_keeps_the_first_row_on_the_screen_within_the_rows_left(
    model_server, thread, db
):
    many(12)
    screen.screen_click(thread, "start", "reminders", None, db_path=db)
    screen.screen_window(thread, 10, 12, 1, db_path=db)
    after = screen.screen_click(thread, "done", 12, 1, db_path=db)
    assert after.page()["window"] == {"first": 10, "last": 11}
    after = screen.screen_click(thread, "done", 11, after.version, db_path=db)
    assert after.page()["window"] == {"first": 10, "last": 10}
    after = screen.screen_click(thread, "done", 10, after.version, db_path=db)
    assert (len(after.rows), after.page()["window"]) == (9, {"first": 9, "last": 9})
