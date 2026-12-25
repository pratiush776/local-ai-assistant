"""`screen`: Splash moves the island when the person asks, as their own clicks would:
back from the open email to its list, close the app, the list of one of its tabs, and
any app opened by its name, also with nothing open. A tab or an app is named as a
person names it. It keeps nothing: it reads what is on the screen from the snapshot its
reply was written from, and says what it shows (``data["shown"]``), which the turn
engine records and sends the page as a ``show``; a close is the ``show`` with no app.
Alone in its reply, the model is asked once more, its reply held back: one that asks
for no tool is dropped, and the turn ends on the step's one coded line.

The apps' providers are fakes (`test_snapshot.Shelf`), the model is scripted; no model
server, no network.
"""

import pytest
import test_snapshot
from fake_model_server import final, reply, tool_call, untimed
from test_screen_context import results, ticked  # noqa: F401 (a fixture)
from test_snapshot import THREAD, screen, turn

from assistant import apps, calendar_view, mail_view, reminders_view
from assistant.agent import engine, snapshot
from assistant.app_view import Ref, What
from assistant.tools import registry
from assistant.tools import screen as screen_tool
from assistant.tools.tool import Failure, ToolResult

shelves = test_snapshot.shelves  # the apps' providers, fakes
db = test_snapshot.db

MAIL = apps.APPS["mail"]


def email_open(what=None, open_id="m1"):
    """What the page sends while an email is open: the list it is on, no rows (the
    list is not in sight), and the email."""
    return {
        "app": "mail",
        "what": what or {"tab": "all"},
        "rows": [],
        "open": {"kind": "mail", "id": open_id},
    }


def said(events) -> str:
    return "".join(e.text for e in events if e.kind == "delta")


def shows(events):
    return [e.data for e in events if e.kind == "show"]


def asked(action, **more):
    return final(tool_calls=[tool_call("screen", {"action": action, **more})])


# ---------- back ----------


def test_back_with_an_email_open_shows_the_list_it_was_opened_from(
    model_server, db, shelves
):
    model_server.script(asked("back"), reply("Which one next?"))

    events = turn(db, "go back", email_open())

    # the page sent no rows while the email was open: the tab's first batch is read
    [show] = shows(events)
    assert show["app"] == "mail"
    assert show["what"] == {"tab": "all", "q": None, "label": "all"}
    assert show["open"] is None
    assert [(row["ref"]["id"], row["pos"]) for row in show["rows"]] == [
        ("m1", 1),
        ("m2", 2),
    ]
    kept = snapshot.last(THREAD, db_path=db)
    assert (kept.source, kept.open) == ("tool", None)
    assert kept.rows == ((Ref("mail", "m1"), 1), (Ref("mail", "m2"), 2))
    assert results(db)[-1]["result"] == "The list is showing again."
    assert said(events) == "Which one next?"
    assert len(model_server.chats) == 2


def test_back_to_a_list_splash_made_gives_that_lists_rows(
    model_server, db, shelves, monkeypatch
):
    made = {
        "app": "mail",
        "what": What(None, None, "emails from Lily"),
        "rows": [(Ref("mail", "m2"), 1), (Ref("mail", "m1"), 2)],
        "open": None,
    }
    real_run = registry.run

    def run(name, args):
        if name == "find_emails":
            return ToolResult("2 emails", {"shown": made})
        return real_run(name, args)

    monkeypatch.setattr(registry, "run", run)
    model_server.script(
        final(tool_calls=[tool_call("find_emails", {})]),
        reply("Two from Lily."),
        asked("back"),
    )
    [listed] = shows(turn(db, "anything from Lily?"))

    events = turn(db, "go back", email_open({"shown": listed["id"]}, "m1"))

    [show] = shows(events)
    assert show["what"] == {"tab": None, "q": None, "label": "emails from Lily"}
    assert [(row["ref"]["id"], row["pos"]) for row in show["rows"]] == [
        ("m2", 1),
        ("m1", 2),
    ]
    assert show["open"] is None


def test_back_with_nothing_open_says_so_and_the_model_answers(
    model_server, db, shelves
):
    model_server.script(asked("back"), reply("The list is already showing."))

    events = turn(db, "go back", screen("mail", "mail", ("m1", "m2"), tab="all"))

    last = results(db)[-1]
    assert last["is_error"]
    assert last["result"] == screen_tool.NOTHING_OPEN.format(noun="email")
    assert shows(events) == []
    assert said(events) == "The list is already showing."


# ---------- close ----------


def test_close_closes_the_island_and_a_number_still_names_the_list_in_view(
    model_server,
    db,
    shelves,
    ticked,  # noqa: F811
):
    model_server.script(
        asked("close"),
        reply("Out of your way."),
        final(tool_calls=[tool_call("tick", {"n": 1})]),
        reply("There you go."),
    )

    events = turn(db, "close it", screen())

    [show] = shows(events)
    assert show == {"app": None, "open": None}
    assert said(events) == "Out of your way."
    assert results(db)[-1]["result"] == "Reminders is closed."
    assert len(model_server.chats) == 2
    # read back, a close is no part: there is nothing to "Show"
    [read_back] = engine.turns(THREAD, db_path=db)
    assert [p["type"] for p in read_back["parts"]] == ["text"]

    # a surface with no screen: after the close nothing is on it
    later = list(engine.run_turn(THREAD, "tick 1", surface="cli", db_path=db))

    assert ticked == [Ref("reminder", "r1")]
    # no screen is kept with it: the close is still the chat's newest snapshot
    assert snapshot.last(THREAD, db_path=db).app is None
    assert snapshot.last(THREAD, db_path=db).source == "tool"
    newest = untimed(model_server.chats[2].json["messages"])
    assert [m for m in newest if m["role"] == "user"][-1]["content"] == "tick 1"
    assert said(later) == "There you go."


# ---------- tab ----------


def test_tab_shows_the_first_batch_of_that_tabs_list(model_server, db, shelves):
    shelves["mail"].texts["m3"] = "Shop | Sale"
    model_server.script(asked("tab", tab="unread"), reply("Two to read."))

    events = turn(db, "go to unread", email_open())

    [show] = shows(events)
    assert show["what"] == {"tab": "unread", "q": None, "label": "unread"}
    assert show["open"] is None
    # the fake's batch is two rows
    assert [(row["ref"]["id"], row["pos"]) for row in show["rows"]] == [
        ("m1", 1),
        ("m2", 2),
    ]
    assert results(db)[-1]["result"] == MAIL.shown(2, "unread")
    assert said(events) == "Two to read."
    assert len(model_server.chats) == 2


def test_a_tab_is_named_by_its_name_in_any_case(model_server, db, shelves):
    model_server.script(asked("tab", tab=" UNREAD "))

    events = turn(db, "unread please", screen("mail", "mail", ("m1",), tab="all"))

    [show] = shows(events)
    assert show["what"]["tab"] == "unread"


def tabs_of(view) -> dict:
    """An app's tabs as `screen` names them: each by its id, name and list's words."""
    names = view.APP.tabs
    return {tab: (tab, name, view.LABELS[tab]) for tab, name in names.items()}


@pytest.mark.parametrize(
    ("view", "said", "tab"),
    [
        (mail_view, "unread tabs", "unread"),
        (mail_view, "Unread", "unread"),
        (mail_view, "unread emails", "unread"),
        (mail_view, "the unread tab", "unread"),
        (mail_view, "the Unread ones", "unread"),
        (mail_view, "starred list", "starred"),
        (mail_view, "newest emails", "all"),
        (calendar_view, "this week", "week"),
        (calendar_view, "week", "week"),
        (calendar_view, "This Week tab", "week"),
        (calendar_view, "tomorrow", "tomorrow"),
        (reminders_view, "the done ones", "done"),
    ],
)
def test_a_tab_is_named_as_a_person_names_it(view, said, tab):
    assert screen_tool._named(said, tabs_of(view)) == {tab}


@pytest.mark.parametrize("said", ["spam", "tab", "the", "unread starred", "emails"])
def test_words_that_name_no_tab_name_none(said):
    assert screen_tool._named(said, tabs_of(mail_view)) == set()


def test_a_loosely_named_tab_is_switched_to(model_server, db, shelves):
    model_server.script(asked("tab", tab="unread tabs"))

    events = turn(db, "go to unread tabs", email_open())

    [show] = shows(events)
    assert show["what"]["tab"] == "unread"


def test_a_name_two_tabs_answer_to_is_refused_naming_the_tabs(
    model_server, db, shelves
):
    shelves["mail"].tabs = {"new": "New", "newest": "New list"}
    model_server.script(asked("tab", tab="new"), reply("Which one?"))

    events = turn(db, "go to new", screen("mail", "mail", ("m1",), tab="new"))

    last = results(db)[-1]
    assert last["is_error"]
    assert last["result"] == (
        '"new" names more than one tab of Mail. Its tabs: New, New list.'
    )
    assert shows(events) == []


def test_an_unknown_tab_names_the_tabs_there_are(model_server, db, shelves):
    model_server.script(asked("tab", tab="Spam"), reply("There is no Spam tab."))

    events = turn(db, "go to spam", email_open())

    last = results(db)[-1]
    assert last["is_error"]
    assert last["result"] == 'Mail has no tab called "Spam". Its tabs: All, Unread.'
    assert shows(events) == []


def test_an_app_with_no_tabs_says_so(model_server, db, shelves, monkeypatch):
    clock = test_snapshot.Shelf("clock", "reminder", {"r1": "Call the bank"})
    monkeypatch.setitem(apps.PROVIDERS, "clock", clock)
    model_server.script(asked("tab", tab="Today"), reply("The Clock has no tabs."))
    on_clock = {
        "app": "clock",
        "what": {"tab": None},
        "rows": [{"ref": {"kind": "reminder", "id": "r1"}, "pos": 1}],
    }

    turn(db, "go to today", on_clock)

    assert results(db)[-1]["result"] == "Clock has no tabs."


# ---------- open ----------


@pytest.fixture
def clock(monkeypatch):
    """Clock's provider, a fake with no tabs: one reminder still to come today."""
    shelf = test_snapshot.Shelf("clock", "reminder", {"r1": "Call the bank"})
    monkeypatch.setitem(apps.PROVIDERS, "clock", shelf)
    return shelf


def test_open_the_clock_with_nothing_on_the_screen(model_server, db, shelves, clock):
    model_server.script(asked("open", app="the clock"), reply("One left today."))

    events = turn(db, "open the clock")  # nothing is open

    [show] = shows(events)
    assert show["app"] == "clock"
    assert show["what"] == {"tab": None, "q": None, "label": "all"}  # the fake's
    assert [(row["ref"]["id"], row["pos"]) for row in show["rows"]] == [("r1", 1)]
    assert show["open"] is None
    assert results(db)[-1]["result"] == apps.APPS["clock"].shown(1, "all")
    assert said(events) == "One left today."
    assert len(model_server.chats) == 2
    assert snapshot.last(THREAD, db_path=db).app == "clock"


@pytest.mark.parametrize(
    ("app", "name", "tab"),
    [
        ("Mail", "mail", "all"),
        ("the mail app", "mail", "all"),
        ("my Reminders app", "reminders", "today"),
        ("REMINDERS", "reminders", "today"),
    ],
)
def test_open_shows_the_first_tab_of_the_app_named(
    model_server, db, shelves, app, name, tab
):
    model_server.script(asked("open", app=app))

    events = turn(db, "open it", screen())  # another list is open: it is left

    [show] = shows(events)
    assert (show["app"], show["what"]["tab"], show["open"]) == (name, tab, None)


def test_open_an_app_whose_list_is_empty_shows_it_empty(
    model_server, db, shelves, monkeypatch
):
    empty = test_snapshot.Shelf(
        "calendar", "event", {}, tabs={"today": "Today", "week": "This week"}
    )
    monkeypatch.setitem(apps.PROVIDERS, "calendar", empty)
    model_server.script(asked("open", app="Calendar"))

    events = turn(db, "open my calendar")

    [show] = shows(events)
    assert show["app"] == "calendar"
    assert show["what"] == {"tab": "today", "q": None, "label": "today"}
    assert show["rows"] == []
    # once the turn ended, the model reads it as the empty list it was
    kept = snapshot.last(THREAD, db_path=db)
    assert snapshot.line(kept) == (
        "[An empty list of events and reminders was shown here (today).]"
    )


def test_an_app_the_turn_has_just_put_on_the_screen_stays_as_it_is(
    model_server, db, shelves
):
    # "open my calendar for tomorrow": the day is looked up, then the app is opened
    model_server.script(
        asked("tab", tab="Week"),
        asked("open", app="Reminders"),
        asked("open", app="Mail"),
        reply("There you go."),
    )

    events = turn(db, "open my reminders for this week", screen(app="reminders"))

    # the week stays; another app opens
    assert [(s["app"], s["what"]["tab"]) for s in shows(events)] == [
        ("reminders", "week"),
        ("mail", "all"),
    ]
    assert results(db)[-2]["result"] == (
        "Reminders is open on the screen, showing what you just looked up."
    )


def test_an_unknown_app_is_refused_naming_the_apps(model_server, db, shelves):
    model_server.script(asked("open", app="Photos"), reply("There is no Photos app."))

    events = turn(db, "open photos")

    last = results(db)[-1]
    assert last["is_error"]
    assert last["result"] == (
        'There is no app called "Photos". The apps: Mail, Reminders, Calendar, Clock, '
        "Knowledge."
    )
    assert shows(events) == []


def test_open_with_no_app_says_which_to_name():
    with pytest.raises(Failure) as refused:
        screen_tool.move("open")
    assert str(refused.value) == (
        "Say which app in app: Mail, Reminders, Calendar, Clock, Knowledge."
    )


def test_an_empty_list_reads_as_empty_once_its_turn_ended():
    empty = snapshot.Snapshot(
        "s1", "tool", "c1", "mail", What("unread", None, "unread emails"), (), None
    )
    assert snapshot.line(empty) == (
        "[An empty list of emails was shown here (unread emails).]"
    )


# ---------- nothing on the screen ----------


def test_with_nothing_on_the_screen_it_says_so(model_server, db, shelves):
    model_server.script(asked("close"), reply("Nothing is open."))

    events = turn(db, "close it")  # the page's screen is null: nothing is open

    last = results(db)[-1]
    assert last["is_error"]
    assert last["result"] == screen_tool.NOTHING_ON_SCREEN
    assert shows(events) == []
    assert said(events) == "Nothing is open."


# ---------- it never asks; beside other requests ----------


def test_it_never_asks(model_server, db, shelves):
    assert not registry.get("screen").asks
    for action in ("back", "close", "tab"):
        assert not registry.asks("screen", {"action": action, "tab": "Unread"})
    model_server.script(asked("close"))

    events = turn(db, "close it", screen())

    assert not [e for e in events if e.kind == "approval_request"]


def test_beside_another_request_the_model_answers_from_both(
    model_server,
    db,
    shelves,
    ticked,  # noqa: F811
):
    model_server.script(
        final(
            tool_calls=[
                tool_call("tick", {"n": 1}),
                tool_call("screen", {"action": "close"}),
            ]
        ),
        reply("Ticked it and closed Reminders."),
    )

    events = turn(db, "tick the first and close it", screen())

    assert ticked == [Ref("reminder", "r1")]
    assert shows(events) == [{"app": None, "open": None}]
    assert said(events) == "Ticked it and closed Reminders."
    assert len(model_server.chats) == 2
