"""`screen`: Splash moves the island when the person asks, as their own clicks would:
back from the open email to its list, close the app, the list of one of its tabs. It
keeps nothing: it reads what is on the screen from the snapshot its reply was written
from, and says what it shows (``data["shown"]``), which the turn engine records and
sends the page as a ``show``; a close is the ``show`` with no app. Alone in its reply,
the turn ends on its one coded line, with no second model call.

The apps' providers are fakes (`test_snapshot.Shelf`), the model is scripted; no model
server, no network.
"""

import test_snapshot
from fake_model_server import final, reply, tool_call
from test_screen_context import results, ticked  # noqa: F401 (a fixture)
from test_snapshot import THREAD, screen, turn

from assistant import apps
from assistant.agent import engine, snapshot
from assistant.app_view import Ref, What
from assistant.tools import registry
from assistant.tools import screen as screen_tool
from assistant.tools.tool import ToolResult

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
    model_server.script(asked("back"))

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
    # alone in its reply: code ends the turn, and the model is not asked again
    assert said(events) == "Back to the list."
    assert len(model_server.chats) == 1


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


def test_close_closes_the_island_and_a_number_after_it_asks(
    model_server,
    db,
    shelves,
    ticked,  # noqa: F811
):
    model_server.script(
        asked("close"),
        final(tool_calls=[tool_call("tick", {"n": 1})]),
        reply("Which list do you mean?"),
    )

    events = turn(db, "close it", screen())

    [show] = shows(events)
    assert show == {"app": None, "open": None}
    assert said(events) == "Closed Reminders."
    assert results(db)[-1]["result"] == "Reminders is closed."
    assert len(model_server.chats) == 1
    # read back, a close is no part: there is nothing to "Show"
    [read_back] = engine.turns(THREAD, db_path=db)
    assert [p["type"] for p in read_back["parts"]] == ["text"]

    # a surface with no screen: after the close nothing is on it, so a number asks
    later = list(engine.run_turn(THREAD, "tick 1", surface="cli", db_path=db))

    assert ticked == []
    # no screen is kept with it: the close is still the chat's newest snapshot
    assert snapshot.last(THREAD, db_path=db).app is None
    assert snapshot.last(THREAD, db_path=db).source == "tool"
    assert results(db)[-1]["result"] == snapshot.NOTHING_OPENED.format(
        nouns="reminders", n=1, count="2 reminders", label="today"
    )
    newest = model_server.chats[1].json["messages"]
    assert [m for m in newest if m["role"] == "user"][-1]["content"] == "tick 1"
    assert said(later) == "Which list do you mean?"


# ---------- tab ----------


def test_tab_shows_the_first_batch_of_that_tabs_list(model_server, db, shelves):
    shelves["mail"].texts["m3"] = "Shop | Sale"
    model_server.script(asked("tab", tab="unread"))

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
    assert said(events) == "Switched to Unread."
    assert len(model_server.chats) == 1


def test_a_tab_is_named_by_its_name_in_any_case(model_server, db, shelves):
    model_server.script(asked("tab", tab=" UNREAD "))

    events = turn(db, "unread please", screen("mail", "mail", ("m1",), tab="all"))

    [show] = shows(events)
    assert show["what"]["tab"] == "unread"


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


# ---------- nothing on the screen ----------


def test_with_nothing_on_the_screen_it_is_on_the_menu_and_says_so(
    model_server, db, shelves
):
    model_server.script(asked("close"), reply("Nothing is open."))

    events = turn(db, "close it")  # the page's screen is null: nothing is open

    menu = [t["function"]["name"] for t in model_server.chats[0].json["tools"]]
    assert "screen" in menu  # the same menu on every request, the cached start kept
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
