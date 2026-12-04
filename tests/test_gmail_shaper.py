"""The Gmail shaper (`mcp/shapers/gmail.py`): the Google search words `find_emails`
writes from its arguments, the plain lines the model reads, the best match opened, the
cleaned conversation `read_email` gives within `RESULT_CHARS`, and the sources the app
cites. The definition naming a shaper, in the settings.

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

import pytest

from assistant import mcp
from assistant.agent import engine
from assistant.knowledge import rag
from assistant.mcp import demo, settings
from assistant.mcp.settings import Server
from assistant.mcp.shapers import gmail as shaper
from assistant.tools import registry
from assistant.tools.tool import ToolResult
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
        ({"which": "starred"}, "which is all, unread or read."),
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
    assert names[at - 2 : at] == ["find_emails", "read_email"]
    assert not {"search_threads", "get_thread"} & set(names)
