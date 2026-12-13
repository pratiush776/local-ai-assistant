"""Mail in a conversation, end to end: the rows Mail's provider (`mail_view.PROVIDER`)
gives the page and the model, `find_emails` showing one batch however many the model
asked for, a lone list ending its turn with the one line code writes (a search that
matched nothing is answered by the model), the list read beside the next message and
as one line once its turn has ended, an email opened by its number in a turn, a number
not on the list refused with nothing fetched, a change by number asked about first and
recorded by the email's number (never its subject), a later sensitive action carrying
the email warning, and a question about the list answered from its rows and previews
inside the untrusted-data fence.

Against the Gmail double over a mailbox written per test (today pinned to 2026-11-28,
local time UTC). The model is scripted; every test has its own database.
"""

import json
import sys
import time
from contextlib import ExitStack

import pytest
from fake_model_server import final, reply, tool_call

from assistant import mail_copy, mail_view, mcp
from assistant.agent import engine, security, snapshot
from assistant.context import builder
from assistant.conversations import record
from assistant.conversations import store as conversations
from assistant.mcp import demo, settings
from assistant.mcp.settings import Server
from assistant.mcp.shapers import gmail
from assistant.tools import registry, store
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
ROWS = (
    "1. Mark Davies | Re: Hiking trip Saturday | today 09:27 | unread\n"
    "2. Sarah Chen | Dinner next week? | yesterday 18:02 | unread | starred\n"
    "3. billing@power.example | Your bill | Thu 10:00"
)
DETAILS = (
    "1. Mark Davies | Re: Hiking trip Saturday | today 09:27 | unread\n"
    "   > Shall we meet at the trailhead at 8?\n"
    "2. Sarah Chen | Dinner next week? | yesterday 18:02 | unread | starred\n"
    "   > Does Thursday work for you?\n"
    "3. billing@power.example | Your bill | Thu 10:00\n"
    "   > Your bill is ready."
)


@pytest.fixture(autouse=True)
def _tools_tables(monkeypatch):
    """The tools' tables made where the test's store is (a list reads its drafts)."""
    monkeypatch.setattr(store, "_db_ready", False)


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


def _double(tmp_path, monkeypatch, emails):
    """The double over `emails`, connected while the generator runs (a fixture's
    body); the name of each call the shaper makes through the hub is in `.calls`."""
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
def mail(tmp_path, monkeypatch):
    """The double over `MAILBOX`, connected for the test."""
    yield from _double(tmp_path, monkeypatch, MAILBOX)


@pytest.fixture
def db(tmp_path):
    return tmp_path / "app.db"


@pytest.fixture
def thread(db):
    return conversations.create_thread(db_path=db)


def turn(thread, db, text):
    return list(engine.run_turn(thread, text, surface="web", db_path=db))


def said(events) -> str:
    return "".join(e.text for e in events if e.kind == "delta")


def listed(model_server, thread, db):
    """A first turn that shows the newest emails (code writes its answer: the model's
    next reply asks for no tool, and is dropped unseen)."""
    model_server.script(
        final(tool_calls=[tool_call("find_emails", {})]), reply("Held back.")
    )
    return turn(thread, db, "show me my mail")


def last_request(model_server):
    return model_server.chats[-1].json["messages"]


def newest_message(model_server) -> str:
    return [m for m in last_request(model_server) if m["role"] == "user"][-1]["content"]


# ---------- the rows ----------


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
    found = registry.run("find_emails", {})
    rows = found.data["shown"]["rows"]
    assert [ref.id for ref, _ in rows] == IDS

    items = mail_view.PROVIDER.get(IDS)

    senders = [items[i].fields["sender"] for i in IDS]
    assert senders == ["Mark Davies", "Sarah Chen", "billing@power.example"]
    assert [items[i].line.split(" | ")[0] for i in IDS] == senders
    assert "\n".join(f"{n}. {items[ref.id].line}" for ref, n in rows) == ROWS


def test_the_first_list_is_one_batch(tmp_path, monkeypatch):
    many = [
        _email(f"m{n:02}", timestamp=f"2026-11-{27 - n // 24:02}T{n % 24:02}:00:00")
        for n in range(mail_view.BATCH + 5)
    ]
    for _ in _double(tmp_path, monkeypatch, many):
        found = registry.run("find_emails", {})

    assert len(found.data["shown"]["rows"]) == mail_view.BATCH
    assert [n for _, n in found.data["shown"]["rows"]] == list(
        range(1, mail_view.BATCH + 1)
    )


# ---------- a list in a turn ----------


def test_a_shown_list_ends_the_turn_with_a_line_code_writes_and_no_match_does_not(
    mail, model_server, thread, db
):
    events = listed(model_server, thread, db)

    assert len(model_server.chats) == 2  # asked again: its reply is dropped
    assert said(events) == "Here are your 3 latest emails."
    [done] = [e for e in events if e.kind == "done"]
    assert done.text == said(events)
    parts = engine.turns(thread, db_path=db)[-1]["parts"]
    assert [p["type"] for p in parts] == ["shown", "text"]
    assert parts[-1] == {"type": "text", "text": said(events)}

    model_server.script(
        final(tool_calls=[tool_call("find_emails", {"sender": "Sarah Chen"})]),
        reply("Held back."),
    )
    events = turn(thread, db, "anything from Sarah?")
    assert len(model_server.chats) == 4
    assert said(events) == "1 email from Sarah Chen is on the screen."

    model_server.script(
        final(tool_calls=[tool_call("find_emails", {"sender": "Nobody Known"})]),
        reply("Nothing from them."),
    )
    events = turn(thread, db, "anything from Nobody Known?")
    assert len(model_server.chats) == 6  # no match: the model answers
    assert said(events) == "Nothing from them."


def test_the_next_message_reads_the_list_beside_it_and_an_ended_list_reads_as_a_line(
    mail, model_server, thread, db
):
    listed(model_server, thread, db)
    model_server.script(reply("Sure."))
    turn(thread, db, "thanks")

    # no screen sent: the chat's last list is the screen of the message, its rows
    # inside the fence, between the lines around them
    newest = newest_message(model_server)
    head = builder.ROWS_HEAD.format(count="3 emails")
    assert newest.startswith(f"{head}\n<untrusted_content source='find_emails'")
    assert ROWS in newest
    assert newest.endswith(f"{builder.ROWS_TAIL}\n\nthanks")
    assert not any(i in newest for i in IDS)

    model_server.script(reply("Ok."))
    turn(thread, db, "ok")
    line = snapshot.LINE.format(count="3 emails", what=" (newest emails)")
    earlier = [m["content"] for m in last_request(model_server)[:-1]]
    assert any(line in content for content in earlier)  # ended: one line
    assert ROWS in newest_message(model_server)  # still the screen of the message


def test_read_by_number_in_a_turn_gives_the_model_the_emails_text(
    mail, model_server, thread, db
):
    listed(model_server, thread, db)
    model_server.script(
        final(tool_calls=[tool_call("read_email", {"number": 2})]),
        reply("She asks about Thursday."),
    )

    events = turn(thread, db, "open the second one")

    [read] = [e for e in events if e.kind == "tool_result"]
    assert read.text == "read_email" and read.data["ok"]
    assert "> Does Thursday work for you?" in read.data["result"]
    [result] = [m for m in last_request(model_server) if m["role"] == "tool"][-1:]
    assert "> Does Thursday work for you?" in result["content"]
    assert said(events) == "She asks about Thursday."


def test_a_number_not_on_the_list_is_refused_and_nothing_is_fetched(
    mail, model_server, thread, db
):
    listed(model_server, thread, db)
    mail.calls.clear()
    model_server.script(
        final(tool_calls=[tool_call("read_email", {"number": 7})]),
        reply("There are only three."),
    )

    events = turn(thread, db, "open number 7")

    [refused] = [e for e in events if e.kind == "tool_result"]
    assert refused.data["ok"] is False
    assert refused.data["result"] == snapshot.NO_SUCH_ROW.format(
        noun="email", n=7, count="3 emails"
    )
    assert mail.calls == []


# ---------- a change by number ----------


def test_marking_by_number_asks_and_a_yes_changes_the_mail_and_names_its_number(
    mail, model_server, thread, db
):
    listed(model_server, thread, db)
    model_server.script(
        final(tool_calls=[tool_call("mark_emails", {"numbers": [1], "action": "read"})])
    )

    asked = turn(thread, db, "mark the first one read")

    pause = asked[-1]
    assert (pause.kind, pause.text) == ("approval_request", "mark_emails")
    decision = pause.data["decision"]
    assert decision["refs"] == [{"kind": "mail", "id": IDS[0]}]
    assert decision["rows"][0]["value"] == "1 · Re: Hiking trip Saturday"
    assert pause.data["tainted"] is True  # the rows beside the message are mail

    model_server.script(reply("Marked it read."))  # held back, then dropped
    done = list(
        engine.resolve_approval(thread, pause.data["request_id"], True, db_path=db)
    )

    # the line the model reads, and the one spoken: its number, never its subject;
    # the person is shown the receipt alone
    line = "Marked as read: email 1."
    assert said(done) == ""
    [ended] = [e for e in done if e.kind == "done"]
    assert ended.data["spoken"] == line
    replies = [e for e in record.entries(thread, db_path=db) if e.kind == "assistant"]
    assert replies[-1].payload["text"] == line
    [changed] = [e for e in done if e.kind == "changed"]
    assert changed.data == {"refs": [{"kind": "mail", "id": IDS[0]}]}
    door = mail_copy.door()
    kept = mail_copy.summaries(door, [IDS[0]])[IDS[0]]
    assert "UNREAD" not in kept["messages"][-1]["labelIds"]
    unread = registry.run("find_emails", {"which": "unread"})
    assert [ref.id for ref, _ in unread.data["shown"]["rows"]] == [IDS[1]]


FOURTH = _email(
    "parcel",
    timestamp="2026-11-25T08:00:00",
    sender="Parcel Post <post@parcel.example>",
    subject="Your parcel",
    body="Your parcel is at the depot.",
)


@pytest.fixture
def four(tmp_path, monkeypatch):
    """The double over `MAILBOX` and one older email: four rows."""
    yield from _double(tmp_path, monkeypatch, [*MAILBOX, FOURTH])


def test_after_a_yes_a_number_still_names_the_row_the_message_was_sent_with(
    four, model_server, thread, db
):
    listed(model_server, thread, db)
    archive = tool_call("mark_emails", {"numbers": [3], "action": "archive"})
    model_server.script(
        final(tool_calls=[archive]),
        final(tool_calls=[tool_call("read_email", {"number": 4})]),
        reply("It says your parcel is at the depot."),
    )

    asked = turn(thread, db, "archive the third one and open the fourth")
    assert asked[-1].data["decision"]["refs"] == [
        {"kind": "mail", "id": message_id("bill")}
    ]
    resumed = list(
        engine.resolve_approval(thread, asked[-1].data["request_id"], True, db_path=db)
    )

    # the archive moved the list up, but 4 is still the row it was when the message
    # was sent: the parcel, never the row that took its place
    [_, read] = [e for e in resumed if e.kind == "tool_result"]
    assert read.text == "read_email" and read.data["ok"]
    assert "> Your parcel is at the depot." in read.data["result"]
    assert said(resumed) == "It says your parcel is at the depot."
    # the list as it is now has the parcel at 3, and no row 4
    now = registry.run("find_emails", {})
    assert [ref.id for ref, _ in now.data["shown"]["rows"]] == [
        *IDS[:2],
        message_id("parcel"),
    ]

    # a later turn reads the archive's result with its fact line after it
    model_server.script(reply("Sure."))
    turn(thread, db, "thanks")
    [archived] = [
        m["content"]
        for m in last_request(model_server)
        if m["role"] == "tool" and "mark_emails" in m["content"]
    ]
    assert archived == (
        f"{builder.STUB_OPENING}mark_emails("
        '{"numbers": [3], "action": "archive"}) returned 63 characters, '
        "no longer shown.]\nArchived: email 3."
    )


@pytest.mark.parametrize("action", list(gmail.ACTIONS))
def test_each_action_has_its_line_naming_the_emails_by_number(action):
    words = gmail.ACTIONS[action].answer.format(label="Taxes")

    def email(n):
        return gmail._Email(f"id{n}", "Sarah Chen", "Dinner next week?", n)

    assert gmail._answer(words, [email(2)]) == f"{words}: email 2."
    assert (
        gmail._answer(words, [email(1), email(2), email(3)])
        == f"{words}: emails 1, 2 and 3."
    )
    found = gmail._Email("id9", "Sarah Chen", "Dinner next week?", None)
    assert gmail._answer(words, [found, email(1)]) == f"{words}: 2 emails."
    assert "Dinner" not in gmail._answer(words, [email(2)])


# ---------- what the turn has read ----------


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
    # without a list shown in the chat, the invite to a contact carries no warning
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


def test_a_question_about_the_list_reads_the_rows_and_previews_inside_the_fence(
    mail, model_server, thread, db, monkeypatch
):
    read = []

    def asked(message, **_):
        read.append(message)
        return "question"

    monkeypatch.setattr(engine, "show_or_question", asked)
    model_server.script(
        final(tool_calls=[tool_call("find_emails", {})]),
        reply("Yes, about dinner next week."),
    )

    events = turn(thread, db, "did Sarah email me?")

    assert read == ["did Sarah email me?"]
    assert said(events) == "Yes, about dinner next week."
    [content] = [
        m["content"]
        for m in last_request(model_server)
        if m.get("tool_name") == "find_emails"
    ]
    head = "Mail is now open on the screen, showing 3 emails (newest emails):"
    assert content.startswith(f"{head}\n<untrusted_content source='find_emails'")
    assert content.endswith(f"\n{builder.LIST_ANSWER_TAIL}")
    inside = content.index(DETAILS)
    assert content.index("<untrusted_content") < inside
    assert inside < content.index("</untrusted_content")
    assert not any(i in content for i in IDS)
    entries = record.entries(thread, db_path=db)
    assert engine._read_by(
        [e for e in entries if e.turn_id == entries[-1].turn_id]
    ) == ["find_emails"]
