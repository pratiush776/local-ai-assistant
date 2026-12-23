"""The Gmail shaper (`mcp/shapers/gmail.py`): the Google search words `find_emails`
writes from its arguments, the list it shows (its rows, never their ids, the model told
only how many) and the rows with previews for a question about it, the cleaned
conversation `read_email` gives within `RESULT_CHARS` for an email named by its number
on the list a reply was written from, and the sources the app cites. `mark_emails`:
each action on the double's labels, every one asked first, its card, Gmail's own labels
refused, the permission check, the emails named by number or found from a description,
and what is fetched to name them. The definition naming a shaper, in the settings.

Against the Gmail double over stdio, on `tests/gmail_double/synthetic_mailbox.json` (its
dates as written, today pinned to 2026-11-28) and on mailboxes written per test. A
number names a row of the list a chat showed (`Chat`: the snapshot the turn engine
records). Local time is pinned to UTC. No model, no network.
"""

import json
import re
import sys
import time
from contextlib import ExitStack, contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest
from fake_model_server import final, reply, tool_call

from assistant import mail_copy, mail_view, mcp
from assistant.agent import engine, security, snapshot
from assistant.app_view import Ref, What
from assistant.conversations import record
from assistant.conversations import store as conversations
from assistant.knowledge import rag
from assistant.mcp import demo, settings
from assistant.mcp.keychain import KeychainProblem
from assistant.mcp.settings import Server
from assistant.mcp.shapers import gmail as shaper
from assistant.tools import registry, store
from assistant.tools.tool import Card, Row, ToolResult, in_turn
from gmail_double.mailbox import message_id

SYNTHETIC = Path(__file__).with_name("gmail_double") / "synthetic_mailbox.json"
TODAY = "2026-11-28"
TRIP, SALE, PARTY, INVOICE = (
    message_id(i) for i in ("trip-1", "sale", "party", "invoice")
)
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


class Chat:
    """A chat whose turn showed a list of emails (its snapshot, as the turn engine
    records a tool's ``data["shown"]``): a request asked for in a reply written from
    it names that list's rows by their numbers (`run`, `check`, `card`)."""

    def __init__(self, db: Path, shown: dict) -> None:
        self.db = db
        self.thread = conversations.create_thread(db_path=db)
        record.append_user(self.thread, "t1", "my mail", surface="web", db_path=db)
        kept = snapshot.from_tool("call_0", shown)
        snapshot.record(self.thread, "t1", kept, db_path=db)

    @contextmanager
    def _asked(self, name: str, arguments: dict):
        asked = record.append_assistant(
            self.thread,
            "t1",
            "",
            requests=[{"name": name, "arguments": arguments}],
            stop_reason=None,
            db_path=self.db,
        )
        with snapshot.request(self.thread, asked.payload["requests"][0]["id"], self.db):
            yield

    def run(self, name: str, arguments: dict) -> ToolResult:
        with self._asked(name, arguments):
            return registry.run(name, arguments)

    def check(self, name: str, arguments: dict) -> str | None:
        with self._asked(name, arguments):
            return registry.check(name, arguments)

    def card(self, name: str, arguments: dict) -> Card:
        with self._asked(name, arguments):
            return registry.card(name, arguments)


@pytest.fixture
def chat(tmp_path):
    """`chat(found)`: a `Chat` whose list is the one the `find_emails` result `found`
    showed; `chat(rows=ids)`: one whose list holds those emails, in that order."""

    def make(found: ToolResult | None = None, rows: tuple[str, ...] = ()) -> Chat:
        if found is not None:
            return Chat(tmp_path / "chat.db", found.data["shown"])
        shown = {
            "app": "mail",
            "what": What(None, None, "emails"),
            "rows": [(Ref("mail", i), n) for n, i in enumerate(rows, start=1)],
            "open": None,
        }
        return Chat(tmp_path / "chat.db", shown)

    return make


def find(**arguments) -> ToolResult:
    return registry.run("find_emails", arguments)


def listed(result: ToolResult) -> list[str]:
    """The ids of the emails a `find_emails` result showed, in their order."""
    if not result.data:
        return []
    return [ref.id for ref, _ in result.data["shown"]["rows"]]


def opened(chat, found: ToolResult, number: int, **arguments) -> ToolResult:
    """`read_email` for the email numbered `number` on the list `found` showed."""
    return chat(found).run("read_email", {"number": number, **arguments})


# ---------- (a) the arguments and the search they write ----------


@pytest.mark.parametrize(
    ("arguments", "query", "found"),
    [
        ({}, "in:inbox -category:promotions", [INVOICE, PARTY, TRIP]),
        ({"which": "unread"}, "in:inbox is:unread -category:promotions", [PARTY]),
        ({"which": "read"}, "in:inbox is:read -category:promotions", [INVOICE, TRIP]),
        ({"sender": "Tom Reyes"}, 'from:"Tom Reyes"', [PARTY]),
        ({"sender": "my tom"}, "from:tom", [PARTY]),
        ({"sender": "The Tom"}, "from:Tom", [PARTY]),
        ({"words": "invoice"}, "invoice", [INVOICE]),
        # what is looked for by its sender or its words is found among the adverts too
        ({"sender": "shoply"}, "from:shoply", [SALE]),
        (
            {"newer_than_days": "5"},
            "in:inbox newer_than:5d -category:promotions",
            [INVOICE, PARTY],
        ),
        (
            {"has_attachment": "true"},
            "in:inbox has:attachment -category:promotions",
            [INVOICE],
        ),
        ({"include_promotions": True}, "in:inbox", [INVOICE, PARTY, SALE, TRIP]),
        # adverts and newsletters alone
        ({"which": "promotions"}, "in:inbox category:promotions", [SALE]),
        (
            {"which": "promotions", "sender": "shoply"},
            "from:shoply category:promotions",
            [SALE],
        ),
        (
            {"words": " ", "sender": "", "which": ""},
            "in:inbox -category:promotions",
            [INVOICE, PARTY, TRIP],
        ),
    ],
)
def test_each_argument_writes_its_search(calls, arguments, query, found):
    result = find(**arguments)
    assert not result.failed, str(result)
    search = (
        "search_threads",
        {"query": query, "pageSize": mail_view.BATCH, "view": "THREAD_VIEW_SUMMARY"},
    )
    assert calls == [search]
    assert listed(result) == found


@pytest.fixture
def one_advert(mailbox):
    """A mailbox that holds one advert and nothing else."""
    [sale] = [
        e for e in json.loads(SYNTHETIC.read_text())["emails"] if e["id"] == "sale"
    ]
    return mailbox([sale])


def test_adverts_are_counted_with_the_same_filters_when_nothing_is_shown(
    one_advert, monkeypatch
):
    asked, real = [], one_advert.fetch
    monkeypatch.setattr(
        one_advert,
        "fetch",
        lambda server, entry, given: (asked.append(given), real(server, entry, given))[
            1
        ],
    )
    result = find(which="unread")
    assert asked[-1] == {
        "query": "in:inbox is:unread category:promotions",
        "pageSize": 50,
        "view": "THREAD_VIEW_IDS_ONLY",
    }
    assert str(result) == (
        "No emails matched (unread only). Try other or fewer words. 1 advert not shown."
    )


def test_adverts_are_not_counted_when_emails_are_shown(calls):
    find()
    assert [name for name, _ in calls] == ["search_threads"]


def test_with_promotions_nothing_is_counted(calls):
    find(include_promotions="yes")
    assert len(calls) == 1


def test_a_failed_count_of_the_adverts_says_nothing_about_them(one_advert, monkeypatch):
    real = one_advert.fetch

    def fetch(server_name, entry, arguments):
        if arguments.get("view") == "THREAD_VIEW_IDS_ONLY":
            return ToolResult("gmail did not answer within 20 s.", failed=True)
        return real(server_name, entry, arguments)

    monkeypatch.setattr(one_advert, "fetch", fetch)
    assert str(find(which="unread")) == (
        "No emails matched (unread only). Try other or fewer words."
    )


@pytest.mark.parametrize(
    ("arguments", "said"),
    [
        ({"newer_than_days": True}, "days is a whole number, such as 5."),
        ({"which": "flagged"}, "Only unread, starred or promotions can be asked for."),
        ({"has_attachment": "maybe"}, "has_attachment is true or false."),
    ],
)
def test_an_argument_that_can_not_be_read_is_a_failed_result(calls, arguments, said):
    result = find(**arguments)
    assert (result.failed, str(result)) == (True, said)
    assert calls == []


def test_a_list_is_one_batch_and_how_many_is_not_an_argument(calls):
    result = find(count=3)
    assert result.failed and "has no argument 'count'" in str(result)
    assert calls == []
    assert "count" not in registry.get("find_emails").parameters["properties"]


# ---------- (b) the text the model reads ----------


def test_the_listing_tells_the_model_how_many_and_no_id(
    synthetic,
):
    result = find()
    assert str(result) == (
        "Mail is now open on the screen, showing 3 emails (the newest). The user can "
        "see them. If they asked you to read them out, say all of them from here; else "
        "do not. Not in this list: what is under Promotions, adverts and newsletters."
    )
    assert result.data["answer"] == "Here are your 3 latest emails."
    for id in listed(result):
        assert id not in str(result)


def test_a_list_without_promotions_says_so_and_no_other_does(synthetic):
    for arguments in ({"newer_than_days": 5}, {"which": "unread"}):
        assert str(find(**arguments)).endswith(shaper.NO_PROMOTIONS)
    for arguments in ({"sender": "tom"}, {"words": "invoice"}, {"which": "promotions"}):
        assert "Promotions, " not in str(find(**arguments))
    adverts = find(which="promotions")
    assert "showing 1 email (under Promotions)." in str(adverts)
    assert adverts.data["shown"]["what"].label == "emails under Promotions"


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


def test_a_listing_opens_nothing(calls):
    find(which="unread", newer_than_days=30)
    find(words="coast")
    assert "get_thread" not in [name for name, _ in calls]


# ---------- (d) a long marketing email ----------


@pytest.fixture
def adverts(synthetic):
    """Shoply's emails listed, adverts too: the sale is number 1."""
    found = find(sender="shoply", include_promotions=True)
    assert listed(found) == [SALE]
    return found


def test_a_marketing_email_is_read_without_its_link_addresses(adverts, chat):
    raw = json.loads(SYNTHETIC.read_text())["emails"][2]
    assert raw["id"] == "sale"
    result = opened(chat, adverts, 1)
    assert not result.failed
    assert len(result) <= shaper.RESULT_CHARS
    assert all(len(url) <= shaper.LINK_MOST for url in URL.findall(result))
    assert "[image:" not in result and "<https://" not in result
    assert "[link: click.shoply.example.com]" in result
    assert "\n> [link: click.shoply.example.com]\n>\n> [link: click.shoply" in result
    assert "Shop women's coats" in result and "Unsubscribe" in result


def test_too_long_with_find_is_focused_on_what_was_asked(adverts, chat, monkeypatch):
    asked = []

    def focus(query, text, *, budget_chars):
        asked.append((query, budget_chars))
        return "Members get an extra 10% off"

    monkeypatch.setattr(rag, "focus", focus)
    monkeypatch.setattr(shaper, "RESULT_CHARS", 400)
    result = opened(chat, adverts, 1, find="member discount")
    [(query, budget)] = asked
    assert query == "member discount" and 0 < budget < 400
    assert len(result) <= 400
    assert str(result) == (
        "Winter sale starts now\n\n"
        "From: Shoply <deals@shoply.example.com> | Wed 07:30 | to: owner@example.com\n"
        "> Members get an extra 10% off\n" + shaper.LEFT_OUT
    )


def test_too_long_without_find_keeps_the_start(adverts, chat, monkeypatch):
    monkeypatch.setattr(rag, "focus", lambda *a, **k: pytest.fail("not focused"))
    monkeypatch.setattr(shaper, "RESULT_CHARS", 400)
    result = str(opened(chat, adverts, 1))
    assert len(result) <= 400 and result.endswith(f"\n{shaper.LEFT_OUT}")
    assert result.startswith("Winter sale starts now\n\nFrom: Shoply ")


def test_a_failed_focus_keeps_the_start(adverts, chat, monkeypatch):
    def broken(*args, **kwargs):
        raise ConnectionError("no embedder")

    monkeypatch.setattr(rag, "focus", broken)
    monkeypatch.setattr(shaper, "RESULT_CHARS", 400)
    result = str(opened(chat, adverts, 1, find="socks"))
    assert len(result) <= 400 and result.endswith(f"\n{shaper.LEFT_OUT}")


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


def test_a_conversation_reads_each_message_without_the_quoted_ones(mailbox, chat):
    mailbox([{**CONVERSATION[0], "read": False}, CONVERSATION[1]])
    found = find(which="unread")
    result = opened(chat, found, 1)
    # the model reads it oldest first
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
    # the page shows it newest first, each message saying whether it is unread
    page = mail_view.PROVIDER.open(listed(found)[0])
    assert page["subject"] == "Hiking trip on Saturday"
    assert page["messages"] == [
        {
            "who": "owner@example.com",
            "when": "Today, 9:27 AM",
            "text": "Yes, count me in.",
            "unread": False,
        },
        {
            "who": "Mark Davies",
            "when": "Yesterday, 2:10 PM",
            "text": "Are you up for the hike on Saturday?\n\nMark",
            "unread": True,
        },
    ]
    assert page["text"] == str(result)


def test_too_long_without_find_cuts_the_older_messages_and_keeps_the_newest(
    mailbox, chat, monkeypatch
):
    long = [{**CONVERSATION[0], "body": "Plan: " + "walk on, " * 200}, CONVERSATION[1]]
    mailbox(long)
    monkeypatch.setattr(shaper, "RESULT_CHARS", 700)
    result = str(opened(chat, find(), 1))
    assert len(result) <= 700
    older = result.split("to: owner@example.com\n")[1].split("\nAttachments:")[0]
    assert older == "> " + ("Plan: " + "walk on, " * 200)[: shaper.OLDER_MESSAGE_CHARS]
    assert result.endswith(
        f"cc: ann@example.com\n> Yes, count me in.\n{shaper.LEFT_OUT}"
    )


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


ME = security.OWNER
MARK, SARAH, ANN = "mark@example.com", "sarah@example.com", "ann@example.com"
NAMES = [
    {"displayName": "Mark Davies", "emailAddress": MARK},
    {"displayName": "Sarah Baker", "emailAddress": SARAH},
]


def message(sender: str, to: list[str], cc: list[str] = ()) -> dict:
    """A message as a summary gives it, written by `sender` to `to` (and `cc`)."""
    return {
        "sender": sender,
        "toRecipients": to,
        "ccRecipients": list(cc),
        "addressDisplayNames": NAMES,
        "subject": f"From {sender}",
        "labelIds": ["SENT"] if sender == ME else ["INBOX"],
    }


@pytest.mark.parametrize(
    ("messages", "sender"),
    [
        # the others in the order they first wrote, then the owner
        (
            [message(MARK, [ME]), message(ME, [MARK]), message(ANN, [ME, MARK])],
            "Mark Davies, ann@example.com, me",
        ),
        ([message(MARK, [ME]), message(ME, [MARK])], "Mark Davies, me"),
        ([message(MARK, [ME])], "Mark Davies"),  # a single email: its sender
        # only the owner's: who it was sent to, to and cc, the owner left out
        ([message(ME, [SARAH, ME], cc=[ANN])], "To: Sarah Baker, ann@example.com"),
        ([message(ME, [SARAH]), message(ME, [SARAH])], "To: Sarah Baker"),
        ([message(ME, [])], "me"),  # sent to no one it names
    ],
)
def test_a_rows_sender_names_the_conversations_people(messages, sender):
    row = shaper.item({"id": "t", "messages": messages})

    assert row.fields["sender"] == sender
    # the model's row names the newest message's sender, as it did
    assert row.line.split(" | ")[0] == shaper._sender(messages[-1])


# ---------- (f) the number read_email is given ----------


def test_a_number_not_on_the_list_says_how_many_it_has(synthetic, chat):
    result = opened(chat, find(), 9)
    assert result.failed
    assert str(result) == snapshot.NO_SUCH_ROW.format(
        noun="email", n=9, count="3 emails"
    )


def test_a_number_with_no_list_asks_which(synthetic):
    result = registry.run("read_email", {"number": 2})
    assert result.failed
    assert str(result) == snapshot.NOTHING_AT_ALL.format(nouns="emails", n=2)


def test_a_number_written_as_text_is_forgiven(synthetic, chat):
    result = opened(chat, find(), " 2 ")
    assert not result.failed
    assert str(result).startswith(
        "Tom & Jerry's party\n\nFrom: Tom Reyes <tom@example.net>"
    )


def test_an_email_gmail_no_longer_has_is_named_by_its_number(synthetic, chat):
    gone = "0123456789abcdef"
    result = chat(rows=(INVOICE, gone)).run("read_email", {"number": 2})
    assert result.failed
    assert str(result) == "Email 2 is no longer in Gmail: it could not be opened."


# ---------- (g) the sources the app cites ----------


def test_an_opened_conversation_is_a_source_and_a_listing_is_none(
    synthetic, chat, monkeypatch
):
    monkeypatch.setattr(security, "OWNER", "owner@example.com")
    found = find(words="coast")
    assert "evidence" not in found.data  # a listing opened nothing
    read = opened(chat, found, 1)
    [evidence] = read.data["evidence"]
    assert (evidence.text, evidence.source, evidence.score) == (str(read), "mail", 1.0)
    # by its conversation id, never by its address in Gmail, which names the owner
    [ref] = [ref for ref, n in found.data["shown"]["rows"] if n == 1]
    assert evidence.id == f"mail:{ref.id}"
    assert "mail.google.com" not in repr(evidence)
    # the owner's own reply is the newest message: the sender named is the other one's
    assert (evidence.title, evidence.sender, evidence.address) == (
        "Trip to the coast",
        "Mara Lind",
        "mara@example.org",
    )
    assert evidence.date.startswith("2026-11-20")


def test_in_a_turn_an_opened_conversation_starts_with_its_source_tag(synthetic, chat):
    found = find(words="coast")
    plain = opened(chat, found, 1)
    asked = []

    def number(evidence_id: str) -> int:
        asked.append(evidence_id)
        return 3

    with in_turn("chat", "turn-1", number=number):
        read = opened(chat, found, 1)
    # the tag on the head line, before the subject; the email's words as they were
    [evidence] = read.data["evidence"]
    assert asked == [evidence.id]
    assert str(read) == f"[S3] {plain}"
    assert str(read).startswith("[S3] Trip to the coast")
    assert evidence.text == str(plain)


def test_with_no_message_of_the_owner_the_newest_names_the_sender(synthetic, chat):
    assert security.OWNER not in ("owner@example.com", "mara@example.org")
    [evidence] = opened(chat, find(words="coast"), 1).data["evidence"]
    assert (evidence.sender, evidence.address) == (None, "owner@example.com")
    assert evidence.date.startswith("2026-11-21")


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
# each email's number on the list a marking chat shows (the inbox, adverts too)
NUMBER = {HIKE: 1, BILL: 2, SHOP: 3}
READONLY = "https://www.googleapis.com/auth/gmail.readonly"
MESSAGES_MODIFY = "https://www.googleapis.com/auth/gmail.messages.modify"
LABELS_CREATE = "https://www.googleapis.com/auth/gmail.labels.create"
WIDER = (
    "Changing emails needs a wider Gmail sign-in. Tell the user to sign in under "
    "Connections in Settings. Nothing was changed."
)


@pytest.fixture
def marking(mailbox, chat, monkeypatch):
    """The double over `MARKING`, connected for the test, its inbox (adverts too)
    listed in `.chat` (`NUMBER`): `.hub`, and `.calls`, each call the shaper makes
    through the hub after the listing (entry, arguments)."""
    hub = mailbox(MARKING)
    found = find(include_promotions=True)
    assert listed(found) == [HIKE, BILL, SHOP]
    made = []
    real = hub.fetch

    def fetch(server_name, entry, arguments):
        made.append((entry.name, arguments))
        return real(server_name, entry, arguments)

    monkeypatch.setattr(hub, "fetch", fetch)
    return SimpleNamespace(hub=hub, calls=made, real=real, chat=chat(found))


def numbered(emails, action, label=None) -> dict:
    arguments = {"numbers": [NUMBER[e] for e in emails], "action": action}
    if label is not None:
        arguments["label"] = label
    return arguments


def mark(marking, emails, action, label=None) -> ToolResult:
    """`mark_emails` on `emails` by their numbers on the marking chat's list."""
    return marking.chat.run("mark_emails", numbered(emails, action, label))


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


def changed(said: str, *ids: str, by_number: bool = True) -> str:
    """A result's lines for the emails `ids` changed as `said`: each by its sender and
    subject, and its number on the list when it was named by one."""
    many = "1 email" if len(ids) == 1 else f"{len(ids)} emails"
    lines = [f"{said}: {many}:"]
    for i in ids:
        number = f" (email {NUMBER[i]})" if by_number else ""
        lines.append(f"- {NAMED[i][0]}: {NAMED[i][1]}{number}")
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
    result = mark(marking, [thread], action)
    assert not result.failed, str(result)
    assert str(result) == changed(said, thread)
    assert result.data["changed"] == [Ref("mail", thread)]
    assert labels_now(marking, thread)[0] == after


def test_the_undoing_actions_change_the_labels_back(marking):
    mark(marking, [BILL], "star")
    assert str(mark(marking, [BILL], "unstar")) == changed("Unstarred", BILL)
    assert labels_now(marking, BILL) == [["INBOX"]]
    mark(marking, [BILL], "archive")
    assert str(mark(marking, [BILL], "inbox")) == changed(
        "Moved back to the inbox", BILL
    )
    assert labels_now(marking, BILL) == [["INBOX"]]


def test_a_change_reaches_every_message_and_the_next_search(marking):
    # opened, the conversation's text is kept: its row reads every message, and its
    # older message is unread
    before = mail_view.PROVIDER.open(HIKE)
    assert [m["unread"] for m in before["messages"]] == [False, True]
    row = mail_view.PROVIDER.get([HIKE])[HIKE]
    assert (row.fields["count"], row.fields["unread"]) == (2, True)
    assert str(mark(marking, [HIKE, SHOP], "read")) == changed(
        "Marked read", HIKE, SHOP
    )
    assert labels_now(marking, HIKE) == [["INBOX"], ["SENT"]]
    # the copy follows at once, in the row and in the kept text
    assert mail_view.PROVIDER.get([HIKE])[HIKE].fields["unread"] is False
    made = len(marking.calls)
    after = mail_view.PROVIDER.open(HIKE)
    assert marking.calls[made:] == []  # the kept text, not Gmail's
    assert [m["unread"] for m in after["messages"]] == [False, False]
    assert "No emails matched" in str(find(which="unread", include_promotions=True))
    mark(marking, [HIKE], "archive")
    assert labels_now(marking, HIKE) == [[], ["SENT"]]
    assert listed(find()) == [BILL]


@pytest.mark.parametrize(
    "action",
    [
        "read",
        "unread",
        "star",
        "unstar",
        "inbox",
        " READ ",
        "archive",
        "label",
        "unlabel",
        "delete",
        "",
        None,
        5,
        ["read"],
    ],
)
def test_every_action_asks_first(action):
    assert registry.asks("mark_emails", {"numbers": [1], "action": action}) is True
    assert registry.asks("mark_emails", {"numbers": [1]}) is True


def test_in_a_turn_a_mark_asks_and_nothing_is_sent_before_the_yes(
    marking, model_server, tmp_path
):
    db = tmp_path / "app.db"
    model_server.script(
        final(tool_calls=[tool_call("find_emails", {"include_promotions": True})]),
        reply("Held back."),  # after the list: asks for no tool, dropped unseen
        final(tool_calls=[tool_call("mark_emails", numbered([HIKE], "read"))]),
        final(tool_calls=[tool_call("mark_emails", numbered([BILL], "archive"))]),
    )

    list(engine.run_turn("t", "show me my mail", surface="gui", db_path=db))
    read = list(engine.run_turn("t", "mark 1 read", surface="gui", db_path=db))

    pause = read[-1]
    assert (pause.kind, pause.text) == ("approval_request", "mark_emails")
    assert pause.data["decision"]["kind"] == "email"
    assert pause.data["decision"]["title"] == "Mark this email read?"
    assert pause.data["decision"]["refs"] == [{"kind": "mail", "id": HIKE}]
    assert labels_now(marking, HIKE)[0] == ["INBOX", "UNREAD"]  # nothing sent yet

    declined = list(
        engine.resolve_approval("t", pause.data["request_id"], False, db_path=db)
    )
    assert (declined[-1].kind, declined[-1].text) == ("done", engine.LEFT)
    assert labels_now(marking, HIKE)[0] == ["INBOX", "UNREAD"]

    archive = list(engine.run_turn("t", "archive 2", surface="gui", db_path=db))
    assert archive[-1].data["decision"]["title"] == "Archive this email?"
    approved = list(
        engine.resolve_approval("t", archive[-1].data["request_id"], True, db_path=db)
    )
    [result] = [e for e in approved if e.kind == "tool_result"]
    assert result.data["ok"]
    assert changed("Archived", BILL) in result.data["result"]  # inside the fence
    [event] = [e for e in approved if e.kind == "changed"]
    assert event.data == {"refs": [{"kind": "mail", "id": BILL}]}
    assert labels_now(marking, BILL)[0] == []


def test_the_archive_card_names_each_email_by_number_subject_and_sender(marking):
    one = marking.chat.card("mark_emails", numbered([BILL], "archive"))
    assert one == Card(
        kind="email",
        title="Archive this email?",
        action="Archive",
        rows=(Row("Email", "2 · Your bill"), Row("From", "billing@power.example")),
        note=(
            'It leaves the inbox and stays in All Mail. "Move it back to the inbox" '
            "undoes it."
        ),
        done="Archived",
        not_done="Not archived",
        failed="Couldn't archive",
        refs=(Ref("mail", BILL),),
    )
    two = marking.chat.card("mark_emails", {"numbers": "1, 3", "action": "archive"})
    assert two.title == "Archive 2 emails?"
    # a conversation is named by its newest message
    assert two.rows == (
        Row("Email", "1 · Re: Hiking trip"),
        Row("From", "owner@example.com"),
        Row("Email", "3 · Sale"),
        Row("From", "Shop"),
    )
    assert two.refs == (Ref("mail", HIKE), Ref("mail", SHOP))
    assert two.note == (
        'They leave the inbox and stay in All Mail. "Move them back to the inbox" '
        "undoes it."
    )


def test_label_creates_a_missing_label_once_and_says_so(marking):
    card = marking.chat.card("mark_emails", numbered([HIKE, BILL], "label", "Taxes"))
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

    result = mark(marking, [HIKE, BILL], "label", "Taxes")
    assert str(result) == changed('Labelled "Taxes" (a new label)', HIKE, BILL)
    assert result.data["answer"] == "Labelled Taxes: emails 1 and 2."
    assert sent(marking) == ["create_label", "label_thread", "label_thread"]
    assert labels_now(marking, HIKE) == [
        ["INBOX", "UNREAD", "Label_1"],
        ["SENT", "Label_1"],
    ]
    assert listed(find(words="label")) == []  # a label is not a word of the text

    # the label exists now: found by name in any case, never made again
    again = marking.chat.card("mark_emails", numbered([SHOP], "label", "taxes"))
    assert (again.title, again.note) == ('Label this email "Taxes"?', None)
    marking.calls.clear()
    assert str(mark(marking, [SHOP], "label", "taxes")) == changed(
        'Labelled "Taxes"', SHOP
    )
    assert sent(marking) == ["label_thread"]


def test_unlabel_removes_the_users_label_and_names_their_labels_when_missing(marking):
    assert marking.chat.check("mark_emails", numbered([HIKE], "unlabel", "Taxes")) == (
        'No label "Taxes" among the user\'s labels. The user has no labels of their own.'
    )
    mark(marking, [HIKE], "label", "Taxes")
    assert marking.chat.check("mark_emails", numbered([HIKE], "unlabel", "Bills")) == (
        'No label "Bills" among the user\'s labels. Their labels: Taxes.'
    )
    card = marking.chat.card("mark_emails", numbered([HIKE], "unlabel", "TAXES"))
    assert card == Card(
        kind="email",
        title='Remove the label "Taxes" from this email?',
        action="Remove label",
        rows=(Row("Email", "1 · Re: Hiking trip"), Row("From", "owner@example.com")),
        note=None,
        done="Label removed",
        not_done="Label kept",
        failed="Couldn't remove the label",
        refs=(Ref("mail", HIKE),),
    )
    assert str(mark(marking, [HIKE], "unlabel", "TAXES")) == changed(
        'Removed the label "Taxes"', HIKE
    )
    assert labels_now(marking, HIKE) == [["INBOX", "UNREAD"], ["SENT"]]


@pytest.mark.parametrize(
    ("action", "name", "said"),
    [
        (
            "label",
            "Trash",
            'The action "label" does not work on it. Nothing was changed.',
        ),
        (
            "label",
            "SPAM",
            'The action "label" does not work on it. Nothing was changed.',
        ),
        (
            "label",
            "all mail",
            'The action "label" does not work on it. Nothing was changed.',
        ),
        (
            "label",
            "Category_Social",
            'The action "label" does not work on it. Nothing was changed.',
        ),
        (
            "unlabel",
            "important",
            'The action "unlabel" does not work on it. Nothing was changed.',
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
    result = mark(marking, [HIKE], action, name)
    assert result.failed
    assert (
        str(result)
        == f"\"{name}\" is one of Gmail's own labels, not one of the user's. {said}"
    )
    assert sent(marking) == []
    assert marking.calls == []  # refused before anything is asked of Google


def test_a_system_label_google_lists_is_refused_by_its_name_too(marking, monkeypatch):
    monkeypatch.setattr(shaper, "RESERVED", frozenset())
    result = mark(marking, [HIKE], "label", "Chat")
    assert str(result) == (
        "\"Chat\" is one of Gmail's own labels, not one of the user's. The action "
        '"label" does not work on it. Nothing was changed.'
    )
    assert [name for name, _ in marking.calls] == ["list_labels"]


SAY_WHICH = (
    "Say which emails to change: their numbers in the list on the screen, who sent "
    "them, words they contain, or only the unread or starred ones. Nothing was changed."
)


@pytest.mark.parametrize(
    ("arguments", "said"),
    [
        ({"numbers": [], "action": "read"}, SAY_WHICH),
        ({"numbers": " ", "action": "read"}, SAY_WHICH),
        ({"action": "read", "count": 3}, SAY_WHICH),
        (
            {"numbers": list(range(1, 12)), "action": "read"},
            "At most 10 emails can be changed at a time; these are 11. Nothing was changed.",
        ),
        (
            {"numbers": [1], "action": "delete"},
            "action is one of read, unread, star, unstar, archive, inbox, label, unlabel.",
        ),
        (
            {"numbers": [1], "action": "label"},
            'The action "label" needs label: the name of the label.',
        ),
        (
            {"numbers": [1], "action": "unlabel", "label": " "},
            'The action "unlabel" needs label: the name of the label.',
        ),
    ],
)
def test_arguments_that_can_not_be_read_are_refused_before_anything_is_sent(
    marking, arguments, said
):
    assert marking.chat.check("mark_emails", arguments) == said
    assert marking.calls == []


def test_numbers_are_forgiven_their_form(marking):
    result = marking.chat.run("mark_emails", {"numbers": "1, 2 1", "action": "star"})
    assert str(result) == changed("Starred", HIKE, BILL)


def test_a_number_not_on_the_list_is_refused_in_check(marking):
    result = marking.chat.run("mark_emails", {"numbers": [2, 7], "action": "archive"})
    assert result.failed
    assert str(result) == (
        snapshot.NO_SUCH_ROW.format(noun="email", n=7, count="3 emails")
        + " Nothing was changed."
    )
    assert sent(marking) == []
    assert labels_now(marking, BILL) == [["INBOX"]]


def test_an_email_gone_from_gmail_is_named_and_the_rest_are_changed(
    marking, monkeypatch
):
    real = marking.hub.fetch

    def fetch(server_name, entry, arguments):
        if entry.name == "label_thread" and arguments["threadId"] == BILL:
            return ToolResult(mail_copy.NOT_FOUND, failed=True)
        return real(server_name, entry, arguments)

    monkeypatch.setattr(marking.hub, "fetch", fetch)
    result = mark(marking, [HIKE, BILL], "star")
    assert result.failed
    assert str(result) == (
        changed("Starred", HIKE)
        + "\nNot changed: billing@power.example: Your bill (email 2) (it is no "
        "longer in Gmail)."
    )
    assert result.data["changed"] == [Ref("mail", HIKE)]
    assert "answer" not in result.data  # not every email changed: the model says so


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
    result = mark(marking, [HIKE, BILL], "star")
    assert result.failed
    assert str(result) == (
        changed("Starred", HIKE)
        + f"\nbilling@power.example: Your bill (email 2): {lost}"
    )


def test_without_the_permission_nothing_is_asked_or_sent(marking, monkeypatch):
    monkeypatch.setattr(marking.hub, "granted", lambda name: frozenset({READONLY}))
    for action in ("read", "archive"):
        result = mark(marking, [HIKE], action)
        assert result.failed and str(result) == WIDER
    assert marking.chat.check("mark_emails", numbered([HIKE], "archive")) == WIDER
    assert marking.calls == []
    assert labels_now(marking, HIKE)[0] == ["INBOX", "UNREAD"]


def test_making_a_label_needs_its_own_permission(marking, monkeypatch):
    monkeypatch.setattr(
        marking.hub, "granted", lambda name: frozenset({READONLY, MESSAGES_MODIFY})
    )
    assert str(mark(marking, [HIKE], "star")) == changed("Starred", HIKE)
    marking.calls.clear()
    result = mark(marking, [HIKE], "label", "Taxes")
    assert result.failed and str(result) == WIDER
    assert [name for name, _ in marking.calls] == ["list_labels"]

    monkeypatch.setattr(
        marking.hub,
        "granted",
        lambda name: frozenset({READONLY, MESSAGES_MODIFY, LABELS_CREATE}),
    )
    assert not mark(marking, [HIKE], "label", "Taxes").failed
    # the label exists now: labelling with it needs no permission to make one
    monkeypatch.setattr(
        marking.hub, "granted", lambda name: frozenset({READONLY, MESSAGES_MODIFY})
    )
    assert not mark(marking, [BILL], "label", "Taxes").failed


def test_an_unreadable_keychain_refuses_in_plain_words(marking, monkeypatch):
    def locked(name):
        raise KeychainProblem("the Keychain is locked")

    monkeypatch.setattr(marking.hub, "granted", locked)
    assert str(mark(marking, [HIKE], "read")) == (
        "The gmail sign-in could not be read (the Keychain is locked). Nothing was "
        "changed."
    )
    assert marking.calls == []


def test_the_emails_listed_are_named_from_the_copy_and_kept_for_the_yes(marking):
    arguments = numbered([HIKE, BILL], "archive")
    assert marking.chat.check("mark_emails", arguments) is None
    marking.chat.card("mark_emails", arguments)
    assert not marking.chat.run("mark_emails", arguments).failed  # checks again
    # the list put them in the copy: nothing is fetched to name them
    assert [name for name, _ in marking.calls] == ["unlabel_thread", "unlabel_thread"]


def test_an_email_the_copy_lacks_is_fetched_once_to_name_it(marking, chat, monkeypatch):
    mail_copy.erase()
    arguments = {"numbers": [1, 2], "action": "star"}
    unlisted = chat(rows=(HIKE, BILL))

    assert unlisted.check("mark_emails", arguments) is None
    unlisted.card("mark_emails", arguments)
    assert not unlisted.run("mark_emails", arguments).failed
    assert [name for name, _ in marking.calls] == [
        "get_thread",
        "get_thread",
        "label_thread",
        "label_thread",
    ]

    marking.calls.clear()
    monkeypatch.setattr(shaper, "ASKED_SECONDS", 0.0)  # the emails asked about: gone
    assert (
        unlisted.check("mark_emails", {"numbers": [1, 2], "action": "unstar"}) is None
    )
    assert [name for name, _ in marking.calls] == []  # kept in the copy since


def test_a_label_gmail_gives_no_id_for_is_never_sent(marking, monkeypatch):
    real = marking.hub.fetch

    def fetch(server_name, entry, arguments):
        if entry.name == "create_label":
            return {"name": arguments["displayName"], "labelType": "USER"}
        return real(server_name, entry, arguments)

    monkeypatch.setattr(marking.hub, "fetch", fetch)
    result = mark(marking, [HIKE, BILL], "label", "Taxes")
    assert result.failed
    assert str(result) == 'Gmail gave no id for the label "Taxes". Nothing was changed.'
    assert sent(marking) == []  # no label_thread; create_label was answered here


def test_mail_held_back_can_not_be_asked_about(mailbox, chat):
    mailbox(MARKING, approval="ask")
    result = chat(rows=(BILL,)).run("mark_emails", {"numbers": [1], "action": "star"})
    assert result.failed
    assert str(result) == (
        "Google holds one of these emails back until the user allows this assistant "
        'to read it, so it can not be named. Tell the user to run "connections allow '
        'gmail" in the terminal. Nothing was changed.'
    )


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


# ---------- finding by label ----------


def searched(marking) -> list[str]:
    return [a["query"] for name, a in marking.calls if name == "search_threads"]


def test_a_label_finds_its_emails_in_all_mail_adverts_too(marking):
    mark(marking, [HIKE, SHOP], "label", "Taxes")
    mark(marking, [HIKE], "archive")  # out of the inbox: still filed under Taxes
    marking.calls.clear()

    result = find(label="taxes")

    assert searched(marking) == ["label:taxes"]  # no inbox, no adverts left out
    assert listed(result) == [HIKE, SHOP]


def test_a_label_inside_another_is_searched_by_its_path(marking):
    mark(marking, [BILL], "label", "Projects/Alpha")
    marking.calls.clear()

    assert listed(find(label="Projects/Alpha")) == [BILL]
    assert searched(marking) == ["label:projects-alpha"]


def test_starred_is_found_like_a_label(marking):
    mark(marking, [BILL], "star")
    marking.calls.clear()

    result = find(label="Starred")

    assert searched(marking) == ["is:starred"]
    assert listed(result) == [BILL]


def test_a_label_the_user_does_not_have_names_their_labels(marking):
    mark(marking, [BILL], "label", "Taxes")

    result = find(label="Taxis")

    assert (
        str(result) == 'No label "Taxis" among the user\'s labels. Their labels: Taxes.'
    )


@pytest.mark.parametrize(
    ("name", "said"),
    [
        ("unread", "Unread is no label: ask for only the unread emails."),
        (
            "Inbox",
            "The inbox is no label: it is what is looked through without one.",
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

    assert str(result) == changed("Starred", BILL, by_number=False)
    assert result.data["answer"] == "Starred: 1 email."  # how many, never the subject
    # all mail, adverts too: the user pointed at it; found once, and those changed
    assert searched(marking) == ["bill"]
    assert labels_now(marking, BILL)[0] == ["INBOX", "STARRED"]


def test_a_sender_finds_their_newest_email(marking):
    assert str(describe("read", sender="Mark")) == changed(
        "Marked read", HIKE, by_number=False
    )
    assert searched(marking) == ["from:Mark"]


def test_count_takes_the_newest_matches(marking):
    both = describe("read", which="unread", count=10)
    assert str(both) == changed("Marked read", HIKE, SHOP, by_number=False)
    assert searched(marking) == ["in:inbox is:unread"]

    one = describe("star", which="all")  # count 1, of three in the inbox
    assert str(one) == changed("Starred", HIKE, by_number=False)


@pytest.mark.parametrize(
    ("action", "query"),
    [
        ("read", "from:Mark is:unread"),
        ("unread", "from:Mark is:read"),
        ("star", "from:Mark -is:starred"),
        ("unstar", "from:Mark is:starred"),
        ("archive", "from:Mark in:inbox"),
        ("inbox", "from:Mark -in:inbox"),
        ("label", "from:Mark -label:old-taxes"),
        ("unlabel", "from:Mark label:old-taxes"),
    ],
)
def test_the_newest_one_is_taken_as_it_is_and_of_all_those_the_change_is_for(
    marking, action, query
):
    named = {"label": "Old taxes"} if action.endswith("label") else {}
    mark(marking, [BILL], "label", "Old taxes")
    marking.calls.clear()

    describe(action, sender="Mark", **named)
    describe(action, sender="Mark", count=10, **named)

    assert searched(marking) == ["from:Mark", query]


def test_more_than_one_card_shows_are_changed_in_rounds(mailbox, chat):
    mailbox(
        [
            _email(
                f"b{n}", timestamp=f"2026-11-{n}T10:00:00", sender="bank@example.com"
            )
            for n in range(11, 23)
        ]
    )
    room, every = chat(find()), {"action": "archive", "sender": "bank", "count": 10}

    card, result = asked_then_run(room, every)
    assert card.title == "Archive 10 emails?"
    assert card.note.startswith("More match: these are the newest 10. They leave the")
    assert result.endswith(
        "\nMore emails match. The same request changes the next ones."
    )
    assert result.data["answer"] == "Archived: 10 emails. More are left."

    card, result = asked_then_run(room, every)
    assert (card.title, card.note[:15]) == ("Archive 2 emails?", "They leave the ")
    assert "More" not in result
    assert result.data["answer"] == "Archived: 2 emails."

    assert room.check("mark_emails", every) == (
        "No emails matched (sender: bank) that this would change. Nothing was changed."
    )


def test_a_description_that_matches_nothing_changes_nothing(marking):
    result = describe("read", sender="Nobody")
    assert (result.failed, str(result)) == (
        True,
        "No emails matched (sender: Nobody). Nothing was changed.",
    )
    assert sent(marking) == []


def test_starred_is_a_which_in_marking_and_finding(marking):
    mark(marking, [BILL], "star")
    marking.calls.clear()
    assert listed(find(which="starred")) == [BILL]
    assert str(describe("unstar", which="starred")) == changed(
        "Unstarred", BILL, by_number=False
    )
    assert searched(marking) == ["is:starred", "is:starred"]


def test_numbers_win_over_a_description(marking):
    assert str(mark(marking, [BILL], "star")) == changed("Starred", BILL)
    marking.calls.clear()
    result = marking.chat.run(
        "mark_emails", {"action": "unstar", "numbers": [2], "sender": "Mark"}
    )
    assert str(result) == changed("Unstarred", BILL)
    assert searched(marking) == []


def asked_then_run(chat: Chat, arguments: dict, between=lambda: None):
    """`mark_emails` asked about as the turn engine asks (its check and card under
    the request, the card's refs kept in the request's ``approval_requested`` note),
    `between` run while the question waits, then run at the yes. (card, result)."""
    asked = record.append_assistant(
        chat.thread,
        "t1",
        "",
        requests=[{"name": "mark_emails", "arguments": arguments}],
        stop_reason=None,
        db_path=chat.db,
    )
    request_id = asked.payload["requests"][0]["id"]
    with snapshot.request(chat.thread, request_id, chat.db):
        assert registry.check("mark_emails", arguments) is None
        card = registry.card("mark_emails", arguments)
    record.append_note(
        chat.thread,
        "t1",
        "approval_requested",
        {
            "request_id": request_id,
            "decision": {"refs": [ref.page() for ref in card.refs]},
        },
        db_path=chat.db,
    )
    between()
    with snapshot.request(chat.thread, request_id, chat.db):
        return card, registry.run("mark_emails", arguments)


def test_an_asked_description_changes_the_emails_the_question_named(marking):
    card, result = asked_then_run(marking.chat, {"action": "archive", "words": "bill"})

    assert (card.title, card.rows, card.refs) == (
        "Archive this email?",
        (Row("Email", "Your bill"), Row("From", "billing@power.example")),
        (Ref("mail", BILL),),
    )
    assert str(result) == changed("Archived", BILL, by_number=False)
    assert labels_now(marking, BILL)[0] == []
    # found once for the question; the yes acts on the card's emails, no search
    assert searched(marking) == ["bill"]


def test_new_mail_that_matches_after_the_question_is_left_alone(marking):
    arguments = {"action": "archive", "which": "unread", "count": 10}

    card, result = asked_then_run(
        marking.chat,
        arguments,
        between=lambda: mark(marking, [BILL], "unread"),  # now the bill matches too
    )

    assert card.refs == (Ref("mail", HIKE), Ref("mail", SHOP))
    assert str(result) == changed("Archived", HIKE, SHOP, by_number=False)
    assert labels_now(marking, BILL)[0] == ["INBOX", "UNREAD"]  # not asked about
    assert searched(marking) == ["in:inbox is:unread"]


def test_marking_names_emails_so_its_result_is_outside_text():
    tool = registry.get("mark_emails")
    assert tool.outside_text and tool.asks and not tool.sensitive
