"""The Gmail shaper (`mcp/shapers/gmail.py`): the Google search words `find_emails`
writes from its arguments, the plain lines the model reads, the best match opened, the
cleaned conversation `read_email` gives within `RESULT_CHARS`, and the sources the app
cites. `mark_emails`: each action on the double's labels, which ask and which run at
once, its card, Gmail's own labels refused, the permission check, and what is opened
and kept. The definition naming a shaper, in the settings.

Against the Gmail double over stdio, on `tests/gmail_double/synthetic_mailbox.json` (its
dates as written, today pinned to 2026-11-28) and on mailboxes written per test. Local
time is pinned to UTC. No model, no network.
"""

import json
import re
import sys
import time
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace

import pytest
from fake_model_server import final, reply, tool_call

from assistant import mcp
from assistant.agent import engine
from assistant.knowledge import rag
from assistant.mcp import demo, settings
from assistant.mcp.keychain import KeychainProblem
from assistant.mcp.settings import Server
from assistant.mcp.shapers import gmail as shaper
from assistant.tools import registry
from assistant.tools.tool import Card, Row, ToolResult
from gmail_double.mailbox import message_id

SYNTHETIC = Path(__file__).with_name("gmail_double") / "synthetic_mailbox.json"
TODAY = "2026-11-28"
TRIP, SALE, PARTY, INVOICE = (
    message_id(i) for i in ("trip-1", "sale", "party", "invoice")
)
LISTED = re.compile(r"^[0-9]+\. id (\S+) \|", re.MULTILINE)
URL = re.compile(r"https?://\S+")


def double(mailbox: Path, approval: str = "allowed") -> Server:
    """The `gmail` server: the double over `mailbox`, its dates as written."""
    args = ["-m", "gmail_double", "--mailbox", str(mailbox), "--approval", approval]
    return Server(
        name="gmail",
        definition=settings.definition("gmail"),
        command=sys.executable,
        args=(*args, "--today", TODAY),
        env={"PYTHONPATH": str(demo.SOURCE)},
    )


def connect(stack: ExitStack, server: Server):
    """Connect `server` until `stack` closes, and wait for its first connect to end."""
    hub = stack.enter_context(mcp.connected([server]))
    deadline = time.monotonic() + server.connect_seconds
    while time.monotonic() < deadline and any(
        s.state == "starting" for s in hub.status()
    ):
        time.sleep(0.02)
    return hub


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


@pytest.fixture(scope="module")
def synthetic():
    with ExitStack() as stack:
        yield connect(stack, double(SYNTHETIC))


@pytest.fixture
def mailbox(tmp_path):
    """`mailbox(emails, approval)`: the double over these emails, connected for the
    test."""
    with ExitStack() as stack:

        def make(emails: list[dict], approval: str = "allowed"):
            path = tmp_path / "mailbox.json"
            data = {"account_email": "owner@example.com", "emails": emails}
            path.write_text(json.dumps(data))
            return connect(stack, double(path, approval))

        yield make


@pytest.fixture
def calls(synthetic, monkeypatch):
    """Each call the shaper makes through the hub: (entry, arguments)."""
    made = []
    real = synthetic.fetch

    def fetch(server_name, entry, arguments):
        made.append((entry.name, arguments))
        return real(server_name, entry, arguments)

    monkeypatch.setattr(synthetic, "fetch", fetch)
    return made


def find(**arguments) -> ToolResult:
    return registry.run("find_emails", arguments)


def listed(text: str) -> list[str]:
    return LISTED.findall(text)


# ---------- (a) the arguments and the search they write ----------


@pytest.mark.parametrize(
    ("arguments", "query", "page", "found"),
    [
        ({}, "in:inbox -category:promotions", 5, [INVOICE, PARTY, TRIP]),
        (
            {"which": "unread"},
            "in:inbox is:unread -category:promotions",
            5,
            [PARTY],
        ),
        (
            {"which": "read"},
            "in:inbox is:read -category:promotions",
            5,
            [INVOICE, TRIP],
        ),
        (
            {"sender": "Tom Reyes"},
            'from:"Tom Reyes" -category:promotions',
            5,
            [PARTY],
        ),
        ({"sender": "my tom"}, "from:tom -category:promotions", 5, [PARTY]),
        ({"sender": "The Tom"}, "from:Tom -category:promotions", 5, [PARTY]),
        ({"words": "invoice"}, "invoice -category:promotions", 5, [INVOICE]),
        (
            {"newer_than_days": "5"},
            "in:inbox newer_than:5d -category:promotions",
            5,
            [INVOICE, PARTY],
        ),
        (
            {"has_attachment": "true"},
            "in:inbox has:attachment -category:promotions",
            5,
            [INVOICE],
        ),
        ({"include_promotions": True}, "in:inbox", 5, [INVOICE, PARTY, SALE, TRIP]),
        ({"count": 0}, "in:inbox -category:promotions", 1, [INVOICE]),
        ({"count": "50"}, "in:inbox -category:promotions", 10, [INVOICE, PARTY, TRIP]),
        (
            {"words": " ", "sender": "", "which": ""},
            "in:inbox -category:promotions",
            5,
            [INVOICE, PARTY, TRIP],
        ),
    ],
)
def test_each_argument_writes_its_search(calls, arguments, query, page, found):
    result = find(**arguments)
    assert not result.failed, str(result)
    search = (
        "search_threads",
        {"query": query, "pageSize": page, "view": "THREAD_VIEW_SUMMARY"},
    )
    assert calls[0] == search
    assert listed(result) == found


def test_adverts_are_counted_with_the_same_filters_and_said(calls):
    result = find()
    assert calls[1] == (
        "search_threads",
        {
            "query": "in:inbox category:promotions",
            "pageSize": 50,
            "view": "THREAD_VIEW_IDS_ONLY",
        },
    )
    assert str(result).startswith(
        "3 emails, newest first. 1 advert not shown (include_promotions shows them).\n"
    )
    assert [name for name, _ in calls] == ["search_threads", "search_threads"]


def test_with_promotions_nothing_is_counted(calls):
    find(include_promotions="yes")
    assert len(calls) == 1


def test_a_failed_count_of_the_adverts_says_nothing_about_them(synthetic, monkeypatch):
    real = synthetic.fetch

    def fetch(server_name, entry, arguments):
        if arguments.get("view") == "THREAD_VIEW_IDS_ONLY":
            return ToolResult("gmail did not answer within 20 s.", failed=True)
        return real(server_name, entry, arguments)

    monkeypatch.setattr(synthetic, "fetch", fetch)
    assert str(find()).startswith("3 emails, newest first.\n1. id ")


@pytest.mark.parametrize(
    ("arguments", "said"),
    [
        ({"count": "many"}, "count is a whole number, such as 5."),
        ({"newer_than_days": True}, "newer_than_days is a whole number, such as 5."),
        ({"which": "flagged"}, "which is all, unread, read or starred."),
        ({"has_attachment": "maybe"}, "has_attachment is true or false."),
    ],
)
def test_an_argument_that_can_not_be_read_is_a_failed_result(calls, arguments, said):
    result = find(**arguments)
    assert (result.failed, str(result)) == (True, said)
    assert calls == []


# ---------- (b) the text the model reads ----------


def test_the_listing_reads_as_plain_lines(synthetic):
    assert str(find()) == (
        "3 emails, newest first. 1 advert not shown (include_promotions shows them).\n"
        f"1. id {INVOICE} | billing@utility.example.net | Your November invoice | "
        "today 12:00\n"
        "   Your invoice for November is attached. The amount due is 42.10, payable "
        "by 15 December.\n"
        f"2. id {PARTY} | Tom Reyes <tom@example.net> | Tom & Jerry's party | "
        "Thu 18:15 | unread | starred\n"
        "   Here's the plan for Tom & Jerry's party: bring \"snacks\" and <nothing> "
        "else. We start at 7.\n"
        f"3. id {TRIP} | owner@example.com | Re: Trip to the coast | 21 Nov | "
        "2 messages\n"
        "   Yes, book it. I will bring the maps. Owen"
    )


def test_nothing_matched_says_what_was_asked(synthetic):
    result = find(sender="zed", words="kayak", newer_than_days=7, which="unread")
    assert not result.failed
    assert str(result) == (
        "No emails matched (sender: zed; words: kayak; last 7 days; unread only). "
        "Try other or fewer words."
    )


def test_an_empty_inbox_says_so(mailbox):
    mailbox(
        [
            {
                "id": "mine",
                "timestamp": "2026-11-27T10:00:00",
                "sender": "owner@example.com",
                "recipients": ["ann@example.com"],
                "cc": [],
                "bcc": [],
                "subject": "Sent",
                "body": "Hello.",
                "status": "sent",
                "read": True,
            }
        ]
    )
    assert str(find()) == "No emails in the inbox."


def test_a_page_held_back_says_how_many_and_what_to_do(mailbox):
    emails = json.loads(SYNTHETIC.read_text())["emails"]
    mailbox(emails, approval="ask")
    assert str(find()) == (
        "3 more are held back by Google until the user allows this assistant to read "
        'them. Tell the user to run "connections allow gmail" in the terminal; do not '
        "say there are no more."
    )


def test_another_reason_is_said_in_plain_words():
    content = {
        "omittedContent": {
            "omittedReasonCounts": [
                {"omittedCount": 2, "reason": "PROMPT_INJECTION_SUSPECTED"}
            ]
        }
    }
    said = (
        "2 more were held back by Google (prompt injection suspected); they can not "
        "be shown."
    )
    assert shaper._withheld(content, "gmail") == [said]


@pytest.mark.parametrize(
    ("date", "said"),
    [
        ("2026-11-28T09:27:00Z", "today 09:27"),
        ("2026-11-27T18:02:00Z", "yesterday 18:02"),
        ("2026-11-23T14:10:00Z", "Mon 14:10"),
        ("2026-11-21T14:10:00Z", "21 Nov"),
        ("2025-11-12T14:10:00Z", "12 Nov 2025"),
    ],
)
def test_a_date_reads_as_a_person_says_it(date, said):
    assert shaper._when({"date": date}) == said


def test_a_date_is_in_local_time(monkeypatch):
    monkeypatch.setenv("TZ", "Asia/Kolkata")
    time.tzset()
    assert shaper._when({"date": "2026-11-27T20:00:00Z"}) == "today 01:30"


# ---------- (c) the best match opened ----------


def test_a_filtered_search_opens_its_best_match(calls):
    text = str(find(words="coast"))
    assert [name for name, _ in calls] == [
        "search_threads",
        "search_threads",
        "get_thread",
    ]
    assert calls[2][1] == {"threadId": TRIP, "messageFormat": "PLAIN_TEXT"}
    assert "\n\nFull text of email 1:\nTrip to the coast (2 messages)\n\n" in text
    assert "Full text of email 2" not in text


def test_two_results_are_both_opened(calls):
    text = str(find(sender="example.net"))
    assert listed(text) == [INVOICE, PARTY]
    assert [a["threadId"] for n, a in calls if n == "get_thread"] == [INVOICE, PARTY]
    assert "\n\nFull text of email 1:\nYour November invoice\n" in text
    assert "\n\nFull text of email 2:\nTom & Jerry's party\n" in text


def test_three_results_open_only_the_first(calls):
    text = str(find(sender="example"))
    assert listed(text) == [INVOICE, PARTY, TRIP]
    assert [a["threadId"] for n, a in calls if n == "get_thread"] == [INVOICE]
    assert "Full text of email 2" not in text


def test_a_plain_listing_opens_nothing(calls):
    find(which="unread", newer_than_days=30)
    assert "get_thread" not in [name for name, _ in calls]


def test_a_failed_open_keeps_the_list(synthetic, monkeypatch):
    real = synthetic.fetch

    def fetch(server_name, entry, arguments):
        if entry.name == "get_thread":
            return ToolResult(
                "gmail did not answer within 20 s. The call was cancelled.", failed=True
            )
        return real(server_name, entry, arguments)

    monkeypatch.setattr(synthetic, "fetch", fetch)
    result = find(words="coast")
    assert not result.failed and result.data is None
    assert str(result) == (
        "1 email.\n"
        f"1. id {TRIP} | owner@example.com | Re: Trip to the coast | 21 Nov | "
        "2 messages\n"
        "   Yes, book it. I will bring the maps. Owen\n\n"
        "The text of email 1 could not be opened: gmail did not answer within 20 s. "
        "The call was cancelled."
    )


# ---------- (d) a long marketing email ----------


def test_a_marketing_email_is_read_without_its_link_addresses(synthetic):
    raw = json.loads(SYNTHETIC.read_text())["emails"][2]
    assert raw["id"] == "sale"
    result = registry.run("read_email", {"id": SALE})
    assert not result.failed
    assert len(result) <= shaper.RESULT_CHARS
    assert all(len(url) <= shaper.LINK_MOST for url in URL.findall(result))
    assert "[image:" not in result and "<https://" not in result
    assert "[link: click.shoply.example.com]" in result
    assert "\n> [link: click.shoply.example.com]\n>\n> [link: click.shoply" in result
    assert "Shop women's coats" in result and "Unsubscribe" in result


def test_too_long_with_find_is_focused_on_what_was_asked(synthetic, monkeypatch):
    asked = []

    def focus(query, text, *, budget_chars):
        asked.append((query, budget_chars))
        return "Members get an extra 10% off"

    monkeypatch.setattr(rag, "focus", focus)
    monkeypatch.setattr(shaper, "RESULT_CHARS", 400)
    result = registry.run("read_email", {"id": SALE, "find": "member discount"})
    [(query, budget)] = asked
    assert query == "member discount" and 0 < budget < 400
    assert len(result) <= 400
    assert str(result) == (
        "Winter sale starts now\n\n"
        "From: Shoply <deals@shoply.example.com> | Wed 07:30 | to: owner@example.com\n"
        "> Members get an extra 10% off\n" + shaper.LEFT_OUT
    )


def test_too_long_without_find_keeps_the_start(synthetic, monkeypatch):
    monkeypatch.setattr(rag, "focus", lambda *a, **k: pytest.fail("not focused"))
    monkeypatch.setattr(shaper, "RESULT_CHARS", 400)
    result = str(registry.run("read_email", {"id": SALE}))
    assert len(result) <= 400 and result.endswith(f"\n{shaper.LEFT_OUT}")
    assert result.startswith("Winter sale starts now\n\nFrom: Shoply ")


def test_a_failed_focus_keeps_the_start(synthetic, monkeypatch):
    def broken(*args, **kwargs):
        raise ConnectionError("no embedder")

    monkeypatch.setattr(rag, "focus", broken)
    monkeypatch.setattr(shaper, "RESULT_CHARS", 400)
    result = str(registry.run("read_email", {"id": SALE, "find": "socks"}))
    assert len(result) <= 400 and result.endswith(f"\n{shaper.LEFT_OUT}")


def test_the_list_is_never_cut_and_the_text_gets_what_is_left(synthetic, monkeypatch):
    monkeypatch.setattr(shaper, "RESULT_CHARS", 700)
    text = str(find(sender="shoply", include_promotions=True))
    head, opened = text.split("\n\nFull text of email 1:\n")
    assert head.startswith(f"1 email.\n1. id {SALE} | ")
    assert len(text) <= 700 and opened.endswith(shaper.LEFT_OUT)


# ---------- (e) a conversation ----------

HIKE = {
    "thread": "hike",
    "cc": [],
    "bcc": [],
    "read": True,
}
CONVERSATION = [
    {
        **HIKE,
        "id": "ask",
        "timestamp": "2026-11-27T14:10:00",
        "sender": "Mark Davies <mark@example.com>",
        "recipients": ["owner@example.com"],
        "subject": "Hiking trip on Saturday",
        "body": "Are you up for the hike on Saturday?\u200b\n\n\n\nMark",
        "status": "received",
        "attachments": [
            {"filename": "route.pdf", "mimeType": "application/pdf"},
            {"filename": "photo.jpg", "mimeType": "image/jpeg"},
        ],
    },
    {
        **HIKE,
        "id": "answer",
        "timestamp": "2026-11-28T09:27:00",
        "sender": "owner@example.com",
        "recipients": ["Mark Davies <mark@example.com>"],
        "cc": ["ann@example.com"],
        "subject": "Re: Hiking trip on Saturday",
        "body": (
            "Yes,   count me in.   \n\n"
            "On Fri, 27 Nov 2026 at 14:10, Mark Davies <mark@example.com>\n"
            "wrote:\n"
            "> Are you up for the hike on Saturday?\n"
            ">\n"
            "> Mark"
        ),
        "status": "sent",
    },
]


def test_a_conversation_reads_each_message_without_the_quoted_ones(mailbox):
    mailbox(CONVERSATION)
    result = registry.run("read_email", {"id": message_id("ask")})
    assert str(result) == (
        "Hiking trip on Saturday (2 messages)\n\n"
        "From: Mark Davies <mark@example.com> | yesterday 14:10 | to: owner@example.com\n"
        "> Are you up for the hike on Saturday?\n>\n"
        "> Mark\n"
        "Attachments: route.pdf (PDF), photo.jpg (image)\n\n"
        "From: owner@example.com | today 09:27 | to: mark@example.com | "
        "cc: ann@example.com\n"
        "> Yes, count me in."
    )


def test_too_long_without_find_cuts_the_older_messages_and_keeps_the_newest(
    mailbox, monkeypatch
):
    long = [{**CONVERSATION[0], "body": "Plan: " + "walk on, " * 200}, CONVERSATION[1]]
    mailbox(long)
    monkeypatch.setattr(shaper, "RESULT_CHARS", 700)
    result = str(registry.run("read_email", {"id": message_id("ask")}))
    assert len(result) <= 700
    older = result.split("to: owner@example.com\n")[1].split("\nAttachments:")[0]
    assert older == "> " + ("Plan: " + "walk on, " * 200)[: shaper.OLDER_MESSAGE_CHARS]
    assert result.endswith(
        f"cc: ann@example.com\n> Yes, count me in.\n{shaper.LEFT_OUT}"
    )


def test_too_long_with_words_is_focused_on_them(synthetic, monkeypatch):
    asked = []

    def focus(query, text, *, budget_chars):
        asked.append(query)
        return "Wool socks, three for two"

    monkeypatch.setattr(rag, "focus", focus)
    monkeypatch.setattr(shaper, "RESULT_CHARS", 900)
    text = str(find(words="socks", include_promotions=True))
    assert asked == ["socks"]
    assert len(text) <= 900
    assert text.endswith(f"\n> Wool socks, three for two\n{shaper.LEFT_OUT}")


def test_two_opened_emails_share_what_is_left(synthetic, monkeypatch):
    monkeypatch.setattr(shaper, "RESULT_CHARS", 700)
    text = str(find(sender="example.net"))
    listed, first = text.split("\n\nFull text of email 1:\n")
    first, second = first.split("\n\nFull text of email 2:\n")
    room = 700 - len(listed) - 2 * len("Full text of email 1:   ")
    assert len(first) <= room // 2 and len(second) <= room // 2
    assert first.endswith(shaper.LEFT_OUT) and second.endswith(shaper.LEFT_OUT)


def test_a_message_that_is_all_quote_keeps_its_text():
    text = "> only a quote\n> of the one before"
    assert shaper.clean(text, in_conversation=True) == text
    assert shaper.clean("Hi\n> quoted", in_conversation=False) == "Hi\n> quoted"


def test_links_are_kept_short_or_named_by_their_host():
    long = "https://www.example.com/" + "a" * 80
    text = (
        f"See <https://ex.com/a> and <{long}> <{long}>, then {long}. [image: Logo]End"
    )
    assert shaper.clean(text, in_conversation=False) == (
        "See https://ex.com/a and [link: example.com], then [link: example.com]. End"
    )


@pytest.mark.parametrize(
    ("mime", "kind"),
    [
        ("application/pdf", "PDF"),
        ("image/png", "image"),
        ("text/csv", "spreadsheet"),
        (
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "document",
        ),
        ("text/calendar", "calendar invite"),
        ("application/zip", "archive"),
        ("audio/mpeg", "mpeg"),
    ],
)
def test_an_attachment_is_named_by_a_plain_word_for_its_type(mime, kind):
    assert shaper._kind(mime) == kind


# ---------- (f) the id read_email is given ----------


def test_an_unknown_id_says_where_ids_come_from(synthetic):
    result = registry.run("read_email", {"id": "0123456789abcdef"})
    assert result.failed
    assert str(result) == (
        "No email has the id 0123456789abcdef. Copy the id exactly from a find_emails "
        "result."
    )


def test_spaces_and_a_leading_id_are_forgiven(synthetic):
    result = registry.run("read_email", {"id": f"  id {PARTY} "})
    assert not result.failed
    assert str(result).startswith(
        "Tom & Jerry's party\n\nFrom: Tom Reyes <tom@example.net>"
    )


# ---------- (g) the sources the app cites ----------


def test_each_opened_conversation_is_a_source(synthetic):
    found = find(words="coast")
    [evidence] = found.data["evidence"]
    opened = str(found).split("\n\nFull text of email 1:\n")[1]
    assert (evidence.text, evidence.source, evidence.score) == (opened, "mail", 1.0)
    assert evidence.id.startswith("https://mail.google.com/mail/?authuser=")
    assert evidence.id.endswith(f"#all/thread-f:{int(TRIP, 16)}")

    read = registry.run("read_email", {"id": TRIP})
    assert [(e.id, e.text) for e in read.data["evidence"]] == [(evidence.id, str(read))]

    assert find().data is None  # a plain listing opened nothing


def test_a_mail_source_reaches_the_app_as_a_citation_of_its_gmail_address(synthetic):
    read = registry.run("read_email", {"id": TRIP})
    [event] = engine._emit_citations(read.data["evidence"])
    [citation] = event.data["citations"]
    url = read.data["evidence"][0].id
    assert citation == {
        "id": url,
        "name": "mail.google.com",
        "kind": "web",
        "text": str(read),
        "open": url,
    }


# ---------- (i) marking: mark_emails ----------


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


MARKING = [
    _email("ask", subject="Hiking trip", read=False, thread="trip"),
    _email(
        "reply",
        timestamp="2026-11-27T12:00:00",
        sender="owner@example.com",
        recipients=["mark@example.com"],
        subject="Re: Hiking trip",
        status="sent",
        thread="trip",
    ),
    _email(
        "bill",
        timestamp="2026-11-26T10:00:00",
        sender="billing@power.example",
        subject="Your bill",
    ),
    _email(
        "sale",
        timestamp="2026-11-25T10:00:00",
        sender="Shop <shop@example.com>",
        subject="Sale",
        read=False,
        category="promotions",
    ),
]
HIKE, BILL, SHOP = (message_id(i) for i in ("ask", "bill", "sale"))
UNKNOWN = "0123456789abcdef"
READONLY = "https://www.googleapis.com/auth/gmail.readonly"
MESSAGES_MODIFY = "https://www.googleapis.com/auth/gmail.messages.modify"
LABELS_CREATE = "https://www.googleapis.com/auth/gmail.labels.create"
WIDER = (
    'Changing emails needs a wider Gmail sign-in. Tell the user to run "connections '
    'login gmail" in the terminal. Nothing was changed.'
)


@pytest.fixture
def marking(mailbox, monkeypatch):
    """The double over `MARKING`, connected for the test: `.hub`, and `.calls`, each
    call the shaper makes through the hub (entry, arguments)."""
    hub = mailbox(MARKING)
    made = []
    real = hub.fetch

    def fetch(server_name, entry, arguments):
        made.append((entry.name, arguments))
        return real(server_name, entry, arguments)

    monkeypatch.setattr(hub, "fetch", fetch)
    return SimpleNamespace(hub=hub, calls=made, real=real)


def mark(ids, action, label=None) -> ToolResult:
    arguments = {"ids": ids, "action": action}
    if label is not None:
        arguments["label"] = label
    return registry.run("mark_emails", arguments)


def labels_now(marking, thread_id: str) -> list[list[str]]:
    """Each message's labels in the double, as Google reports them."""
    entry = next(
        e for e in settings.definition("gmail").entries if e.name == "get_thread"
    )
    opened = marking.real(
        "gmail", entry, {"threadId": thread_id, "messageFormat": "MINIMAL"}
    )
    return [m.get("labelIds", []) for m in opened["messages"]]  # none: left out


# each email of `MARKING` as a result names it: its conversation's newest message
NAMED = {
    HIKE: ("owner@example.com", "Re: Hiking trip"),
    BILL: ("billing@power.example", "Your bill"),
    SHOP: ("Shop", "Sale"),
}


def changed(said: str, *ids: str) -> str:
    """A result's lines for the emails `ids` changed as `said`."""
    many = "1 email" if len(ids) == 1 else f"{len(ids)} emails"
    lines = [f"{said}: {many}:"]
    lines += [f"- {NAMED[i][0]}: {NAMED[i][1]} (id {i})" for i in ids]
    return "\n".join(lines)


def describe(action: str, **fields) -> ToolResult:
    return registry.run("mark_emails", {"action": action, **fields})


def sent(marking) -> list[str]:
    """The names of the calls that change something."""
    changes = ("label_thread", "unlabel_thread", "create_label")
    return [name for name, _ in marking.calls if name in changes]


@pytest.mark.parametrize(
    ("action", "said", "before", "after"),
    [
        ("read", "Marked read", ["INBOX", "UNREAD"], ["INBOX"]),
        ("unread", "Marked unread", ["INBOX"], ["INBOX", "UNREAD"]),
        ("star", "Starred", ["INBOX"], ["INBOX", "STARRED"]),
        ("archive", "Archived", ["INBOX"], []),
    ],
)
def test_each_action_changes_the_labels_the_double_then_reports(
    marking, action, said, before, after
):
    thread = HIKE if action == "read" else BILL
    assert labels_now(marking, thread)[0] == before
    result = mark([thread], action)
    assert not result.failed, str(result)
    assert str(result) == changed(said, thread)
    assert labels_now(marking, thread)[0] == after


def test_the_undoing_actions_change_the_labels_back(marking):
    mark([BILL], "star")
    assert str(mark([BILL], "unstar")) == changed("Unstarred", BILL)
    assert labels_now(marking, BILL) == [["INBOX"]]
    mark([BILL], "archive")
    assert str(mark([BILL], "inbox")) == changed("Moved back to the inbox", BILL)
    assert labels_now(marking, BILL) == [["INBOX"]]


def test_a_change_reaches_every_message_and_the_next_search(marking):
    assert str(mark([HIKE, SHOP], "read")) == changed("Marked read", HIKE, SHOP)
    assert labels_now(marking, HIKE) == [["INBOX"], ["SENT"]]
    assert "No emails matched" in str(find(which="unread"))
    mark([HIKE], "archive")
    assert labels_now(marking, HIKE) == [[], ["SENT"]]
    assert listed(str(find())) == [BILL]


@pytest.mark.parametrize(
    ("action", "asks"),
    [
        ("read", False),
        ("unread", False),
        ("star", False),
        ("unstar", False),
        ("inbox", False),
        (" READ ", False),
        ("archive", True),
        ("label", True),
        ("unlabel", True),
        ("delete", True),
        ("", True),
        (None, True),
        (5, True),
        (["read"], True),
    ],
)
def test_only_the_free_actions_run_without_asking(action, asks):
    assert registry.asks("mark_emails", {"ids": [HIKE], "action": action}) is asks
    assert registry.asks("mark_emails", {"ids": [HIKE]}) is True


def test_in_a_turn_a_free_action_runs_at_once_and_archive_asks(
    marking, model_server, tmp_path
):
    db = tmp_path / "app.db"
    model_server.script(
        final(tool_calls=[tool_call("mark_emails", {"ids": [HIKE], "action": "read"})]),
        reply("Marked it read."),
        final(
            tool_calls=[tool_call("mark_emails", {"ids": [BILL], "action": "archive"})]
        ),
        reply("Left it in the inbox."),
    )

    read = list(engine.run_turn("t", "mark it read", surface="gui", db_path=db))
    archive = list(engine.run_turn("t", "archive the bill", surface="gui", db_path=db))

    assert "approval_request" not in [e.kind for e in read]
    assert labels_now(marking, HIKE)[0] == ["INBOX"]
    pause = archive[-1]
    assert (pause.kind, pause.text) == ("approval_request", "mark_emails")
    assert pause.data["decision"]["kind"] == "email"
    assert pause.data["decision"]["title"] == "Archive this email?"
    assert labels_now(marking, BILL)[0] == ["INBOX"]  # nothing sent before the yes

    declined = list(
        engine.resolve_approval("t", pause.data["request_id"], False, db_path=db)
    )
    assert declined[-1].kind == "done"
    assert labels_now(marking, BILL)[0] == ["INBOX"]

    model_server.script(
        final(
            tool_calls=[tool_call("mark_emails", {"ids": [BILL], "action": "archive"})]
        ),
        reply("Archived."),
    )
    again = list(
        engine.run_turn("t", "archive it after all", surface="gui", db_path=db)
    )
    approved = list(
        engine.resolve_approval("t", again[-1].data["request_id"], True, db_path=db)
    )
    [result] = [e for e in approved if e.kind == "tool_result"]
    assert result.data["ok"]
    assert changed("Archived", BILL) in result.data["result"]  # inside the fence
    assert labels_now(marking, BILL)[0] == []


def test_the_archive_card_names_each_email_by_sender_and_subject(marking):
    one = registry.card("mark_emails", {"ids": [BILL], "action": "archive"})
    assert one == Card(
        kind="email",
        title="Archive this email?",
        action="Archive",
        rows=(Row("billing@power.example", "Your bill"),),
        note=(
            'It leaves the inbox and stays in All Mail. "Move it back to the inbox" '
            "undoes it."
        ),
        done="Archived",
        not_done="Not archived",
        failed="Couldn't archive",
    )
    two = registry.card("mark_emails", {"ids": f"{HIKE}, {SHOP}", "action": "archive"})
    assert two.title == "Archive 2 emails?"
    # a conversation is named by its newest message
    assert two.rows == (
        Row("owner@example.com", "Re: Hiking trip"),
        Row("Shop", "Sale"),
    )
    assert two.note == (
        'They leave the inbox and stay in All Mail. "Move them back to the inbox" '
        "undoes it."
    )


def test_label_creates_a_missing_label_once_and_says_so(marking):
    card = registry.card(
        "mark_emails", {"ids": [HIKE, BILL], "action": "label", "label": "Taxes"}
    )
    assert (card.kind, card.title, card.action) == (
        "email",
        'Label 2 emails "Taxes"?',
        "Label",
    )
    assert card.note == '"Taxes" is a new label.'
    assert (card.done, card.not_done, card.failed) == (
        "Labelled",
        "Not labelled",
        "Couldn't label",
    )

    result = mark([HIKE, BILL], "label", "Taxes")
    assert str(result) == changed('Labelled "Taxes" (a new label)', HIKE, BILL)
    assert sent(marking) == ["create_label", "label_thread", "label_thread"]
    assert labels_now(marking, HIKE) == [
        ["INBOX", "UNREAD", "Label_1"],
        ["SENT", "Label_1"],
    ]
    assert listed(str(find(words="label"))) == []  # a label is not a word of the text

    # the label exists now: found by name in any case, never made again
    again = registry.card(
        "mark_emails", {"ids": [SHOP], "action": "label", "label": "taxes"}
    )
    assert (again.title, again.note) == ('Label this email "Taxes"?', None)
    marking.calls.clear()
    assert str(mark([SHOP], "label", "taxes")) == changed('Labelled "Taxes"', SHOP)
    assert sent(marking) == ["label_thread"]


def test_unlabel_removes_the_users_label_and_names_their_labels_when_missing(marking):
    assert registry.check(
        "mark_emails", {"ids": [HIKE], "action": "unlabel", "label": "Taxes"}
    ) == (
        'No label "Taxes" among the user\'s labels. The user has no labels of their own.'
    )
    mark([HIKE], "label", "Taxes")
    assert registry.check(
        "mark_emails", {"ids": [HIKE], "action": "unlabel", "label": "Bills"}
    ) == ('No label "Bills" among the user\'s labels. Their labels: Taxes.')
    card = registry.card(
        "mark_emails", {"ids": [HIKE], "action": "unlabel", "label": "TAXES"}
    )
    assert card == Card(
        kind="email",
        title='Remove the label "Taxes" from this email?',
        action="Remove label",
        rows=(Row("owner@example.com", "Re: Hiking trip"),),
        note=None,
        done="Label removed",
        not_done="Label kept",
        failed="Couldn't remove the label",
    )
    assert str(mark([HIKE], "unlabel", "TAXES")) == changed(
        'Removed the label "Taxes"', HIKE
    )
    assert labels_now(marking, HIKE) == [["INBOX", "UNREAD"], ["SENT"]]


@pytest.mark.parametrize(
    ("action", "name", "said"),
    [
        ("label", "Trash", "mark_emails can not label it. Nothing was changed."),
        ("label", "SPAM", "mark_emails can not label it. Nothing was changed."),
        ("label", "all mail", "mark_emails can not label it. Nothing was changed."),
        (
            "label",
            "Category_Social",
            "mark_emails can not label it. Nothing was changed.",
        ),
        (
            "unlabel",
            "important",
            "mark_emails can not unlabel it. Nothing was changed.",
        ),
        ("label", "Inbox", 'Use the action "inbox" instead.'),
        ("unlabel", "INBOX", 'Use the action "archive" instead.'),
        ("label", "starred", 'Use the action "star" instead.'),
        ("unlabel", "Starred", 'Use the action "unstar" instead.'),
        ("label", "unread", 'Use the action "unread" instead.'),
        ("unlabel", "Un read", 'Use the action "read" instead.'),
    ],
)
def test_gmails_own_labels_are_never_reachable_by_name(marking, action, name, said):
    result = mark([HIKE], action, name)
    assert result.failed
    assert (
        str(result)
        == f"\"{name}\" is one of Gmail's own labels, not one of the user's. {said}"
    )
    assert sent(marking) == []
    assert marking.calls == []  # refused before anything is asked of Google


def test_a_system_label_google_lists_is_refused_by_its_name_too(marking, monkeypatch):
    monkeypatch.setattr(shaper, "RESERVED", frozenset())
    result = mark([HIKE], "label", "Chat")
    assert str(result) == (
        "\"Chat\" is one of Gmail's own labels, not one of the user's. mark_emails "
        "can not label it. Nothing was changed."
    )
    assert [name for name, _ in marking.calls] == ["list_labels"]


@pytest.mark.parametrize(
    ("arguments", "said"),
    [
        (
            {"ids": [], "action": "read"},
            (
                "Say which emails to change: who sent them (sender), words they contain "
                "(words), which (unread, read or starred), or their ids from "
                "find_emails. Nothing was changed."
            ),
        ),
        (
            {"ids": " ", "action": "read"},
            (
                "Say which emails to change: who sent them (sender), words they contain "
                "(words), which (unread, read or starred), or their ids from "
                "find_emails. Nothing was changed."
            ),
        ),
        (
            {"action": "read", "count": 3},
            (
                "Say which emails to change: who sent them (sender), words they contain "
                "(words), which (unread, read or starred), or their ids from "
                "find_emails. Nothing was changed."
            ),
        ),
        (
            {"ids": [f"{n:016x}" for n in range(11)], "action": "read"},
            "mark_emails changes at most 10 emails at a time; it was given 11.",
        ),
        (
            {"ids": [HIKE], "action": "delete"},
            "action is one of read, unread, star, unstar, archive, inbox, label, unlabel.",
        ),
        (
            {"ids": [HIKE], "action": "label"},
            'The action "label" needs label: the name of the label.',
        ),
        (
            {"ids": [HIKE], "action": "unlabel", "label": " "},
            'The action "unlabel" needs label: the name of the label.',
        ),
    ],
)
def test_arguments_that_can_not_be_read_are_refused_before_anything_is_sent(
    marking, arguments, said
):
    assert registry.check("mark_emails", arguments) == said
    assert marking.calls == []


def test_ids_are_forgiven_their_form(marking):
    result = mark(f"id {HIKE}, {BILL} {HIKE}", "star")
    assert str(result) == changed("Starred", HIKE, BILL)


def test_an_unknown_id_is_refused_in_check_for_an_asking_action(marking):
    result = mark([BILL, UNKNOWN], "archive")
    assert result.failed
    assert str(result) == (
        f"No email has the id {UNKNOWN}. Copy the id exactly from a find_emails "
        "result, or describe the emails instead."
    )
    assert sent(marking) == []
    assert labels_now(marking, BILL) == [["INBOX"]]


def test_an_unknown_id_in_a_free_action_is_named_and_the_rest_are_changed(marking):
    result = mark([HIKE, UNKNOWN], "read")
    assert result.failed
    assert str(result) == (
        changed("Marked read", HIKE)
        + f"\nNot changed: id {UNKNOWN} (no email has this id)."
    )
    alone = mark([UNKNOWN], "star")
    assert alone.failed
    assert str(alone) == f"Not changed: id {UNKNOWN} (no email has this id)."


def test_a_lost_call_is_said_as_the_hub_says_it(marking, monkeypatch):
    lost = ToolResult(
        "The connection to gmail was lost during the call. It may or may not have been carried out.",
        failed=True,
    )
    real = marking.hub.fetch

    def fetch(server_name, entry, arguments):
        if entry.name == "label_thread" and arguments["threadId"] == BILL:
            return lost
        return real(server_name, entry, arguments)

    monkeypatch.setattr(marking.hub, "fetch", fetch)
    result = mark([HIKE, BILL], "star")
    assert result.failed
    assert str(result) == changed("Starred", HIKE) + f"\nId {BILL}: {lost}"


def test_without_the_permission_nothing_is_asked_or_sent(marking, monkeypatch):
    monkeypatch.setattr(marking.hub, "granted", lambda name: frozenset({READONLY}))
    for action in ("read", "archive"):
        result = mark([HIKE], action)
        assert result.failed and str(result) == WIDER
    assert registry.check("mark_emails", {"ids": [HIKE], "action": "archive"}) == WIDER
    assert marking.calls == []
    assert labels_now(marking, HIKE)[0] == ["INBOX", "UNREAD"]


def test_making_a_label_needs_its_own_permission(marking, monkeypatch):
    monkeypatch.setattr(
        marking.hub, "granted", lambda name: frozenset({READONLY, MESSAGES_MODIFY})
    )
    assert str(mark([HIKE], "star")) == changed("Starred", HIKE)
    marking.calls.clear()
    result = mark([HIKE], "label", "Taxes")
    assert result.failed and str(result) == WIDER
    assert [name for name, _ in marking.calls] == ["list_labels"]

    monkeypatch.setattr(
        marking.hub,
        "granted",
        lambda name: frozenset({READONLY, MESSAGES_MODIFY, LABELS_CREATE}),
    )
    assert not mark([HIKE], "label", "Taxes").failed
    # the label exists now: labelling with it needs no permission to make one
    monkeypatch.setattr(
        marking.hub, "granted", lambda name: frozenset({READONLY, MESSAGES_MODIFY})
    )
    assert not mark([BILL], "label", "Taxes").failed


def test_an_unreadable_keychain_refuses_in_plain_words(marking, monkeypatch):
    def locked(name):
        raise KeychainProblem("the Keychain is locked")

    monkeypatch.setattr(marking.hub, "granted", locked)
    assert str(mark([HIKE], "read")) == (
        "The gmail sign-in could not be read (the Keychain is locked). Nothing was "
        "changed."
    )
    assert marking.calls == []


def test_an_opened_email_is_kept_for_the_card_and_the_second_check(
    marking, monkeypatch
):
    arguments = {"ids": [HIKE, BILL], "action": "archive"}
    assert registry.check("mark_emails", arguments) is None
    registry.card("mark_emails", arguments)
    assert not registry.run("mark_emails", arguments).failed  # checks again, then runs
    assert [name for name, _ in marking.calls] == [
        "get_thread",
        "get_thread",
        "unlabel_thread",
        "unlabel_thread",
    ]

    marking.calls.clear()
    monkeypatch.setattr(shaper, "OPENED_SECONDS", 0.0)  # kept no longer
    monkeypatch.setattr(shaper, "ASKED_SECONDS", 0.0)
    assert registry.check("mark_emails", arguments) is None
    assert [name for name, _ in marking.calls] == ["get_thread", "get_thread"]


def test_a_label_gmail_gives_no_id_for_is_never_sent(marking, monkeypatch):
    real = marking.hub.fetch

    def fetch(server_name, entry, arguments):
        if entry.name == "create_label":
            return {"name": arguments["displayName"], "labelType": "USER"}
        return real(server_name, entry, arguments)

    monkeypatch.setattr(marking.hub, "fetch", fetch)
    result = mark([HIKE, BILL], "label", "Taxes")
    assert result.failed
    assert str(result) == 'Gmail gave no id for the label "Taxes". Nothing was changed.'
    assert sent(marking) == []  # no label_thread; create_label was answered here


def test_mail_held_back_can_not_be_asked_about_and_free_changes_still_run(mailbox):
    mailbox(MARKING, approval="ask")
    result = mark([BILL], "archive")
    assert result.failed
    assert str(result) == (
        f"Google holds the email {BILL} back until the user allows this assistant to "
        "read it, so it can not be named. Tell the user to run "
        '"connections allow gmail" in the terminal. Nothing was changed.'
    )
    # a change is never held back: a free action is made, the email unnamed
    assert str(mark([BILL], "star")) == (
        "Starred: 1 email:\n- (held back by Google until the user allows it): "
        f"(not shown) (id {BILL})"
    )


def test_a_free_action_opens_each_email_once_to_name_it(marking):
    mark([HIKE, BILL], "star")
    assert [name for name, _ in marking.calls] == [
        "get_thread",
        "get_thread",
        "label_thread",
        "label_thread",
    ]


# ---------- (h) the settings ----------


def _definition(**changes) -> dict:
    definition = json.loads((settings.DEFINITIONS_DIR / "gmail.json").read_text())
    return {**definition, **changes}


def _load(tmp_path, definition: dict, name: str = "mail"):
    path = tmp_path / "connections.json"
    server = {"command": "x", "definition": definition}
    path.write_text(json.dumps({"servers": {name: server}}))
    return settings.load(path)


def test_a_shaper_that_is_not_one_is_a_settings_problem(tmp_path):
    said = (
        "The server 'mail' was skipped: its definition's shaper 'outlook' is not a "
        "shaper."
    )
    assert _load(tmp_path, _definition(shaper="outlook")) == ([], [said])


def test_a_shaper_whose_call_is_missing_is_a_settings_problem(tmp_path):
    definition = _definition()
    definition["entries"] = definition["entries"][:1]
    definition["allow"] = definition["allow"][:1]
    said = (
        "The server 'mail' was skipped: its definition's shaper 'gmail' calls the "
        "entry 'get_thread', which the definition lacks."
    )
    assert _load(tmp_path, definition) == ([], [said])


def test_a_shaped_tool_whose_name_is_taken_skips_its_server(tmp_path, monkeypatch):
    monkeypatch.setattr(shaper, "NAMES", ("find_emails", "draft_email"))
    said = (
        "The server 'mail' was skipped: its tool 'draft_email' is taken by a built-in "
        "tool."
    )
    assert _load(tmp_path, _definition()) == ([], [said])


def test_the_menu_holds_the_shaped_tools_where_the_entries_were():
    names = [tool.name for tool in registry.TOOLS]
    at = names.index("draft_email")
    assert names[at - 3 : at] == ["find_emails", "read_email", "mark_emails"]
    assert not set(shaper.CALLS) & set(names)


# ---------- finding by label, and the labels a listing shows ----------


def searched(marking) -> list[str]:
    return [a["query"] for name, a in marking.calls if name == "search_threads"]


def test_a_label_finds_its_emails_in_all_mail_adverts_too(marking):
    mark([HIKE, SHOP], "label", "Taxes")
    mark([HIKE], "archive")  # out of the inbox: still filed under Taxes
    marking.calls.clear()

    result = str(find(label="taxes"))

    assert searched(marking) == ["label:taxes"]  # no inbox, no adverts left out
    assert listed(result) == [HIKE, SHOP]
    assert result.count("| labels: Taxes") == 2


def test_starred_is_found_like_a_label(marking):
    mark([BILL], "star")
    marking.calls.clear()

    result = str(find(label="Starred"))

    assert searched(marking) == ["is:starred"]
    assert listed(result) == [BILL]


def test_a_listing_names_the_users_labels_asking_for_them_only_when_carried(marking):
    marking.calls.clear()
    assert "labels:" not in str(find())
    assert "list_labels" not in [name for name, _ in marking.calls]

    mark([BILL], "label", "Projects/Alpha")  # its parent "Projects" is made too
    marking.calls.clear()
    listing = str(find())

    assert "| Your bill | Thu 10:00 | labels: Projects/Alpha" in listing
    assert [name for name, _ in marking.calls].count("list_labels") == 1
    marking.calls.clear()
    assert listed(str(find(label="Projects/Alpha"))) == [BILL]
    assert searched(marking) == ["label:projects-alpha"]


def test_a_label_the_user_does_not_have_names_their_labels(marking):
    mark([BILL], "label", "Taxes")

    result = find(label="Taxis")

    assert (
        str(result) == 'No label "Taxis" among the user\'s labels. Their labels: Taxes.'
    )


@pytest.mark.parametrize(
    ("name", "said"),
    [
        ("unread", 'For unread emails use which: "unread", not label.'),
        (
            "Inbox",
            "find_emails looks in the inbox when no label is given: leave label out.",
        ),
        (
            "Trash",
            (
                "\"Trash\" is one of Gmail's own labels. label is one of the user's "
                'own labels, or "starred".'
            ),
        ),
    ],
)
def test_gmails_own_labels_are_refused_as_a_search_label(marking, name, said):
    marking.calls.clear()

    result = find(label=name)

    assert (str(result), result.failed) == (said, True)
    assert marking.calls == []


# ---------- marking by description: the door finds the emails ----------


def test_a_description_finds_the_email_itself_and_names_it(marking):
    result = describe("star", words="bill")

    assert str(result) == changed("Starred", BILL)
    assert searched(marking) == [
        "bill"
    ]  # all mail, adverts too: the user pointed at it
    assert labels_now(marking, BILL)[0] == ["INBOX", "STARRED"]


def test_a_sender_finds_their_newest_email(marking):
    assert str(describe("read", sender="Mark")) == changed("Marked read", HIKE)
    assert searched(marking) == ["from:Mark"]


def test_count_takes_the_newest_matches_and_says_when_more_matched(marking):
    both = describe("read", which="unread", count=10)
    assert str(both) == changed("Marked read", HIKE, SHOP)  # an advert too
    assert searched(marking) == ["in:inbox is:unread"]

    one = describe("star", which="all")  # count 1, of three in the inbox
    assert str(one) == (
        changed("Starred", HIKE) + "\nOther emails match too; only the newest 1 was "
        "changed."
    )


def test_a_description_that_matches_nothing_changes_nothing(marking):
    result = describe("read", sender="Nobody")
    assert (result.failed, str(result)) == (
        True,
        "No emails matched (sender: Nobody). Nothing was changed.",
    )
    assert sent(marking) == []


def test_starred_is_a_which_in_marking_and_finding(marking):
    mark([BILL], "star")
    marking.calls.clear()
    assert listed(str(find(which="starred"))) == [BILL]
    assert str(describe("unstar", which="starred")) == changed("Unstarred", BILL)
    assert searched(marking) == ["is:starred", "is:starred"]


def test_ids_win_over_a_description(marking):
    assert str(mark([BILL], "star")) == changed("Starred", BILL)
    marking.calls.clear()
    result = registry.run(
        "mark_emails", {"action": "unstar", "ids": [BILL], "sender": "Mark"}
    )
    assert str(result) == changed("Unstarred", BILL)
    assert searched(marking) == []


def test_an_asked_description_changes_the_emails_the_question_named(marking):
    arguments = {"action": "archive", "words": "bill"}
    assert registry.check("mark_emails", arguments) is None
    card = registry.card("mark_emails", arguments)
    assert (card.title, card.rows) == ("Archive this email?", (Row(*NAMED[BILL]),))

    result = registry.run("mark_emails", arguments)

    assert str(result) == changed("Archived", BILL)
    assert labels_now(marking, BILL)[0] == []
    # found once for the question, once again at the yes: never more
    assert searched(marking) == ["bill", "bill"]


def test_new_mail_that_matches_after_the_question_changes_nothing(marking):
    arguments = {"action": "archive", "which": "unread", "count": 10}
    assert registry.check("mark_emails", arguments) is None
    asked = registry.card("mark_emails", arguments)
    assert asked.rows == (Row(*NAMED[HIKE]), Row(*NAMED[SHOP]))

    mark([BILL], "unread")  # now the bill matches too
    result = registry.run("mark_emails", arguments)

    assert (result.failed, str(result)) == (
        True,
        (
            "The emails that match are not the ones the user was asked about any "
            "more (new mail arrived). Nothing was changed; ask the user again."
        ),
    )
    assert "unlabel_thread" not in sent(marking)
    assert labels_now(marking, HIKE)[0] == ["INBOX", "UNREAD"]


def test_marking_names_emails_so_its_result_is_outside_text():
    tool = registry.get("mark_emails")
    assert tool.outside_text and tool.asks and not tool.sensitive
