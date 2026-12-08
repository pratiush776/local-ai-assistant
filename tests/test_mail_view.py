"""The chat's mail view (`assistant.mail_view`), held by code: `find_emails` shows a
list, with its tab read from what it was asked, and tells the model only how many;
`read_email` and `mark_emails` take row numbers, resolved against the chat's view (a
number not on it is refused, and nothing is fetched); `screen` goes back to the list or
closes Mail, and code ends its turn with one line; the request builder shows the
current rows in place of the result that made them (a list the user asked for on the
screen is recorded as a `find_emails` request of the screen's), and the open email's
text from the view after them, retires older lists and every list once Mail is closed,
shows a list whose request a summary covers in front of the newest message, and puts a
click's line in front of the newest user message only; the web calls give the view
without ids (null once Mail is closed), and a click opens an email, goes back, closes
Mail, switches tab, searches or opens Mail with no model call; a row's sender is the
display name, else the address.

Against the Gmail double over a mailbox written per test (today pinned to 2026-11-28,
local time UTC). The model is scripted; every test has its own database.
"""

import json
import sys
import time
from contextlib import ExitStack
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from fake_model_server import final, reply, tool_call
from fastapi.testclient import TestClient

from assistant import app_view, mail_view, mcp
from assistant.agent import between_turns, engine, screen, security
from assistant.api import app as api
from assistant.api import runs
from assistant.context import builder
from assistant.conversations import record
from assistant.conversations import store as conversations
from assistant.events import Event
from assistant.mcp import demo, settings
from assistant.mcp.settings import Server
from assistant.mcp.shapers import gmail
from assistant.models import gateway
from assistant.tools import registry
from assistant.tools.tool import ToolResult
from gmail_double.mailbox import message_id

TODAY = "2026-11-28"


def _email(file_id: str, **fields) -> dict:
    return {
        "id": file_id,
        "timestamp": "2026-11-27T10:00:00",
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


MAILBOX = [
    _email(
        "hike",
        timestamp="2026-11-28T09:27:00",
        subject="Re: Hiking trip Saturday",
        body="Shall we meet at the trailhead at 8?",
        read=False,
    ),
    _email(
        "dinner",
        timestamp="2026-11-27T18:02:00",
        sender="Sarah Chen <sarah@example.com>",
        subject="Dinner next week?",
        body="Does Thursday work for you?",
        read=False,
        starred=True,
    ),
    _email(
        "bill",
        timestamp="2026-11-26T10:00:00",
        sender="billing@power.example",
        subject="Your bill",
        body="Your bill is ready.",
    ),
]
IDS = [message_id(i) for i in ("hike", "dinner", "bill")]
SHOWN = (
    "Mail is now open on the screen, showing 3 emails (the newest). The user can see "
    "them. Say one short line."
)
ROWS = (
    "1. Mark Davies | Re: Hiking trip Saturday | today 09:27 | unread\n"
    "2. Sarah Chen | Dinner next week? | yesterday 18:02 | unread | starred\n"
    "3. billing@power.example | Your bill | Thu 10:00"
)
HERE = "http://127.0.0.1:8000"


@pytest.fixture(autouse=True)
def _local_time_and_day(monkeypatch):
    """Today is `TODAY` and local time is UTC, for the test."""
    monkeypatch.setenv("ASSISTANT_TODAY", TODAY)
    zone = time.tzname
    monkeypatch.setenv("TZ", "UTC")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()
    assert time.tzname == zone


@pytest.fixture
def mail(tmp_path, monkeypatch):
    """The double over `MAILBOX`, connected for the test; each call the shaper makes
    through the hub is in `.calls`."""
    yield from _double(tmp_path, monkeypatch, MAILBOX)


def _double(tmp_path, monkeypatch, emails):
    """The double over `emails`, connected while the generator runs (a fixture's
    body); each call the shaper makes through the hub is in `.calls`."""
    path = tmp_path / "mailbox.json"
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
        calls = []
        real = hub.fetch

        def fetch(server_name, entry, arguments):
            calls.append(entry.name)
            return real(server_name, entry, arguments)

        monkeypatch.setattr(hub, "fetch", fetch)
        hub.calls = calls
        yield hub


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


def listed(model_server, thread, db):
    """A first turn that shows the newest emails (code writes its answer)."""
    model_server.script(final(tool_calls=[tool_call("find_emails", {})]))
    return turn(thread, db, "show me my mail")


def last_request(model_server):
    return model_server.chats[-1].json["messages"]


# ---------- the state ----------


TABS = [
    {"id": "all", "label": "All"},
    {"id": "unread", "label": "Unread"},
    {"id": "starred", "label": "Starred"},
]


def test_a_view_reads_back_as_kept_and_the_page_form_has_no_ids():
    row = mail_view.Row(1, "t-1", "Mark", "Hi", "9:27 AM", "today 09:27", True, False)
    opened = {"n": 1, "subject": "Hi", "messages": []}
    view = mail_view.View(
        3,
        "Latest",
        "the newest",
        "2026-11-28T00:00:00Z",
        (row,),
        tab="all",
        fence=["<rows>\n", "\n</rows>"],
        open=opened,
        open_text="Hi\n\nFrom: Mark\n> Hi.",
        open_fence=["<open>\n", "\n</open>"],
    )
    kept = mail_view.View.of(json.loads(json.dumps(view.data())))
    assert kept == view
    assert kept.row(1) == row
    assert kept.page() == {
        "app": "mail",
        "version": 3,
        "title": "Latest",
        "as_of": "2026-11-28T00:00:00Z",
        "filter": {"tab": "all", "search": None},
        "tabs": TABS,
        "rows": [
            {
                "n": 1,
                "sender": "Mark",
                "subject": "Hi",
                "when": "9:27 AM",
                "unread": True,
                "starred": False,
            }
        ],
        "more": False,
        "window": {"first": 1, "last": 1},
        "open": opened,
        "asking": None,
        "fetched_at": None,
    }


# ---------- find_emails ----------


def test_find_shows_a_new_view_and_tells_the_model_only_how_many(
    mail, model_server, thread, db
):
    events = listed(model_server, thread, db)

    [result] = [e for e in events if e.kind == "tool_result"]
    assert SHOWN in result.data["result"]
    assert "Shall we meet" not in result.data["result"]  # no email's text
    [view] = views(events)
    assert (view["version"], view["title"], view["open"], view["asking"]) == (
        1,
        "Latest",
        None,
        None,
    )
    assert [(r["n"], r["sender"], r["when"]) for r in view["rows"]] == [
        (1, "Mark Davies", "9:27 AM"),
        (2, "Sarah Chen", "Yesterday"),
        (3, "billing@power.example", "Thu"),
    ]
    assert [(r["unread"], r["starred"]) for r in view["rows"]] == [
        (True, False),
        (True, True),
        (False, False),
    ]
    assert not any(i in json.dumps(view) for i in IDS)
    assert (view["filter"], view["tabs"]) == ({"tab": "all", "search": None}, TABS)
    assert "total" not in view  # the search gives only an estimate of how many match
    # the next find is the next version
    model_server.script(
        final(tool_calls=[tool_call("find_emails", {"sender": "Sarah Chen"})]),
    )
    [again] = views(turn(thread, db, "anything from Sarah?"))
    assert (again["version"], again["title"], len(again["rows"])) == (
        2,
        "From Sarah Chen",
        1,
    )
    assert again["filter"] == {"tab": None, "search": None}


@pytest.mark.parametrize(
    ("message", "sender"),
    [
        (
            {
                "sender": "mark@example.com",
                "addressDisplayNames": [
                    {"displayName": "Owner", "emailAddress": "owner@example.com"},
                    {
                        "displayName": " Mark  Davies ",
                        "emailAddress": "Mark@Example.com",
                    },
                ],
            },
            "Mark Davies",
        ),
        (  # a name for another address only (a recipient's)
            {
                "sender": "billing@power.example",
                "addressDisplayNames": [
                    {"displayName": "Owner", "emailAddress": "owner@example.com"}
                ],
            },
            "billing@power.example",
        ),
        ({"sender": "billing@power.example"}, "billing@power.example"),
        ({}, "(no sender)"),
    ],
)
def test_a_rows_sender_is_the_display_name_from_the_from_header_else_the_address(
    message, sender
):
    assert gmail._sender(message) == sender


def test_the_page_and_the_model_read_the_same_sender_for_each_row(mail):
    screen = mail_view.Screen(None)
    with mail_view.held(screen):
        registry.run("find_emails", {})
    senders = [row["sender"] for row in screen.view.page()["rows"]]
    assert senders == ["Mark Davies", "Sarah Chen", "billing@power.example"]
    lines = [row.line() for row in screen.view.rows]
    assert [line.split(". ", 1)[1].split(" | ")[0] for line in lines] == senders
    assert "\n".join(lines) == ROWS


@pytest.mark.parametrize(
    ("arguments", "tab"),
    [
        ({}, "all"),
        ({"which": "all", "count": 3}, "all"),
        ({"which": "unread"}, "unread"),
        ({"which": "starred"}, "starred"),
        ({"label": "starred"}, "starred"),
        ({"label": "Starred", "include_promotions": True}, "starred"),
        ({"which": "unread", "sender": "Sarah Chen"}, None),
        ({"sender": "Sarah Chen"}, None),
        ({"include_promotions": True}, None),
        ({"words": "Thursday"}, None),
    ],
)
def test_the_lists_tab_is_read_from_what_find_emails_was_asked(mail, arguments, tab):
    screen = mail_view.Screen(None)
    with mail_view.held(screen):
        found = registry.run("find_emails", arguments)
    assert not found.failed
    assert screen.view is not None
    assert screen.view.page()["filter"] == {"tab": tab, "search": None}


def test_a_shown_list_ends_the_turn_with_a_line_code_writes_and_no_match_does_not(
    mail, model_server, thread, db
):
    events = listed(model_server, thread, db)

    assert len(model_server.chats) == 1  # the model is not asked again
    said = "".join(e.text for e in events if e.kind == "delta")
    assert said == "Here are your 3 latest emails."
    [done] = [e for e in events if e.kind == "done"]
    assert done.text == said and "stopped" not in done.data
    assert engine.turns(thread, db_path=db)[-1]["parts"] == [
        {"type": "text", "text": said}
    ]

    model_server.script(
        final(tool_calls=[tool_call("find_emails", {"sender": "Sarah Chen"})])
    )
    events = turn(thread, db, "anything from Sarah?")
    assert len(model_server.chats) == 2
    said = "".join(e.text for e in events if e.kind == "delta")
    assert said == "1 email from Sarah Chen is on the screen."

    model_server.script(
        final(tool_calls=[tool_call("find_emails", {"sender": "Nobody Known"})]),
        reply("Nothing from them."),
    )
    events = turn(thread, db, "anything from Nobody Known?")
    assert len(model_server.chats) == 4  # no match: the model answers
    assert "".join(e.text for e in events if e.kind == "delta") == (
        "Nothing from them."
    )


# ---------- the request builder ----------


def test_the_next_turn_reads_the_rows_and_an_older_list_is_retired(
    mail, model_server, thread, db
):
    listed(model_server, thread, db)
    model_server.script(reply("Sure."))
    turn(thread, db, "thanks")

    [shown] = [m for m in last_request(model_server) if m["role"] == "tool"]
    head, rest = shown["content"].split("\n", 1)
    assert head == builder.ROWS_HEAD.format(count="3 emails")
    assert rest.startswith("<untrusted_content source='find_emails'")
    assert ROWS in rest
    assert rest.endswith(builder.ROWS_TAIL)

    model_server.script(
        final(tool_calls=[tool_call("find_emails", {"which": "unread"})]),
        reply("Ok."),
    )
    turn(thread, db, "only the unread ones")
    turn(thread, db, "ok")
    older, newer = [m for m in last_request(model_server) if m["role"] == "tool"]
    assert older["content"] == builder.RETIRED_LIST
    assert "1. Mark Davies | Re: Hiking trip Saturday" in newer["content"]
    assert "Bill" not in newer["content"]


def test_a_turn_with_rows_on_the_screen_counts_as_having_read_email(
    mail, model_server, thread, db
):
    listed(model_server, thread, db)
    model_server.script(reply("Sure."))
    turn(thread, db, "thanks")
    entries = record.entries(thread, db_path=db)
    last_turn = [e for e in entries if e.turn_id == entries[-1].turn_id]
    assert engine._tainted(last_turn) == []
    assert engine._read_by(last_turn, entries) == ["find_emails"]


INVITE = final(
    tool_calls=[
        tool_call(
            "create_calendar_event",
            {"title": "Sync", "date": "2026-12-01", "participants": "pal@known.com"},
        )
    ]
)


def test_a_sensitive_action_in_a_later_turn_asks_with_the_email_warning(
    mail, model_server, thread, db, monkeypatch
):
    monkeypatch.setattr(
        security, "known_contacts", lambda: frozenset({"pal@known.com"})
    )
    # without a list on the screen, the invite to a contact carries no warning
    model_server.script(INVITE)
    plain = turn(conversations.create_thread(db_path=db), db, "invite my pal")
    assert plain[-1].kind == "approval_request"
    assert plain[-1].data["tainted"] is False

    listed(model_server, thread, db)
    model_server.script(INVITE)
    asked = turn(thread, db, "invite my pal")
    assert (asked[-1].kind, asked[-1].text) == (
        "approval_request",
        "create_calendar_event",
    )
    assert asked[-1].data["tainted"] is True
    assert asked[-1].data["decision"]["warning"] == security.TAINT_WARNINGS["email"]


def test_a_click_is_one_line_in_front_of_the_newest_user_message_only(
    mail, model_server, thread, db
):
    listed(model_server, thread, db)
    opened = screen.screen_click(thread, "open", 2, 1, db_path=db)
    assert isinstance(opened, mail_view.View)
    assert opened.open["n"] == 2
    model_server.script(reply("Sarah asks about Thursday."), reply("Ok."))
    turn(thread, db, "what does she want?")

    users = [m["content"] for m in last_request(model_server) if m["role"] == "user"]
    assert users == [
        "show me my mail",
        "[On the screen: the user opened email 2.]\nwhat does she want?",
    ]
    assert engine.history(thread, db_path=db)[2]["content"] == "what does she want?"

    screen.screen_click(thread, "open", 1, 1, db_path=db)
    screen.screen_click(thread, "back", None, 1, db_path=db)
    turn(thread, db, "fine")
    users = [m["content"] for m in last_request(model_server) if m["role"] == "user"]
    assert users == [
        "show me my mail",
        "what does she want?",  # its line is gone once a newer message came
        "[On the screen: the user went back to the list.]\nfine",  # the last click
    ]


def test_read_by_number_opens_it_and_the_model_reads_its_text_and_the_sentence(
    mail, model_server, thread, db
):
    listed(model_server, thread, db)
    model_server.script(
        final(tool_calls=[tool_call("read_email", {"number": 2})]),
        reply("She asks about Thursday."),
    )
    events = turn(thread, db, "what does Sarah say?")

    [view] = views(events)
    assert view["open"] == {
        "n": 2,
        "subject": "Dinner next week?",
        "messages": [
            {
                "who": "Sarah Chen",
                "when": "Yesterday, 6:02 PM",
                "text": "Does Thursday work for you?",
            }
        ],
    }
    assert view["version"] == 1  # the same list
    rows, tool = [m for m in last_request(model_server) if m["role"] == "tool"]
    assert "> Does Thursday work for you?" in tool["content"]
    assert tool["content"].endswith(f"\n{builder.OPENED_EMAIL}")
    assert "</untrusted_content" in tool["content"].removesuffix(builder.OPENED_EMAIL)
    # in the turn that opened it, its result is its text: the view's copy is not added
    assert rows["content"].endswith(builder.ROWS_TAIL)
    assert "Does Thursday" not in rows["content"]


OPEN_HEAD = builder.OPEN_EMAIL_HEAD.format(n=2)
TEXT = "> Does Thursday work for you?"


def tool_contents(model_server):
    return [m["content"] for m in last_request(model_server) if m["role"] == "tool"]


def user_contents(model_server):
    return [m["content"] for m in last_request(model_server) if m["role"] == "user"]


def test_an_email_the_model_opened_is_read_from_the_view_on_every_later_turn(
    mail, model_server, thread, db
):
    listed(model_server, thread, db)
    model_server.script(
        final(tool_calls=[tool_call("read_email", {"number": 2})]),
        reply("Email 2 is open."),
        reply("Sarah asks whether Thursday works."),
        reply("You're welcome."),
    )
    turn(thread, db, "open 2")
    turn(thread, db, "summarize it")

    shown, stub = tool_contents(model_server)
    assert stub.startswith(builder.STUB_OPENING)  # the result itself is short now
    assert TEXT not in stub
    rows, text = shown.split(f"\n\n{OPEN_HEAD}\n", 1)
    assert rows.startswith(builder.ROWS_HEAD.format(count="3 emails"))
    assert rows.endswith(builder.ROWS_TAIL)
    assert text.startswith("<untrusted_content source='read_email'")
    assert TEXT in text
    fenced, tail = text.rsplit("\n", 1)
    assert "</untrusted_content" in fenced.split(TEXT, 1)[1]
    assert tail == builder.OPEN_EMAIL_TAIL
    assert user_contents(model_server)[-1] == "summarize it"

    turn(thread, db, "thanks")
    later, _ = tool_contents(model_server)
    assert later == shown  # the same text and the same fence on a later turn


def test_after_the_user_opens_an_email_its_text_is_in_view_with_no_tool_call(
    mail, model_server, thread, db
):
    listed(model_server, thread, db)
    screen.screen_click(thread, "open", 2, 1, db_path=db)
    kept = screen.view_of(thread, db)
    assert kept.open_text is not None and TEXT in kept.open_text
    assert kept.open_fence[0].startswith("<untrusted_content source='read_email'")
    model_server.script(reply("Sarah asks whether Thursday works for you."))
    events = turn(thread, db, "what does it say?")

    assert not [e for e in events if e.kind == "tool_call"]
    [shown] = tool_contents(model_server)
    assert f"{builder.ROWS_TAIL}\n\n{OPEN_HEAD}\n<untrusted_content" in shown
    assert TEXT in shown
    assert shown.endswith(builder.OPEN_EMAIL_TAIL)
    assert user_contents(model_server)[-1] == (
        "[On the screen: the user opened email 2.]\nwhat does it say?"
    )


def test_the_open_email_leaves_the_models_view_on_back_and_on_a_new_list(
    mail, model_server, thread, db
):
    listed(model_server, thread, db)
    screen.screen_click(thread, "open", 2, 1, db_path=db)
    model_server.script(reply("Ok."), reply("Ok."))
    turn(thread, db, "hm")
    assert OPEN_HEAD in tool_contents(model_server)[0]

    back = screen.screen_click(thread, "back", None, 1, db_path=db)
    assert (back.open, back.open_text, back.open_fence) == (None, None, None)
    turn(thread, db, "and now?")
    assert "Does Thursday" not in json.dumps(last_request(model_server))

    screen.screen_click(thread, "open", 2, 1, db_path=db)
    model_server.script(
        final(tool_calls=[tool_call("find_emails", {"which": "unread"})]),
        reply("Ok."),
    )
    turn(thread, db, "only the unread ones")
    turn(thread, db, "ok")
    assert screen.view_of(thread, db).open_text is None
    assert "Does Thursday" not in json.dumps(last_request(model_server))


def test_a_turn_with_an_email_open_counts_as_having_read_it(
    mail, model_server, thread, db
):
    def read_in_last_turn():
        entries = record.entries(thread, db_path=db)
        own = [e for e in entries if e.turn_id == entries[-1].turn_id]
        assert engine._tainted(own) == []  # nothing ran in it
        return engine._read_by(own, entries)

    listed(model_server, thread, db)
    screen.screen_click(thread, "open", 2, 1, db_path=db)
    model_server.script(reply("Sure."), reply("Ok."))
    turn(thread, db, "thanks")
    assert read_in_last_turn() == ["find_emails", "read_email"]

    screen.screen_click(thread, "back", None, 1, db_path=db)
    turn(thread, db, "ok")
    assert read_in_last_turn() == ["find_emails"]


@pytest.mark.parametrize("number", [7, 0])
def test_a_number_not_on_the_screen_is_refused_and_nothing_is_fetched(
    mail, model_server, thread, db, number
):
    listed(model_server, thread, db)
    before = list(mail.calls)
    model_server.script(
        final(tool_calls=[tool_call("read_email", {"number": number})]),
        reply("There is no such email."),
    )
    events = turn(thread, db, "open it")

    [result] = [e for e in events if e.kind == "tool_result"]
    assert not result.data["ok"]
    assert (
        f"There is no email {number}. The list on the screen has 3 emails."
        in result.data["result"]
    )
    assert mail.calls == before
    assert views(events) == []


def test_without_a_list_on_the_screen_a_number_is_refused(mail):
    screen = mail_view.Screen(None)
    with mail_view.held(screen):
        result = registry.run("read_email", {"number": 1})
    assert result.failed
    assert str(result) == (
        "There is no email 1. There is no list of emails on the screen."
    )
    assert not mail.calls


# ---------- screen ----------


def test_screen_sits_after_read_email_with_its_sampled_wording(mail):
    names = [entry["function"]["name"] for entry in registry.menu()]
    assert names.index("screen") == names.index("read_email") + 1
    [entry] = registry.menu(["screen"])
    assert entry["function"]["description"] == (
        "Move around the app that is open on the screen, when the user asks: back = "
        "leave the open item and go back to its list; close = close the app. It only "
        "changes what is shown. To show emails use find_emails; to open one use "
        "read_email."
    )
    assert entry["function"]["parameters"] == {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["back", "close"],
                "description": "back = from the open item to the list; close = close "
                "the app.",
            },
        },
        "required": ["action"],
    }
    tool = registry.get("screen")
    assert (tool.asks, tool.outside_text, tool.sensitive) == (False, False, False)


def said(events):
    return "".join(e.text for e in events if e.kind == "delta")


def test_screen_back_leaves_the_open_email_and_code_ends_the_turn(
    mail, model_server, thread, db
):
    listed(model_server, thread, db)
    screen.screen_click(thread, "open", 2, 1, db_path=db)
    calls, fetched = len(model_server.chats), list(mail.calls)
    model_server.script(final(tool_calls=[tool_call("screen", {"action": "back"})]))
    events = turn(thread, db, "go back")

    assert len(model_server.chats) == calls + 1  # the model is not asked for words
    assert mail.calls == fetched  # nothing fetched, nothing changed in Gmail
    [result] = [e for e in events if e.kind == "tool_result"]
    assert (result.data["result"], result.data["ok"]) == (
        "The list is showing again.",
        True,
    )
    [view] = views(events)
    assert (view["version"], view["open"], len(view["rows"])) == (1, None, 3)
    kept = screen.view_of(thread, db)
    assert (kept.open, kept.open_text, kept.open_fence) == (None, None, None)
    assert said(events) == "Back to the list."
    [done] = [e for e in events if e.kind == "done"]
    assert done.text == "Back to the list." and "stopped" not in done.data
    assert not [e for e in events if e.kind == "approval_request"]

    model_server.script(reply("Ok."))
    turn(thread, db, "fine")
    assert "Does Thursday" not in json.dumps(last_request(model_server))


def test_screen_close_ends_the_view_and_code_ends_the_turn(
    mail, model_server, thread, db
):
    listed(model_server, thread, db)
    screen.screen_click(thread, "open", 2, 1, db_path=db)
    calls, fetched = len(model_server.chats), list(mail.calls)
    model_server.script(final(tool_calls=[tool_call("screen", {"action": "close"})]))
    events = turn(thread, db, "close my emails")

    assert len(model_server.chats) == calls + 1
    assert mail.calls == fetched  # nothing archived, nothing fetched
    [result] = [e for e in events if e.kind == "tool_result"]
    assert (result.data["result"], result.data["ok"]) == ("Mail is closed.", True)
    assert views(events) == [None]
    [event] = [e for e in events if e.kind == "view"]
    assert runs._messages(event) == [("view", {"view": None})]
    assert said(events) == "Closed Mail."
    assert screen.view_of(thread, db) is None

    # no rows and no open text for the model; a number names nothing
    model_server.script(
        final(tool_calls=[tool_call("read_email", {"number": 1})]),
        reply("Mail is closed."),
    )
    events = turn(thread, db, "open the first one")
    [refused] = [e for e in events if e.kind == "tool_result"]
    assert (refused.data["result"], refused.data["ok"]) == (
        "There is no email 1. There is no list of emails on the screen.",
        False,
    )
    assert mail.calls == fetched
    request = json.dumps(last_request(model_server))
    assert "Mark Davies" not in request and "Does Thursday" not in request
    assert tool_contents(model_server)[0] == builder.RETIRED_LIST
    entries = record.entries(thread, db_path=db)
    assert engine._read_by([], entries) == []  # nothing of a stranger's on the screen

    # Mail opens again, its version counting on from the one closed
    started = screen.screen_click(thread, "start", None, None, db_path=db)
    assert isinstance(started, mail_view.View) and started.version == 2


@pytest.mark.parametrize(
    ("with_list", "action", "refused"),
    [
        (True, "back", "No email is open. The list is already showing."),
        (False, "back", "Nothing is open on the screen."),
        (False, "close", "Nothing is open on the screen."),
        (True, "jump", "action is one of back, close."),
    ],
)
def test_screen_refuses_what_is_not_on_the_screen_and_the_model_answers(
    mail, model_server, thread, db, with_list, action, refused
):
    if with_list:
        listed(model_server, thread, db)
    model_server.script(
        final(tool_calls=[tool_call("screen", {"action": action})]),
        reply("There is nothing to go back from."),
    )
    events = turn(thread, db, "go back")

    [result] = [e for e in events if e.kind == "tool_result"]
    assert (result.data["result"], result.data["ok"]) == (refused, False)
    assert views(events) == []
    assert said(events) == "There is nothing to go back from."  # the model's words


# ---------- mark_emails ----------


def test_marking_by_number_asks_marks_the_row_and_a_yes_updates_it(
    mail, model_server, thread, db
):
    listed(model_server, thread, db)
    model_server.script(
        final(
            tool_calls=[
                tool_call(
                    "mark_emails",
                    {"numbers": [1], "action": "star", "sender": "ignored"},
                )
            ]
        )
    )
    events = turn(thread, db, "star the first one")

    kinds = [e.kind for e in events]
    assert kinds[-2:] == ["view", "approval_request"]
    assert views(events)[-1]["asking"] == 1
    decision = events[-1].data["decision"]
    assert decision["title"] == "Star this email?"
    assert [(r["label"], r["value"]) for r in decision["rows"]] == [
        ("Email", "1 · Re: Hiking trip Saturday"),
        ("From", "Mark Davies"),
    ]

    model_server.script(reply("Starred."))
    answered = list(
        engine.resolve_approval(thread, events[-1].data["request_id"], True, db_path=db)
    )
    [after] = views(answered)
    assert after["asking"] is None
    assert [r["starred"] for r in after["rows"]] == [True, True, False]
    [result] = [e for e in answered if e.kind == "tool_result"]
    assert (
        "Starred: 1 email:\n- Mark Davies: Re: Hiking trip Saturday (email 1)"
        in (result.data["result"])
    )
    assert IDS[0] not in result.data["result"]


def test_a_no_or_a_new_message_clears_the_asked_row(mail, model_server, thread, db):
    listed(model_server, thread, db)
    ask = final(
        tool_calls=[tool_call("mark_emails", {"numbers": [2], "action": "read"})]
    )
    model_server.script(ask)
    asked = turn(thread, db, "mark the second read")
    model_server.script(reply("Left it."))
    declined = list(
        engine.resolve_approval(thread, asked[-1].data["request_id"], False, db_path=db)
    )
    assert views(declined)[-1]["asking"] is None
    assert views(declined)[-1]["rows"][1]["unread"] is True  # nothing changed

    model_server.script(ask, reply("Never mind."))
    turn(thread, db, "mark the second read")
    moved_on = turn(thread, db, "actually, never mind")
    assert views(moved_on)[0]["asking"] is None
    assert moved_on[0].kind == "view"


def test_a_number_not_on_the_list_is_refused_before_anything_is_asked(mail):
    screen = mail_view.Screen(None)
    with mail_view.held(screen):
        refused = registry.check("mark_emails", {"numbers": [4], "action": "star"})
    assert refused == (
        "There is no email 4. There is no list of emails on the screen. Nothing was "
        "changed."
    )


# ---------- the numbers of one reply ----------


def emails_asked_about(events):
    """The `Email` rows of the question `events` ended with."""
    rows = events[-1].data["decision"]["rows"]
    return [row["value"] for row in rows if row["label"] == "Email"]


def mailbox_flags():
    """Each email's (unread, starred), by subject, as Gmail has them now."""
    screen = mail_view.Screen(None)
    with mail_view.held(screen):
        registry.run("find_emails", {})
    return {row.subject: (row.unread, row.starred) for row in screen.view.rows}


@pytest.mark.parametrize(
    ("first", "second"), [(True, True), (True, False), (False, True)]
)
def test_numbers_in_one_reply_name_the_emails_of_the_list_the_model_saw(
    mail, model_server, thread, db, first, second
):
    listed(model_server, thread, db)  # 1. the hike, 2. the dinner, 3. the bill
    model_server.script(
        final(
            tool_calls=[
                tool_call("mark_emails", {"numbers": [3], "action": "star"}),
                tool_call("find_emails", {"which": "starred"}),
                tool_call("mark_emails", {"numbers": [1], "action": "read"}),
            ]
        )
    )
    events = turn(thread, db, "star the bill, show the starred, mark the first read")
    assert emails_asked_about(events) == ["3 · Your bill"]

    events = list(
        engine.resolve_approval(
            thread, events[-1].data["request_id"], first, db_path=db
        )
    )
    # another list is on the screen since, with another email first: 1 is still the
    # hike, which that list does not show
    assert events[-1].kind == "approval_request"
    assert [r["subject"] for r in views(events)[-1]["rows"]] == (
        ["Dinner next week?", "Your bill"] if first else ["Dinner next week?"]
    )
    assert emails_asked_about(events) == ["Re: Hiking trip Saturday"]

    # the reply's list was shown, but it is a look-up that ran without asking: in every
    # case the model answers
    calls = len(model_server.chats)
    model_server.script(reply("Left it." if not (first and second) else "Done both."))
    after = list(
        engine.resolve_approval(
            thread, events[-1].data["request_id"], second, db_path=db
        )
    )
    assert len(model_server.chats) == calls + 1
    assert said(after) == ("Left it." if not (first and second) else "Done both.")
    flags = mailbox_flags()
    assert flags["Your bill"] == (False, first)
    assert flags["Re: Hiking trip Saturday"] == (not second, False)
    assert flags["Dinner next week?"] == (True, True)  # never named: untouched


def test_read_email_opens_the_email_the_model_saw_at_its_place_on_the_list_now(
    mail, model_server, thread, db
):
    listed(model_server, thread, db)
    model_server.script(
        final(
            tool_calls=[
                tool_call("find_emails", {"which": "starred"}),
                tool_call("read_email", {"number": 2}),
            ]
        )
    )
    events = turn(thread, db, "show the starred ones and open the dinner email")

    read = [e for e in events if e.kind == "tool_result"][1]
    assert read.data["ok"] is True and "Does Thursday work" in read.data["result"]
    kept = screen.view_of(thread, db)
    assert [row.subject for row in kept.rows] == ["Dinner next week?"]
    assert (kept.open["n"], kept.open["subject"]) == (1, "Dinner next week?")


def test_an_email_a_number_named_that_the_list_now_leaves_out_is_refused_by_subject(
    mail, model_server, thread, db
):
    listed(model_server, thread, db)
    before = len(mail.calls)
    model_server.script(
        final(
            tool_calls=[
                tool_call("find_emails", {"which": "starred"}),
                tool_call("read_email", {"number": 1}),
            ]
        ),
        reply("The hike email is not on the list now."),
    )
    events = turn(thread, db, "show the starred ones and open the first")

    read = [e for e in events if e.kind == "tool_result"][1]
    assert (read.data["result"], read.data["ok"]) == (
        '"Re: Hiking trip Saturday" is no longer on the list.',
        False,
    )
    assert "get_thread" not in mail.calls[before:]  # nothing was opened
    assert screen.view_of(thread, db).open is None


def gone_from_gmail(mail, monkeypatch, thread_id):
    """From now on Gmail no longer has the conversation `thread_id`: a call about it
    is answered as Google answers an unknown id."""
    fetch = mail.fetch

    def without(server_name, entry, arguments):
        if arguments.get("threadId") == thread_id:
            arguments = {**arguments, "threadId": "gone"}
        return fetch(server_name, entry, arguments)

    monkeypatch.setattr(mail, "fetch", without)


def test_an_email_a_number_named_that_gmail_no_longer_has_by_its_turn_is_named(
    mail, model_server, thread, db, monkeypatch
):
    listed(model_server, thread, db)  # 1. the hike, 2. the dinner, 3. the bill
    model_server.script(
        final(
            tool_calls=[
                tool_call("mark_emails", {"numbers": [3], "action": "star"}),
                tool_call("mark_emails", {"numbers": [1], "action": "read"}),
            ]
        )
    )
    events = turn(thread, db, "star the bill and mark the first read")
    gone_from_gmail(mail, monkeypatch, screen.view_of(thread, db).rows[0].thread_id)
    model_server.script(reply("The hike email is gone."))

    after = list(
        engine.resolve_approval(thread, events[-1].data["request_id"], True, db_path=db)
    )

    refused = [e for e in after if e.kind == "tool_result"][-1]
    assert (refused.data["result"], refused.data["ok"]) == (
        '"Re: Hiking trip Saturday" is no longer in Gmail. Nothing was changed.',
        False,
    )
    assert "approval_request" not in [e.kind for e in after]
    flags = mailbox_flags()
    assert flags["Your bill"] == (False, True)
    assert flags["Re: Hiking trip Saturday"] == (True, False)  # nothing else touched
    assert flags["Dinner next week?"] == (True, True)


def test_read_email_names_an_email_gmail_no_longer_has_by_its_subject(
    mail, model_server, thread, db, monkeypatch
):
    listed(model_server, thread, db)
    gone_from_gmail(mail, monkeypatch, screen.view_of(thread, db).rows[0].thread_id)
    model_server.script(
        final(tool_calls=[tool_call("read_email", {"number": 1})]),
        reply("That email is gone."),
    )
    events = turn(thread, db, "open the first")

    read = next(e for e in events if e.kind == "tool_result")
    assert (read.data["result"], read.data["ok"]) == (
        '"Re: Hiking trip Saturday" is no longer in Gmail: it could not be opened.',
        False,
    )
    assert screen.view_of(thread, db).open is None


# ---------- a list to see, or a question about it ----------

DETAILS = (
    "1. Mark Davies | Re: Hiking trip Saturday | today 09:27 | unread\n"
    "   > Shall we meet at the trailhead at 8?\n"
    "2. Sarah Chen | Dinner next week? | yesterday 18:02 | unread | starred\n"
    "   > Does Thursday work for you?\n"
    "3. billing@power.example | Your bill | Thu 10:00\n"
    "   > Your bill is ready."
)


def test_a_question_about_the_list_reads_the_rows_and_previews_inside_the_fence(
    mail, model_server, thread, db, monkeypatch
):
    read = []

    def asked(message, **_):
        read.append(message)
        return "question"

    monkeypatch.setattr(screen, "show_or_question", asked)
    model_server.script(
        final(tool_calls=[tool_call("find_emails", {})]),
        reply("Yes, about dinner next week."),
    )
    events = turn(thread, db, "did Sarah email me?")

    assert read == ["did Sarah email me?"]
    assert [r["subject"] for r in views(events)[-1]["rows"]][1] == "Dinner next week?"
    assert said(events) == "Yes, about dinner next week."
    [found] = [e for e in events if e.kind == "tool_result"]
    assert found.data["untrusted"] is True  # a stranger's text, read as today
    [content] = [
        m["content"]
        for m in last_request(model_server)
        if m.get("tool_name") == "find_emails"
    ]
    # the rows and previews inside the fence, the lines around them outside it, and no
    # ids
    head = "Mail is now open on the screen, showing 3 emails (the newest):"
    assert content.startswith(f"{head}\n<untrusted_content source='find_emails'")
    assert content.endswith(f"\n{builder.LIST_ANSWER_TAIL}")
    inside = content.index(DETAILS)
    assert content.index("<untrusted_content") < inside
    assert inside < content.index("</untrusted_content")
    assert not any(i in content for i in IDS)

    # from the next turn on the rows are shown from the view, as for any list
    model_server.script(reply("Ok."))
    turn(thread, db, "thanks")
    [content] = [
        m["content"]
        for m in last_request(model_server)
        if m.get("tool_name") == "find_emails"
    ]
    assert "trailhead" not in content and ROWS in content


def test_a_list_of_mail_only_to_see_is_shown_and_code_ends_the_turn(
    mail, model_server, thread, db, monkeypatch
):
    read = []
    monkeypatch.setattr(
        screen, "show_or_question", lambda message, **_: read.append(message) or "show"
    )
    events = listed(model_server, thread, db)

    assert read == ["show me my mail"]
    assert len(model_server.chats) == 1  # code wrote the answer
    [found] = [e for e in events if e.kind == "tool_result"]
    assert found.data["result"] == SHOWN  # how many, never the rows
    replies = [e for e in record.entries(thread, db_path=db) if e.kind == "assistant"]
    assert said(events) == replies[-1].payload["text"] != ""


# ---------- the web calls ----------


@pytest.fixture
def client(db, monkeypatch):
    """The app, its start-up not run (the door stays the test's), with no read-ahead."""
    monkeypatch.setattr(engine, "read_ahead", lambda *a, **k: True)
    app = api.create_app(db_path=db, web_dist=db.parent / "none")
    return TestClient(app, base_url=HERE)


def test_the_view_calls_answer_with_their_codes_and_no_ids(
    mail, model_server, thread, db, client
):
    url = f"/v0/threads/{thread}/view"
    assert client.get(f"/v0/threads/{thread}").json()["view"] is None
    assert client.post(url, json={"action": "back", "version": 1}).status_code == 404
    listed(model_server, thread, db)

    assert client.post(url, json={"action": "jump", "version": 1}).status_code == 422
    stale = client.post(url, json={"action": "open", "row": 1, "version": 9})
    assert (stale.status_code, stale.json()) == (409, {"error": "stale"})
    missing = client.post(url, json={"action": "open", "row": 9, "version": 1})
    assert missing.status_code == 422

    model_calls = len(model_server.chats)
    opened = client.post(url, json={"action": "open", "row": 2, "version": 1})
    assert opened.status_code == 200
    assert opened.json()["view"]["open"]["n"] == 2
    assert len(model_server.chats) == model_calls  # no model call
    read = client.get(f"/v0/threads/{thread}").json()
    assert read["view"] == opened.json()["view"]
    assert not any(i in json.dumps(read) for i in IDS)
    [click] = [
        e
        for e in record.entries(thread, db_path=db)
        if e.kind == "note" and e.payload["what"] == builder.SCREEN_EVENT
    ]
    assert click.payload["data"] == {"event": "opened", "n": 2}

    model_server.script(
        final(tool_calls=[tool_call("mark_emails", {"numbers": [1], "action": "read"})])
    )
    turn(thread, db, "mark the first read")
    busy = client.post(url, json={"action": "back", "version": 1})
    assert (busy.status_code, busy.json()) == (409, {"error": "busy"})


def screen_events(thread, db):
    return [
        e.payload["data"]
        for e in record.entries(thread, db_path=db)
        if e.kind == "note" and e.payload["what"] == builder.SCREEN_EVENT
    ]


def test_the_user_opens_mail_switches_tab_and_searches_with_no_model_call(
    mail, model_server, thread, db, client
):
    url = f"/v0/threads/{thread}/view"
    tab = client.post(url, json={"action": "tab", "tab": "unread", "version": 1})
    assert tab.status_code == 404  # no view yet

    started = client.post(url, json={"action": "start"})
    assert started.status_code == 200
    view = started.json()["view"]
    assert (view["version"], view["title"], view["filter"], view["tabs"]) == (
        1,
        "Latest",
        {"tab": "all", "search": None},
        TABS,
    )
    assert [r["sender"] for r in view["rows"]] == [
        "Mark Davies",
        "Sarah Chen",
        "billing@power.example",
    ]
    again = client.post(url, json={"action": "start"})
    assert (again.status_code, again.json()) == (409, {"error": "stale"})

    switched = client.post(url, json={"action": "tab", "tab": "unread", "version": 1})
    assert switched.status_code == 200
    view = switched.json()["view"]
    assert (view["version"], view["title"], view["filter"], view["open"]) == (
        2,
        "Unread",
        {"tab": "unread", "search": None},
        None,
    )
    assert [r["sender"] for r in view["rows"]] == ["Mark Davies", "Sarah Chen"]

    client.post(url, json={"action": "open", "row": 1, "version": 2})
    searched = client.post(
        url, json={"action": "search", "query": "  Thursday ", "version": 2}
    )
    assert searched.status_code == 200
    view = searched.json()["view"]
    assert (view["version"], view["filter"], view["open"]) == (
        3,
        {"tab": None, "search": "Thursday"},
        None,  # a new list: nothing open
    )
    assert [r["subject"] for r in view["rows"]] == ["Dinner next week?"]

    assert len(model_server.chats) == 0  # no model call
    read = client.get(f"/v0/threads/{thread}").json()
    assert read["view"] == view
    assert not any(i in json.dumps(read) for i in IDS)
    assert screen_events(thread, db) == [
        {"event": "start"},
        {"event": "tab", "tab": "unread", "label": "Unread"},
        {"event": "opened", "n": 1},
        {"event": "search", "query": "Thursday"},
    ]


def test_the_list_clicks_answer_with_their_codes(
    mail, model_server, thread, db, client
):
    url = f"/v0/threads/{thread}/view"
    listed(model_server, thread, db)

    def post(body):
        answer = client.post(url, json=body)
        return answer.status_code, answer.json()

    assert post({"action": "tab", "tab": "important", "version": 1}) == (
        422,
        {"error": "tab"},
    )
    assert post({"action": "tab", "version": 1}) == (422, {"error": "tab"})
    assert post({"action": "search", "query": "  ", "version": 1}) == (
        422,
        {"error": "query"},
    )
    assert post({"action": "search", "version": 1}) == (422, {"error": "query"})
    assert post({"action": "tab", "tab": "unread"}) == (422, {"error": "click"})
    assert post({"action": "tab", "tab": "unread", "version": 9}) == (
        409,
        {"error": "stale"},
    )
    assert post({"action": "search", "query": "x", "version": 9}) == (
        409,
        {"error": "stale"},
    )
    assert post({"action": "start"}) == (409, {"error": "stale"})  # a view exists
    gone = client.post("/v0/threads/nobody/view", json={"action": "start"})
    assert gone.status_code == 404

    model_server.script(
        final(tool_calls=[tool_call("mark_emails", {"numbers": [1], "action": "read"})])
    )
    turn(thread, db, "mark the first read")
    assert post({"action": "tab", "tab": "unread", "version": 1}) == (
        409,
        {"error": "busy"},
    )
    assert post({"action": "search", "query": "x", "version": 1}) == (
        409,
        {"error": "busy"},
    )
    assert screen_events(thread, db) == []  # nothing refused was recorded


def test_the_user_closes_mail_and_the_chat_has_no_view(
    mail, model_server, thread, db, client
):
    url = f"/v0/threads/{thread}/view"
    assert client.post(url, json={"action": "close", "version": 1}).status_code == 404
    listed(model_server, thread, db)
    client.post(url, json={"action": "open", "row": 2, "version": 1})

    def post(body):
        answer = client.post(url, json=body)
        return answer.status_code, answer.json()

    assert post({"action": "close"}) == (422, {"error": "click"})  # no version
    assert post({"action": "close", "version": 9}) == (409, {"error": "stale"})
    calls = len(model_server.chats)
    assert post({"action": "close", "version": 1}) == (200, {"view": None})
    assert len(model_server.chats) == calls  # no model call
    assert client.get(f"/v0/threads/{thread}").json()["view"] is None
    assert post({"action": "close", "version": 1})[0] == 404
    assert post({"action": "back", "version": 1})[0] == 404
    assert post({"action": "open", "row": 1, "version": 1})[0] == 404
    assert screen_events(thread, db)[-1] == {"event": "closed"}

    model_server.script(reply("Mail is closed."))
    turn(thread, db, "what was that email?")
    assert user_contents(model_server)[-1] == (
        "[On the screen: the user closed Mail.]\nwhat was that email?"
    )
    request = json.dumps(last_request(model_server))
    assert "Mark Davies" not in request and "Does Thursday" not in request
    assert tool_contents(model_server) == [builder.RETIRED_LIST]

    started = post({"action": "start"})
    assert started[0] == 200
    assert (started[1]["view"]["version"], len(started[1]["view"]["rows"])) == (2, 3)

    model_server.script(
        final(tool_calls=[tool_call("mark_emails", {"numbers": [1], "action": "read"})])
    )
    turn(thread, db, "mark the first read")
    assert post({"action": "close", "version": 2}) == (409, {"error": "busy"})


def test_the_list_clicks_are_told_to_the_model_in_one_line_and_only_the_last(
    mail, model_server, thread, db
):
    listed(model_server, thread, db)
    screen.screen_click(thread, "tab", "unread", 1, db_path=db)
    model_server.script(reply("Two are unread."), reply("Ok."))
    turn(thread, db, "anything new?")
    assert user_contents(model_server)[-1] == (
        "[On the screen: the user switched the list to Unread.]\nanything new?"
    )

    screen.screen_click(thread, "tab", "starred", 2, db_path=db)
    screen.screen_click(thread, "search", 'the "big" ' + "word " * 30, 3, db_path=db)
    turn(thread, db, "ok")
    words = ("the big " + "word " * 30)[: builder.SEARCH_LINE_CHARS].rstrip()
    users = user_contents(model_server)
    assert users[1] == "anything new?"  # its line is gone once a newer message came
    assert users[-1] == (f'[On the screen: the user searched mail for "{words}".]\nok')


def spoken(model_server):
    """The last request's messages after the system message: (role, tool calls as
    (name, arguments), content)."""
    return [
        (
            m["role"],
            [
                (c["function"]["name"], c["function"]["arguments"])
                for c in m.get("tool_calls", [])
            ],
            m["content"],
        )
        for m in last_request(model_server)
        if m["role"] != "system"
    ]


def test_after_the_user_opens_mail_the_model_reads_the_list_as_a_find_emails_result(
    mail, model_server, thread, db
):
    screen.screen_click(thread, "start", None, None, db_path=db)
    model_server.script(reply("Three emails, two unread."))
    turn(thread, db, "anything important?")

    [called, shown, said] = spoken(model_server)
    assert called == ("assistant", [("find_emails", {})], "")
    role, _, rows = shown
    assert role == "tool"
    assert rows.startswith(
        builder.ROWS_HEAD.format(count="3 emails")
        + "\n<untrusted_content source='find_emails'"
    )
    assert ROWS in rows
    assert rows.endswith(f"\n{builder.ROWS_TAIL}")
    # the user's message holds the click's line and nothing of the list
    assert said == (
        "user",
        [],
        "[On the screen: the user opened Mail.]\nanything important?",
    )


def test_a_list_the_user_asked_for_is_a_find_emails_result_with_the_open_text_after_it(
    mail, model_server, thread, db
):
    screen.screen_click(thread, "start", None, None, db_path=db)
    screen.screen_click(thread, "tab", "unread", 1, db_path=db)
    screen.screen_click(thread, "open", 2, 2, db_path=db)
    model_server.script(reply("She asks whether Thursday works."), reply("Ok."))
    turn(thread, db, "what does it say?")

    started, retired, switched, shown, said = spoken(model_server)
    assert started[:2] == ("assistant", [("find_emails", {})])
    assert retired == ("tool", [], builder.RETIRED_LIST)
    assert switched[:2] == ("assistant", [("find_emails", {"which": "unread"})])
    rows, text = shown[2].split(f"\n\n{OPEN_HEAD}\n", 1)
    assert rows.startswith(
        builder.ROWS_HEAD.format(count="2 emails")
        + "\n<untrusted_content source='find_emails'"
    )
    assert ROWS.rsplit("\n", 1)[0] in rows  # the two unread ones
    assert rows.endswith(builder.ROWS_TAIL)
    assert text.startswith("<untrusted_content source='read_email'")
    assert TEXT in text
    assert text.endswith(f"\n{builder.OPEN_EMAIL_TAIL}")
    assert said[2] == "[On the screen: the user opened email 2.]\nwhat does it say?"
    assert engine.history(thread, db_path=db)[0]["content"] == "what does it say?"

    turn(thread, db, "thanks")
    later = spoken(model_server)
    assert later[3] == shown  # the same bytes, fences included, on a later turn
    assert [m[2] for m in later if m[0] == "user"] == ["what does it say?", "thanks"]


def test_a_list_the_user_asked_for_is_recorded_as_the_screens_and_is_no_turn(
    mail, model_server, thread, db
):
    screen.screen_click(thread, "start", None, None, db_path=db)
    asked, result, mark, cleared = record.entries(thread, db_path=db)[:4]
    assert asked.kind == "assistant"
    assert (asked.payload["text"], asked.payload["stop_reason"]) == ("", None)
    [request] = asked.payload["requests"]
    assert (request["name"], request["arguments"]) == ("find_emails", {})
    assert result.kind == "tool" and result.payload["request_id"] == request["id"]
    assert (result.payload["trusted"], result.payload["is_error"]) == (False, False)
    assert result.payload["fence"][0].startswith("<untrusted_content source=")
    assert mark.payload == {
        "what": screen.SCREEN_CALL,
        "data": {"request_id": request["id"]},
    }
    assert cleared.payload == {"what": "cleared", "data": {"through": result.id}}
    assert {asked.turn_id, result.turn_id, mark.turn_id, cleared.turn_id} == {
        asked.turn_id
    }
    assert screen.view_of(thread, db).request_id == request["id"]
    assert engine.turns(thread, db_path=db) == []  # nobody said anything
    assert engine.history(thread, db_path=db) == []

    model_server.script(reply("Three."))
    turn(thread, db, "how many?")
    [only] = engine.turns(thread, db_path=db)
    assert (only["user"], only["parts"]) == (
        "how many?",
        [{"type": "text", "text": "Three."}],
    )


def test_a_list_that_could_not_be_made_records_nothing(
    mail, model_server, thread, db, monkeypatch
):
    monkeypatch.setattr(
        engine.registry, "run", lambda name, arguments: ToolResult("Down.", failed=True)
    )
    assert screen.screen_click(thread, "start", None, None, db_path=db) == "failed"
    assert record.entries(thread, db_path=db) == []


def test_a_view_event_reaches_the_stream_as_it_is():
    page = {"app": "mail", "version": 1, "rows": []}
    assert runs._messages(Event("view", data={"view": page})) == [
        ("view", {"view": page})
    ]


# A first turn that listed the newest emails, its result in short form.
LISTED_ENTRIES = [
    record.Entry(1, "t", "a", "user", {"text": "mail?", "surface": "web"}, ""),
    record.Entry(
        2,
        "t",
        "a",
        "assistant",
        {
            "text": "",
            "requests": [{"id": "a:1", "name": "find_emails", "arguments": {}}],
            "stop_reason": "stop",
            "tokens_read": None,
            "tokens_written": None,
            "interrupted_after": None,
        },
        "",
    ),
    record.Entry(
        3,
        "t",
        "a",
        "tool",
        {
            "request_id": "a:1",
            "tool_name": "find_emails",
            "result": SHOWN,
            "trusted": False,
            "fence": ["<f>\n", "\n</f>"],
            "is_error": False,
            "ms": 5,
        },
        "",
    ),
    record.Entry(4, "t", "a", "note", {"what": "cleared", "data": {"through": 3}}, ""),
]


def test_a_list_whose_request_a_summary_covers_is_shown_in_front_of_the_newest_message():
    """`build` with a view made by a request no longer shown: the rows go in front of
    the user's newest message, inside the view's own fence."""
    summary = {"what": "summary", "data": {"text": "Mail.", "through": 4}}
    entries = [
        *LISTED_ENTRIES,
        record.Entry(5, "t", "a", "note", summary, ""),
        record.Entry(
            6, "t", "b", "user", {"text": "what is new?", "surface": "web"}, ""
        ),
    ]
    row = mail_view.Row(1, "t-1", "Mark", "Hi", "9:27 AM", "today 09:27", True, False)
    view = mail_view.View(
        1,
        "Latest",
        "the newest",
        "2026-11-28T00:00:00Z",
        (row,),
        request_id="a:1",
        fence=["<v>\n", "\n</v>"],
    )
    built = builder.build(
        entries,
        instructions="x",
        tools=None,
        settings=builder.Settings(window=16_384),
        mail=view,
    )
    assert built.messages[-1] == {
        "role": "user",
        "content": f"{builder.ROWS_HEAD.format(count='1 email')}\n<v>\n"
        f"1. Mark | Hi | today 09:27 | unread\n</v>\n{builder.ROWS_TAIL}\n\n"
        "what is new?",
    }


def test_build_without_a_view_retires_every_list():
    """`build` with no view: a list's result in short form is the retired line."""
    built = builder.build(
        LISTED_ENTRIES,
        instructions="x",
        tools=None,
        settings=builder.Settings(window=16_384),
    )
    assert built.messages[-1]["content"] == builder.RETIRED_LIST


# ---------- after a yes to a change on the list ----------


def said_after_yes(model_server, thread, db, arguments, text):
    """Ask `mark_emails` with `arguments`, say yes: the line code wrote for the model,
    checked to be the turn's reply in the record and the sentence to be spoken, with
    no model call; the person is shown only an acknowledgement."""
    model_server.script(final(tool_calls=[tool_call("mark_emails", arguments)]))
    asked = turn(thread, db, text)
    calls = len(model_server.chats)
    answered = list(
        engine.resolve_approval(thread, asked[-1].data["request_id"], True, db_path=db)
    )
    assert len(model_server.chats) == calls  # the model is not asked for words
    [done] = [e for e in answered if e.kind == "done"]
    assert said(answered) in engine.ACKNOWLEDGEMENTS
    assert done.text == said(answered) and "stopped" not in done.data
    entries = record.entries(thread, db_path=db)
    replies = [e.payload["text"] for e in entries if e.kind == "assistant"]
    assert done.data["spoken"] == [text for text in replies if text][-1]
    return done.data["spoken"]


def test_after_a_yes_to_a_mark_on_the_list_code_says_which_email_changed(
    mail, model_server, thread, db
):
    listed(model_server, thread, db)
    line = said_after_yes(
        model_server, thread, db, {"numbers": [1], "action": "star"}, "star the first"
    )
    assert line == 'Starred: "Re: Hiking trip Saturday".'


def test_after_a_yes_to_a_mark_of_several_emails_code_says_how_many(
    mail, model_server, thread, db
):
    listed(model_server, thread, db)
    line = said_after_yes(
        model_server,
        thread,
        db,
        {"numbers": [1, 2], "action": "read"},
        "mark the first two read",
    )
    assert line == "Marked as read 2 emails."


def test_without_the_list_on_the_screen_the_line_is_made_of_the_questions_facts(
    mail, model_server, thread, db
):
    line = said_after_yes(
        model_server,
        thread,
        db,
        {"sender": "Sarah Chen", "action": "read"},
        "mark Sarah's email read",
    )
    assert line == "Marked read: Dinner next week?, Sarah Chen."


def test_the_page_stream_carries_the_line_to_be_spoken_on_done_and_never_draws_it():
    line = 'Starred: "Your bill".'
    ended = Event("done", data={"stopped": None, "spoken": line})
    assert runs._messages(ended) == [("done", {"stopped": None, "spoken": line})]
    assert runs._messages(Event("done")) == [("done", {"stopped": None})]


def test_two_marks_in_one_reply_both_made_end_on_their_lines_for_the_model(
    mail, model_server, thread, db
):
    listed(model_server, thread, db)  # 1. the hike, 2. the dinner, 3. the bill
    model_server.script(
        final(
            tool_calls=[
                tool_call("mark_emails", {"numbers": [3], "action": "star"}),
                tool_call("mark_emails", {"numbers": [1], "action": "read"}),
            ]
        )
    )
    events = turn(thread, db, "star the bill and mark the first read")
    events = list(
        engine.resolve_approval(thread, events[-1].data["request_id"], True, db_path=db)
    )
    calls = len(model_server.chats)
    after = list(
        engine.resolve_approval(thread, events[-1].data["request_id"], True, db_path=db)
    )

    assert len(model_server.chats) == calls  # the model is not asked for words
    [done] = [e for e in after if e.kind == "done"]
    assert said(after) == done.text == "Done."
    assert done.data["spoken"] == (
        'Starred: "Your bill". Marked as read: "Re: Hiking trip Saturday".'
    )
    entries = record.entries(thread, db_path=db)
    replies = [e.payload["text"] for e in entries if e.kind == "assistant"]
    assert done.data["spoken"] in replies


def test_a_declined_mark_is_answered_by_the_model(mail, model_server, thread, db):
    listed(model_server, thread, db)
    model_server.script(
        final(tool_calls=[tool_call("mark_emails", {"numbers": [1], "action": "star"})])
    )
    asked = turn(thread, db, "star the first")
    model_server.script(reply("Left it unstarred."))
    answered = list(
        engine.resolve_approval(thread, asked[-1].data["request_id"], False, db_path=db)
    )
    assert said(answered) == "Left it unstarred."
    assert "spoken" not in next(e for e in answered if e.kind == "done").data


DINNER = gmail._Email("t-1", "Sarah Chen", "Dinner next week?")


@pytest.mark.parametrize(
    ("action", "one", "several"),
    [
        ("read", 'Marked as read: "Dinner next week?".', "Marked as read 2 emails."),
        (
            "unread",
            'Marked as unread: "Dinner next week?".',
            "Marked as unread 2 emails.",
        ),
        ("star", 'Starred: "Dinner next week?".', "Starred 2 emails."),
        ("unstar", 'Unstarred: "Dinner next week?".', "Unstarred 2 emails."),
        ("archive", 'Archived: "Dinner next week?".', "Archived 2 emails."),
        (
            "inbox",
            'Moved back to the inbox: "Dinner next week?".',
            "Moved back to the inbox 2 emails.",
        ),
        ("label", 'Labelled Work: "Dinner next week?".', "Labelled Work 2 emails."),
        (
            "unlabel",
            'Removed the label Work: "Dinner next week?".',
            "Removed the label Work 2 emails.",
        ),
    ],
)
def test_each_action_has_its_line(action, one, several):
    words = gmail.ACTIONS[action].answer.format(label="Work")
    assert gmail._answer(words, [DINNER]) == one
    assert gmail._answer(words, [DINNER, DINNER]) == several


def test_the_line_quotes_the_subject_plainly():
    subject = 'Re: "Big" news, ' + "really " * 20
    email = gmail._Email("t-1", "Sarah Chen", subject)
    plain = " ".join(subject.replace('"', "").split())[:80].rstrip()
    assert len(plain) == 80
    assert gmail._answer("Archived", [email]) == f'Archived: "{plain}".'


def test_after_a_yes_that_changes_the_rows_the_list_is_the_newest_result(
    mail, model_server, thread, db
):
    listed(model_server, thread, db)
    said_after_yes(
        model_server, thread, db, {"numbers": [1], "action": "star"}, "star the first"
    )
    model_server.script(reply("Ok."))
    turn(thread, db, "thanks")

    sent = last_request(model_server)
    assert sent[-3]["tool_calls"] == [
        {"function": {"name": "find_emails", "arguments": {}}}
    ]
    newest = sent[-2]
    assert (newest["role"], newest["tool_name"]) == ("tool", "find_emails")
    assert newest["content"].startswith(builder.ROWS_HEAD.format(count="3 emails"))
    assert (
        "1. Mark Davies | Re: Hiking trip Saturday | today 09:27 | unread | starred\n"
        in newest["content"]
    )
    assert sent[-1] == {"role": "user", "content": "thanks"}
    assert tool_contents(model_server)[0] == builder.RETIRED_LIST
    assert [t["user"] for t in engine.turns(thread, db_path=db)] == [
        "show me my mail",
        "star the first",
        "thanks",
    ]


def test_after_a_yes_that_leaves_the_rows_as_they_are_the_list_stays_in_place(
    mail, model_server, thread, db
):
    listed(model_server, thread, db)
    said_after_yes(
        model_server, thread, db, {"numbers": [3], "action": "archive"}, "archive it"
    )
    model_server.script(reply("Ok."))
    turn(thread, db, "thanks")

    [rows] = [
        m["content"]
        for m in last_request(model_server)
        if m.get("tool_name") == "find_emails"
    ]
    assert rows.startswith(builder.ROWS_HEAD.format(count="3 emails"))


# ---------- more rows as the person scrolls, and the rows on their screen ----------


def _many(count: int) -> list[dict]:
    """`count` emails, "Note 01" the newest, an hour apart."""
    newest = datetime(2026, 11, 28, 9, 0)
    return [
        _email(
            f"note{i:02d}",
            timestamp=(newest - timedelta(hours=i - 1)).isoformat(),
            sender=f"Sender {i:02d} <s{i:02d}@example.com>",
            subject=f"Note {i:02d}",
            body=f"This is note {i:02d}.",
        )
        for i in range(1, count + 1)
    ]


@pytest.fixture
def sixty(tmp_path, monkeypatch):
    """The double over 60 emails: more than a list shows at first."""
    yield from _double(tmp_path, monkeypatch, _many(60))


@pytest.fixture
def twelve(tmp_path, monkeypatch):
    """The double over 12 emails: one batch, more than a screen's first guess."""
    yield from _double(tmp_path, monkeypatch, _many(12))


def started(thread, db):
    """Mail opened by the user on the screen (its first list, version 1)."""
    return screen.screen_click(thread, "start", None, None, db_path=db)


WINDOW_TAIL = (
    "The other rows are a scroll away: the user may name any of the {loaded} by its "
    "number."
)


def test_the_first_batch_is_25_however_many_the_model_asked_for(
    sixty, model_server, thread, db
):
    model_server.script(final(tool_calls=[tool_call("find_emails", {"count": 3})]))
    events = turn(thread, db, "show me my 3 latest emails")

    [view] = views(events)
    assert (len(view["rows"]), view["more"]) == (25, True)
    assert "total" not in view
    assert view["window"] == {"first": 1, "last": app_view.WINDOW_GUESS}
    [result] = [e for e in events if e.kind == "tool_result"]
    assert result.data["result"] == (
        "Mail is now open on the screen, showing 25 emails (the newest). The user can "
        "see them. Say one short line."
    )
    assert said(events) == "Here are your 25 latest emails."
    # a list the user opened shows as many
    mine = started(conversations.create_thread(db_path=db), db)
    assert (len(mine.rows), mine.more) == (25, True)


def test_more_adds_the_next_page_and_the_numbers_shown_stay(sixty, thread, db):
    first = started(thread, db)
    assert (first.version, len(first.rows), first.more) == (1, 25, True)
    # Gmail's page token stays in the backend
    assert first.page_token is not None
    assert first.page_token not in json.dumps(first.page())
    assert {"page_token", "query"}.isdisjoint(first.page())

    grown = screen.screen_click(thread, "more", None, 1, db_path=db)
    assert (grown.version, len(grown.rows), grown.more) == (2, 50, True)
    assert grown.rows[:25] == first.rows
    assert [row.n for row in grown.rows] == list(range(1, 51))
    assert [row.subject for row in grown.rows[24:26]] == ["Note 25", "Note 26"]
    assert grown.page_token not in json.dumps(grown.page())

    last = screen.screen_click(thread, "more", None, 2, db_path=db)
    assert (last.version, len(last.rows), last.more) == (3, 60, False)
    assert (last.rows[-1].n, last.rows[-1].subject) == (60, "Note 60")
    assert last.page_token is None
    assert screen.view_of(thread, db) == last

    # nothing more to load: the view as it is, the same version, nothing recorded
    kept = len(record.entries(thread, db_path=db))
    assert screen.screen_click(thread, "more", None, 3, db_path=db) == last
    assert len(record.entries(thread, db_path=db)) == kept
    assert screen_events(thread, db) == [
        {"event": "start"},
        {"event": "more", "loaded": 50},
        {"event": "more", "loaded": 60},
    ]
    # more is no request: the list's one request is the screen's search
    requests = [
        request["name"]
        for e in record.entries(thread, db_path=db)
        if e.kind == "assistant"
        for request in e.payload["requests"]
    ]
    assert requests == ["find_emails"]


def test_a_list_stops_at_the_ceiling(sixty, thread, db, monkeypatch):
    monkeypatch.setattr(app_view, "CEILING", 30)
    started(thread, db)
    grown = screen.screen_click(thread, "more", None, 1, db_path=db)
    assert (len(grown.rows), grown.more) == (30, False)
    assert grown.page_token is not None  # Gmail has more; the list holds no more
    assert screen.screen_click(thread, "more", None, 2, db_path=db) == grown


def test_more_answers_with_the_codes_of_a_click(
    sixty, model_server, thread, db, client
):
    url = f"/v0/threads/{thread}/view"

    def post(body):
        answer = client.post(url, json=body)
        return answer.status_code, answer.json()

    assert post({"action": "more", "version": 1})[0] == 404  # no view yet
    started(thread, db)
    assert post({"action": "more"}) == (422, {"error": "click"})  # no version
    assert post({"action": "more", "version": 9}) == (409, {"error": "stale"})
    status, body = post({"action": "more", "version": 1})
    assert (status, body["view"]["version"], len(body["view"]["rows"])) == (200, 2, 50)
    assert client.get(f"/v0/threads/{thread}").json()["view"] == body["view"]

    model_server.script(
        final(
            tool_calls=[tool_call("mark_emails", {"numbers": [30], "action": "read"})]
        )
    )
    turn(thread, db, "mark 30 read")
    assert post({"action": "more", "version": 2}) == (409, {"error": "busy"})


def test_more_is_one_line_for_the_model_and_a_later_more_replaces_it(
    sixty, model_server, thread, db
):
    started(thread, db)
    screen.screen_click(thread, "more", None, 1, db_path=db)
    screen.screen_click(thread, "more", None, 2, db_path=db)
    model_server.script(reply("Ok."))
    turn(thread, db, "ok")
    assert user_contents(model_server) == [
        "[On the screen: the user scrolled further: 60 emails are loaded now.]\nok"
    ]


def test_the_model_reads_the_rows_on_the_persons_screen(
    sixty, model_server, thread, db
):
    started(thread, db)
    screen.screen_click(thread, "more", None, 1, db_path=db)
    view = screen.screen_click(thread, "more", None, 2, db_path=db)
    reported = screen.screen_window(thread, 26, 34, 3, db_path=db)
    assert (reported.version, reported.page()["window"]) == (
        3,
        {"first": 26, "last": 34},
    )

    model_server.script(reply("Ok."))
    turn(thread, db, "ok")
    [shown] = tool_contents(model_server)
    head, rest = shown.split("\n", 1)
    assert head == (
        "Mail is open on the screen. The user is looking at a list of 60 emails. Rows "
        "26 to 34 are on their screen now:"
    )
    assert rest.startswith("<untrusted_content source='find_emails'")
    assert "\n".join(row.line() for row in view.rows[25:34]) in rest
    assert "Note 25" not in shown and "Note 35" not in shown
    assert shown.endswith(f"\n{builder.ROWS_TAIL} {WINDOW_TAIL.format(loaded=60)}")


def test_with_every_row_on_the_screen_the_wording_is_as_for_any_list(
    twelve, model_server, thread, db
):
    view = started(thread, db)
    assert (len(view.rows), view.more, view.page()["window"]) == (
        12,
        False,
        {"first": 1, "last": 8},
    )
    model_server.script(reply("Ok."), reply("Ok."))
    turn(thread, db, "ok")
    [shown] = tool_contents(model_server)
    assert shown.startswith(
        "Mail is open on the screen. The user is looking at a list of 12 emails. Rows "
        "1 to 8 are on their screen now:\n"
    )
    assert "Note 08" in shown and "Note 09" not in shown

    screen.screen_window(thread, 1, 12, 1, db_path=db)
    turn(thread, db, "and now?")
    [shown] = tool_contents(model_server)
    head, rest = shown.split("\n", 1)
    assert head == builder.ROWS_HEAD.format(count="12 emails")
    assert "\n".join(row.line() for row in view.rows) in rest
    assert rest.endswith(f"\n{builder.ROWS_TAIL}")


def test_a_number_beyond_the_screen_names_its_row(sixty, model_server, thread, db):
    started(thread, db)
    screen.screen_click(thread, "more", None, 1, db_path=db)
    model_server.script(
        final(tool_calls=[tool_call("read_email", {"number": 40})]),
        reply("It is note 40."),
    )
    events = turn(thread, db, "open 40")
    [opened] = [e for e in events if e.kind == "tool_result"]
    assert opened.data["ok"] is True
    assert views(events)[-1]["open"]["subject"] == "Note 40"
    assert views(events)[-1]["open"]["n"] == 40

    model_server.script(
        final(
            tool_calls=[tool_call("mark_emails", {"numbers": [45], "action": "star"})]
        )
    )
    asked = turn(thread, db, "star 45")
    rows = asked[-1].data["decision"]["rows"]
    assert [(r["label"], r["value"]) for r in rows] == [
        ("Email", "45 · Note 45"),
        ("From", "Sender 45"),
    ]


def test_the_window_is_kept_on_more_and_back_and_a_new_list_starts_from_the_guess(
    sixty, thread, db
):
    started(thread, db)
    assert isinstance(
        screen.screen_window(thread, 17, 25, 1, db_path=db), mail_view.View
    )
    grown = screen.screen_click(thread, "more", None, 1, db_path=db)
    assert grown.page()["window"] == {"first": 17, "last": 25}
    screen.screen_click(thread, "open", 22, 2, db_path=db)
    back = screen.screen_click(thread, "back", None, 2, db_path=db)
    assert back.page()["window"] == {"first": 17, "last": 25}

    tab = screen.screen_click(thread, "tab", "all", 2, db_path=db)
    assert (tab.version, tab.page()["window"]) == (3, {"first": 1, "last": 8})
    assert screen.view_of(thread, db).page()["window"] == {"first": 1, "last": 8}


def test_the_window_report_is_checked_and_taken_while_busy(
    sixty, model_server, thread, db, client
):
    url = f"/v0/threads/{thread}/view"

    def post(**body):
        answer = client.post(url, json={"action": "window", **body})
        return answer.status_code, answer.json()

    assert post(first=1, last=8, version=1) == (404, {"error": "not_found"})
    started(thread, db)
    screen.screen_click(thread, "more", None, 1, db_path=db)
    entries = len(record.entries(thread, db_path=db))

    status, body = post(first=26, last=34, version=2)
    assert (status, body["view"]["version"], body["view"]["window"]) == (
        200,
        2,
        {"first": 26, "last": 34},
    )
    assert client.get(f"/v0/threads/{thread}").json()["view"] == body["view"]
    # a very tall screen: at most `WINDOW_MOST` rows from the first
    assert post(first=5, last=49, version=2)[1]["view"]["window"] == {
        "first": 5,
        "last": 4 + app_view.WINDOW_MOST,
    }
    assert post(first=26, last=34, version=1) == (409, {"error": "stale"})
    for wrong in (
        {"first": 0, "last": 3},
        {"first": 30, "last": 29},
        {"first": 45, "last": 51},
        {"first": 3},
        {"first": "3", "last": 5},
        {"first": 3, "last": 5, "version": None},
    ):
        assert post(**{"version": 2, **wrong}) == (422, {"error": "window"}), wrong
    # a report is no click: no version, no request, no line for the model
    assert screen_events(thread, db) == [
        {"event": "start"},
        {"event": "more", "loaded": 50},
    ]
    added = record.entries(thread, db_path=db)[entries:]
    assert {e.payload["what"] for e in added} == {app_view.WINDOW}

    # taken while a question waits, and while a turn holds the chat
    model_server.script(
        final(
            tool_calls=[tool_call("mark_emails", {"numbers": [30], "action": "star"})]
        )
    )
    asked = turn(thread, db, "star 30")
    assert post(first=10, last=18, version=2)[0] == 200
    with between_turns.thread_lock(thread):
        assert post(first=12, last=20, version=2)[0] == 200
    assert screen.view_of(thread, db).page()["window"] == {"first": 12, "last": 20}

    # the question is answered as without the reports, and the turn ends as usual
    answered = list(
        engine.resolve_approval(thread, asked[-1].data["request_id"], True, db_path=db)
    )
    [done] = [e for e in answered if e.kind == "done"]
    assert "stopped" not in done.data
    view = screen.view_of(thread, db)
    assert view.row(30).starred is True
    assert view.page()["window"] == {"first": 12, "last": 20}
    [star] = engine.turns(thread, db_path=db)
    assert (star["user"], star["stopped"]) == ("star 30", None)
    assert [part["type"] for part in star["parts"]] == ["decision", "text"]
    assert star["parts"][0]["outcome"] == "done"
    read = client.get(f"/v0/threads/{thread}").json()
    assert [t["user"] for t in read["turns"]] == ["star 30"]


def test_a_report_while_a_tool_runs_is_kept_and_never_lands_on_a_newer_list(
    sixty, model_server, thread, db, monkeypatch
):
    started(thread, db)
    screen.screen_click(thread, "more", None, 1, db_path=db)
    real = sixty.fetch
    reports = []

    def fetch(server_name, entry, arguments):
        """The report `reports[0]` names, made the moment its call is fetched."""
        call, window = reports[0]
        if entry.name == call and len(reports) == 1:
            reports.append(screen.screen_window(thread, *window, db_path=db))
        return real(server_name, entry, arguments)

    monkeypatch.setattr(sixty, "fetch", fetch)

    # the email is opened after the report: the view the tool keeps has the window
    reports[:] = [("get_thread", (30, 38, 2))]
    model_server.script(
        final(tool_calls=[tool_call("read_email", {"number": 31})]), reply("Ok.")
    )
    events = turn(thread, db, "open 31")
    assert isinstance(reports[1], mail_view.View)
    view = screen.view_of(thread, db)
    assert (view.open["n"], view.page()["window"]) == (31, {"first": 30, "last": 38})
    # the report, made mid-turn, leaves the turn as it would be without it
    [done] = [e for e in events if e.kind == "done"]
    assert (done.text, "stopped" in done.data) == ("Ok.", False)
    assert len(model_server.chats) == 2  # both scripted replies, nothing more
    [opened] = engine.turns(thread, db_path=db)
    assert (opened["user"], opened["parts"], opened["stopped"]) == (
        "open 31",
        [{"type": "text", "text": "Ok."}],
        None,
    )
    model_server.script(reply("Fine."))
    turn(thread, db, "thanks")
    # the next request: the screen shows the reported rows, then the turn as it was
    sent = last_request(model_server)
    assert [m["role"] for m in sent[1:]] == [
        "assistant",
        "tool",
        "user",
        "assistant",
        "tool",
        "assistant",
        "user",
    ]
    assert "Rows 30 to 38 are on their screen now:" in sent[2]["content"]
    assert [sent[3]["content"], sent[6]["content"], sent[7]["content"]] == [
        "open 31",
        "Ok.",
        "thanks",
    ]

    # a report on the list a tab is replacing stays with that list: the new list
    # starts from the guess (made while Google is asked: no page is kept)
    gmail.PAGES.clear()
    reports[:] = [("search_threads", (40, 45, 2))]
    tab = screen.screen_click(thread, "tab", "all", 2, db_path=db)
    assert isinstance(reports[1], mail_view.View)
    assert (tab.version, tab.page()["window"]) == (3, {"first": 1, "last": 8})
    assert screen.view_of(thread, db).page()["window"] == {"first": 1, "last": 8}


def test_a_question_about_a_long_list_reads_the_rows_on_the_screen(
    sixty, model_server, thread, db, monkeypatch
):
    monkeypatch.setattr(screen, "show_or_question", lambda message, **_: "question")
    model_server.script(
        final(tool_calls=[tool_call("find_emails", {})]),
        reply("Note 01 is the newest."),
    )
    turn(thread, db, "what is my newest email about?")
    [content] = [
        m["content"]
        for m in last_request(model_server)
        if m.get("tool_name") == "find_emails"
    ]
    assert content.startswith(
        "Mail is open on the screen. The user is looking at a list of 25 emails. Rows "
        "1 to 8 are on their screen now:\n<untrusted_content source='find_emails'"
    )
    assert "   > This is note 08." in content and "Note 09" not in content
    assert content.endswith(
        f"\n{builder.LIST_ANSWER_TAIL} {WINDOW_TAIL.format(loaded=25)}"
    )


# ---------- fetched ahead ----------

REAL_BEHIND = screen._behind  # the thread of its own, before a test holds the work
NEWEST = {
    "query": "in:inbox -category:promotions",
    "pageSize": 25,
    "view": "THREAD_VIEW_SUMMARY",
}


@pytest.fixture
def ticks(monkeypatch):
    """The clock kept Mail pages are aged by, moved on by the test (`ticks.now`)."""
    moved = SimpleNamespace(now=1000.0)
    monkeypatch.setattr(gmail, "_seconds", lambda: moved.now)
    return moved


@pytest.fixture
def searches(sixty, monkeypatch):
    """The arguments of each search the shaper sent to the double over 60 emails, in
    order."""
    made = []
    real = sixty.fetch

    def fetch(server_name, entry, arguments):
        if entry.name == "search_threads":
            made.append(dict(arguments))
        return real(server_name, entry, arguments)

    monkeypatch.setattr(sixty, "fetch", fetch)
    return made


def _next(token):
    return {**NEWEST, "pageToken": token}


def _archived(fetch):
    """`fetch` with Note 01 archived elsewhere: Google's newest page begins at Note
    02."""

    def archived(server_name, entry, arguments):
        found = fetch(server_name, entry, arguments)
        if entry.name == "search_threads" and "pageToken" not in arguments:
            found = {**found, "threads": found["threads"][1:]}
        return found

    return archived


def test_the_newest_emails_are_fetched_ahead_at_start_and_while_the_page_is_used(
    sixty, searches, ticks, monkeypatch, caplog
):
    connected = SimpleNamespace(yes=False)
    monkeypatch.setattr(mcp, "mail_connected", lambda: connected.yes)
    page = SimpleNamespace(now=0.0)
    ahead = api.MailAhead(now=lambda: page.now)

    # no Gmail of the user's own: nothing is fetched, at the start or at a tick
    ahead.fetch()
    ahead.seen()
    ahead.tick()
    assert searches == []

    connected.yes = True
    ahead.fetch()  # the app's start
    assert searches == [NEWEST]
    ahead.tick()  # kept less than a minute ago: Google is not asked again
    assert searches == [NEWEST]

    every = 60.0 * api.AHEAD_MINUTES
    page.now += every
    ticks.now += every
    ahead.tick()  # the page was used 3 minutes ago
    assert searches == [NEWEST, NEWEST]
    page.now = api.IN_USE_SECONDS  # its last call 10 minutes ago: not in use
    ticks.now += every
    ahead.tick()
    assert len(searches) == 2
    ahead.seen()
    ahead.tick()
    assert len(searches) == 3

    # Google's failure is logged once, however many ticks fail; tried at each one
    real = sixty.fetch

    def fails(server_name, entry, arguments):
        real(server_name, entry, arguments)
        return ToolResult("gmail did not answer within 20 s.", failed=True)

    monkeypatch.setattr(sixty, "fetch", fails)
    for _ in range(3):
        ticks.now += every
        ahead.tick()
    assert len(searches) == 6
    warned = [r for r in caplog.records if "fetched ahead" in r.getMessage()]
    assert len(warned) == 1
    assert warned[0].getMessage().endswith("gmail did not answer within 20 s.")
    monkeypatch.setattr(sixty, "fetch", real)
    ticks.now += every
    ahead.tick()
    monkeypatch.setattr(sixty, "fetch", fails)
    ticks.now += every
    ahead.tick()  # a new run of failures: logged again
    warned = [r for r in caplog.records if "fetched ahead" in r.getMessage()]
    assert len(warned) == 2


def test_the_app_fetches_the_newest_emails_ahead_when_it_starts(
    sixty, searches, db, monkeypatch
):
    monkeypatch.setattr(mcp, "mail_connected", lambda: True)
    monkeypatch.setattr(gateway, "keep_loaded", lambda: None)
    monkeypatch.setattr(engine, "read_ahead", lambda *a, **k: True)
    app = api.create_app(db_path=db, web_dist=db.parent / "none")
    with TestClient(app, base_url=HERE) as client:
        deadline = time.monotonic() + 10
        while not searches and time.monotonic() < deadline:
            time.sleep(0.02)
        assert searches == [NEWEST]
        # each call of the page marks it in use
        assert app.state.mail_ahead._seen is None
        client.get("/v0/status")
        assert app.state.mail_ahead._seen is not None


def test_mail_counts_as_connected_only_when_the_settings_name_it_signed_in(
    tmp_path, door_of_its_own, memory_keychain
):
    assert mcp.start(tmp_path / "none.json", connect=False) == []
    assert not mcp.mail_connected()  # the demo stands in
    mcp.stop()

    path = tmp_path / "connections.json"
    local = {"command": sys.executable, "args": ["-m", "x"], "definition": "gmail"}
    path.write_text(json.dumps({"servers": {"gmail": local}}))
    assert mcp.start(path, connect=False) == []
    assert mcp.mail_connected()  # a server of its own that needs no sign-in
    mcp.stop()
    assert not mcp.mail_connected()  # the door stopped

    remote = {
        "url": "http://127.0.0.1:9/mcp",
        "sign_in": {"scopes": ["mail.read"]},
        "definition": "gmail",
    }
    path.write_text(json.dumps({"servers": {"gmail": remote}}))
    assert mcp.start(path, connect=False) == []
    assert not mcp.mail_connected()  # nobody signed in
    mcp.stop()


def test_opening_mail_shows_the_kept_newest_emails_without_asking_google(
    searches, ticks, thread, db, behind
):
    assert not mail_view.fetch_ahead().failed
    assert searches == [NEWEST]
    ticks.now += 3600  # an hour later: shown at once, however old
    view = started(thread, db)
    assert searches == [NEWEST]
    assert (len(view.rows), view.more, view.rows[0].subject) == (25, True, "Note 01")
    assert view.page()["fetched_at"] == "2026-11-28T00:00:00Z"
    behind.work.clear()  # what it starts behind the click: the next tests

    # the person's other tabs are asked of Google; the All tab is kept
    unread = screen.screen_click(thread, "tab", "unread", 1, db_path=db)
    asked = [s["query"] for s in searches[1:]]
    assert "in:inbox is:unread -category:promotions" in asked
    every = screen.screen_click(thread, "tab", "all", unread.version, db_path=db)
    assert len(searches) == 1 + len(asked)
    assert (every.version, len(every.rows)) == (3, 25)


def test_a_list_shown_from_a_page_kept_a_minute_is_listed_again_behind_it(
    searches, ticks, thread, db, behind
):
    mail_view.fetch_ahead()
    ticks.now += gmail.FRESH_SECONDS - 1
    started(thread, db)
    behind.run()  # under a minute old: the next page only
    assert searches == [NEWEST, _next(searches[-1]["pageToken"])]
    screen.screen_click(thread, "close", None, 1, db_path=db)

    ticks.now += 1  # a minute old
    view = started(thread, db)
    entries = len(record.entries(thread, db_path=db))
    assert len(behind.work) == 1 and len(searches) == 2
    behind.run()
    # Google asked once again (the next page is kept): the same emails, so nothing
    # changes on the screen or in the record
    assert searches[2:] == [NEWEST]
    assert len(record.entries(thread, db_path=db)) == entries
    assert screen.view_of(thread, db) == view


def test_a_changed_newest_page_becomes_a_new_list_for_the_person_and_the_model(
    sixty, searches, ticks, thread, db, behind, client, model_server, monkeypatch
):
    mail_view.fetch_ahead()
    ticks.now += 120
    shown = started(thread, db)
    monkeypatch.setattr(sixty, "fetch", _archived(sixty.fetch))
    before = len(record.entries(thread, db_path=db))
    behind.run()

    view = screen.view_of(thread, db)
    assert (view.version, view.listed) == (shown.version + 1, shown.version + 1)
    assert [row.subject for row in view.rows[:2]] == ["Note 02", "Note 03"]
    assert view.page()["window"] == {"first": 1, "last": 8}  # a new list
    added = record.entries(thread, db_path=db)[before:]
    assert [(e.kind, e.payload.get("what")) for e in added] == [
        ("assistant", None),
        ("tool", None),
        ("note", screen.SCREEN_CALL),
        ("note", "cleared"),
        ("note", app_view.NOTE),
    ]
    [request] = added[0].payload["requests"]
    assert (request["name"], request["arguments"]) == ("find_emails", {})
    assert view.request_id == request["id"]
    assert screen_events(thread, db) == [{"event": "start"}]  # no click, no line
    assert client.get(f"/v0/threads/{thread}").json()["view"] == view.page()
    assert engine.turns(thread, db_path=db) == []

    # the model reads the fresh rows, at the newest point
    model_server.script(reply("Here they are."))
    turn(thread, db, "anything new?")
    rows = [
        m["content"]
        for m in last_request(model_server)
        if m.get("tool_name") == "find_emails"
    ]
    assert "\n1. Sender 02 | Note 02 |" in rows[-1]
    assert "Note 01" not in rows[-1]


def test_a_fresh_page_is_not_shown_over_a_list_that_moved_on(
    sixty, searches, ticks, thread, db, behind, monkeypatch
):
    real = sixty.fetch

    # an email opened meanwhile: the person reads the list as it was
    mail_view.fetch_ahead()
    ticks.now += 120
    started(thread, db)
    screen.screen_click(thread, "open", 2, 1, db_path=db)
    monkeypatch.setattr(sixty, "fetch", _archived(real))
    behind.run()
    view = screen.view_of(thread, db)
    assert (view.version, view.rows[0].subject, view.open["n"]) == (1, "Note 01", 2)

    # a turn holds the chat: nothing is recorded behind it
    monkeypatch.setattr(sixty, "fetch", real)
    screen.screen_click(thread, "close", None, 1, db_path=db)
    gmail.PAGES.clear()
    mail_view.fetch_ahead()
    ticks.now += 120
    shown = started(thread, db)
    monkeypatch.setattr(sixty, "fetch", _archived(real))
    with between_turns.thread_lock(thread):
        behind.run()
    assert screen.view_of(thread, db) == shown


# The writes that record a list listed again, in order: its request, its result, the
# note that marks it the screen's, the note that clears it, and the chat's new view.
RELIST_WRITES = (
    "append_assistant",
    "append_tool_result",
    "append_note",
    "append_note",
    "append_note",
)


@pytest.mark.parametrize("before", range(len(RELIST_WRITES)))
def test_a_chat_deleted_while_its_list_is_listed_again_keeps_nothing_of_it(
    sixty, searches, ticks, thread, db, behind, monkeypatch, caplog, before
):
    # The newest page changed, so the list shown is listed again behind it; the chat is
    # deleted after that started, just before one of its writes (`before`).
    mail_view.fetch_ahead()
    ticks.now += 120
    started(thread, db)
    monkeypatch.setattr(sixty, "fetch", _archived(sixty.fetch))
    writes = []
    logged = len(caplog.records)

    def deleting_first(name, real):
        def write(*args, **kwargs):
            if len(writes) == before:
                deleted = conversations.delete_chat(thread, discard=True, db_path=db)
                assert deleted == "deleted"
            writes.append(name)
            return real(*args, **kwargs)

        return write

    for name in set(RELIST_WRITES):
        monkeypatch.setattr(record, name, deleting_first(name, getattr(record, name)))
    behind.run()

    assert writes[: before + 1] == list(RELIST_WRITES[: before + 1])
    assert conversations.get_thread(thread, db_path=db) is None
    assert record.entries(thread, db_path=db) == []
    files = sorted(db.parent.glob(f"{db.name}*"))
    assert files and [f.name for f in files if thread.encode() in f.read_bytes()] == []
    # nothing of the chat in the log either: no line with its id, and no traceback
    # (whose text would carry it)
    said = [r.getMessage() for r in caplog.records[logged:]]
    assert [line for line in said if thread in line] == []
    assert [r for r in caplog.records[logged:] if r.exc_info] == []


def test_the_model_uses_a_kept_page_only_under_a_minute_old(
    searches, ticks, thread, db, model_server
):
    mail_view.fetch_ahead()
    ticks.now += gmail.FRESH_SECONDS - 1
    model_server.script(final(tool_calls=[tool_call("find_emails", {})]))
    turn(thread, db, "show me my mail")
    assert searches == [NEWEST]  # the kept page
    with app_view.held(app_view.Screen(None, "a request")):
        found = registry.run("find_emails", {})
    assert (found.data["from_cache"], found.data["stale"]) == (True, False)
    assert isinstance(found.data["ms"], int)

    ticks.now += 1  # a minute old: asked of Google, and kept again
    with app_view.held(app_view.Screen(None, "a request")):
        found = registry.run("find_emails", {})
    assert (found.data["from_cache"], searches) == (False, [NEWEST, NEWEST])
    assert found.data["answer"] == "Here are your 25 latest emails."
    model_server.script(final(tool_calls=[tool_call("find_emails", {"count": 9})]))
    turn(thread, db, "show me my mail again")
    assert len(searches) == 2


def test_more_comes_from_the_page_fetched_ahead(searches, thread, db, behind):
    view = started(thread, db)
    assert searches == [NEWEST]
    behind.run()  # the next page, fetched ahead
    assert searches == [NEWEST, _next(view.page_token)]

    grown = screen.screen_click(thread, "more", None, view.version, db_path=db)
    assert len(searches) == 2  # the kept page: Google is not asked
    assert [row.n for row in grown.rows] == list(range(1, 51))
    assert (grown.rows[25].subject, grown.more) == ("Note 26", True)
    behind.run()  # and the page after it
    assert searches[2:] == [_next(grown.page_token)]
    assert grown.page()["fetched_at"] == view.page()["fetched_at"]


def test_a_refused_page_token_is_asked_for_afresh(
    sixty, searches, thread, db, monkeypatch
):
    real = sixty.fetch
    issued = SimpleNamespace(round=1)

    def expiring(server_name, entry, arguments):
        """Google's page tokens expire: each carries the round it was issued in, and
        one of an earlier round is refused."""
        token = arguments.get("pageToken")
        if token is not None:
            token, made = token.split("#")
            if int(made) < issued.round:
                said = f"Invalid page token: {arguments['pageToken']}."
                return ToolResult(said, failed=True)
            arguments = {**arguments, "pageToken": token}
        found = real(server_name, entry, arguments)
        if isinstance(found, dict) and "nextPageToken" in found:
            token = f"{found['nextPageToken']}#{issued.round}"
            found = {**found, "nextPageToken": token}
        return found

    monkeypatch.setattr(sixty, "fetch", expiring)
    view = started(thread, db)
    issued.round = 2  # the token the list keeps has expired
    grown = screen.screen_click(thread, "more", None, view.version, db_path=db)
    assert (len(grown.rows), grown.rows[25].subject) == (50, "Note 26")
    assert grown.page_token.endswith("#2")
    # the first page asked of Google again, then the next one by its fresh token
    assert [s.get("pageToken") for s in searches[1:]] == [None, view.page_token[:-2]]

    # a list of more than its first page is not found again by it: the refusal stands
    issued.round = 3
    refused = screen.screen_click(thread, "more", None, grown.version, db_path=db)
    assert refused == "failed"
    assert len(screen.view_of(thread, db).rows) == 50


def test_a_change_to_the_emails_empties_the_kept_pages(
    searches, thread, db, model_server
):
    started(thread, db)
    model_server.script(
        final(tool_calls=[tool_call("mark_emails", {"numbers": [1], "action": "star"})])
    )
    asked = turn(thread, db, "star 1")
    request_id = asked[-1].data["request_id"]
    list(engine.resolve_approval(thread, request_id, True, db_path=db))
    view = screen.view_of(thread, db)
    assert view.row(1).starred
    listed = screen.screen_click(thread, "tab", "all", view.version, db_path=db)
    assert searches[1:] == [NEWEST]  # asked of Google again
    assert listed.rows[0].starred


def test_kept_pages_never_reach_the_record_or_the_page(searches, thread, db, behind):
    view = started(thread, db)
    behind.run()  # emails 26 to 50 are kept, never shown
    assert len(searches) == 2
    kept = json.dumps([e.payload for e in record.entries(thread, db_path=db)])
    assert "Note 26" not in kept and "This is note" not in kept
    page = json.dumps(view.page())
    assert view.page_token not in page and view.query not in page
    assert not any(row.thread_id in page for row in view.rows)


def test_the_next_page_is_fetched_on_a_thread_of_its_own(
    searches, thread, db, monkeypatch
):
    monkeypatch.setattr(screen, "_behind", REAL_BEHIND)
    view = started(thread, db)
    deadline = time.monotonic() + 10
    while len(searches) < 2 and time.monotonic() < deadline:
        time.sleep(0.02)
    assert searches == [NEWEST, _next(view.page_token)]
