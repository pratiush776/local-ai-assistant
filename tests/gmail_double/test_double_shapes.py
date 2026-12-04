"""The shapes Google's server was seen to return on 2026-12-04, served from a small
synthetic mailbox: a two-message conversation, a marketing email, an email with an
attachment, escapes in a snippet, and the search words that compose such queries."""

import json
import re
from datetime import date

import pytest
from double_mailboxes import OWNER, SYNTHETIC

from gmail_double.mailbox import Dates, load, message_id
from gmail_double.server import render
from gmail_double.tools import Double, Refused

TRIP, REPLY = message_id("trip-1"), message_id("trip-2")
SALE, PARTY, INVOICE = message_id("sale"), message_id("party"), message_id("invoice")
SUMMARY_KEYS = {
    "addressDisplayNames",
    "date",
    "historyId",
    "id",
    "internalDate",
    "labelIds",
    "sender",
    "sizeEstimate",
    "snippet",
    "subject",
    "threadId",
    "toRecipients",
    "viewUrl",
}
LINK = re.compile(r"<https?://[^<>\s]+>")


@pytest.fixture
def d() -> Double:
    return Double(load(SYNTHETIC), Dates(today=date(2026, 11, 29)))


def _summary(d: Double, query: str = "") -> dict:
    return d.search_threads({"query": query, "view": "THREAD_VIEW_SUMMARY"})


def _found(d: Double, query: str) -> list[str]:
    return [t["id"] for t in d.search_threads({"query": query}).get("threads", [])]


def _opened(d: Double, thread_id: str, form: str = "PLAIN_TEXT") -> dict:
    return d.get_thread({"threadId": thread_id, "messageFormat": form})


def test_the_summary_view_gives_each_conversation_with_only_its_newest_message(d):
    result = _summary(d)
    assert set(result) == {"threads", "resultCountEstimate"}
    assert result["resultCountEstimate"] == "4"
    # conversations, the one with the newest message first
    assert [t["id"] for t in result["threads"]] == [INVOICE, PARTY, SALE, TRIP]
    trip = result["threads"][3]
    assert set(trip) == {"id", "messageCount", "viewUrl", "messages"}
    assert trip["messageCount"] == 2
    (newest,) = trip["messages"]
    assert newest["id"] == REPLY != trip["id"]
    assert newest["subject"] == "Re: Trip to the coast"
    assert set(newest) == SUMMARY_KEYS
    # cc only when there is one
    (party,) = result["threads"][1]["messages"]
    assert set(party) == SUMMARY_KEYS | {"ccRecipients"}
    # the other views give up to five messages, oldest first
    minimal = d.search_threads({"query": "coast", "view": "THREAD_VIEW_MINIMAL"})
    assert [m["id"] for m in minimal["threads"][0]["messages"]] == [TRIP, REPLY]
    # a search that matches only the first message still gives the conversation
    assert _found(d, "cabin") == [TRIP]
    # opening gives every message, oldest first, each with its body
    opened = _opened(d, TRIP)
    assert opened["messageCount"] == 2
    assert [m["id"] for m in opened["messages"]] == [TRIP, REPLY]
    assert all("plaintextBody" in m for m in opened["messages"])
    with pytest.raises(Refused, match="Requested entity was not found"):
        _opened(d, REPLY)  # a later message's id is not a conversation's


def test_ids_dates_urls_and_counts(d):
    opened = _opened(d, TRIP)
    thread_url = (
        f"https://mail.google.com/mail/?authuser={OWNER}#all/thread-f:{int(TRIP, 16)}"
    )
    assert opened["id"] == TRIP and opened["viewUrl"] == thread_url
    first, reply = opened["messages"]
    for message in (first, reply):
        assert re.fullmatch(r"[0-9a-f]{16}", message["id"])
        assert message["threadId"] == TRIP
        assert message["viewUrl"] == f"{thread_url}|msg-f:{int(message['id'], 16)}"
        assert re.fullmatch(r"[0-9]{6}", message["historyId"])
        assert isinstance(message["sizeEstimate"], int)
        assert message["sizeEstimate"] > 1000
    assert first["date"] == "2026-11-20T09:00:00Z"
    assert first["internalDate"] == "1795165200000"
    assert first["sender"] == "mara@example.org"
    assert first["toRecipients"] == [OWNER]
    assert first["addressDisplayNames"] == [
        {"displayName": "Mara Lind", "emailAddress": "mara@example.org"},
        {"displayName": "Owen Owner", "emailAddress": OWNER},
    ]
    assert first["labelIds"] == ["INBOX"]  # read: no UNREAD
    assert reply["labelIds"] == ["SENT"]
    assert reply["sender"] == OWNER
    # an address written without a display name is left out of the names
    (invoice,) = _opened(d, INVOICE)["messages"]
    assert "addressDisplayNames" not in invoice
    # a marketing email is far larger than its text
    (sale,) = _opened(d, SALE)["messages"]
    assert sale["sizeEstimate"] > 4 * len(sale["plaintextBody"])
    # the page token is a 20-digit decimal
    token = d.search_threads({"pageSize": 1})["nextPageToken"]
    assert re.fullmatch(r"[0-9]{20}", token)
    second = d.search_threads({"pageSize": 1, "pageToken": token})
    assert [t["id"] for t in second["threads"]] == [PARTY]


def test_snippets_are_escaped_and_cut_at_a_word_with_no_mark(d):
    (party,) = _opened(d, PARTY, "MINIMAL")["messages"]
    # a short email's snippet is its whole text, white space squeezed
    assert party["snippet"] == (
        "Here&#39;s the plan for Tom &amp; Jerry&#39;s party: bring &quot;snacks&quot; "
        "and &lt;nothing&gt; else. We start at 7."
    )
    assert party["subject"] == "Tom & Jerry's party"  # the subject is not escaped
    (sale,) = _opened(d, SALE, "MINIMAL")["messages"]
    unescaped = sale["snippet"].replace("&#39;", "'")
    assert "&" not in unescaped
    # the readable text only: no link and no image
    assert "http" not in unescaped and "[image" not in unescaped
    assert unescaped.startswith(
        "Winter sale: up to 60% off coats and boots Shop women's"
    )
    assert 150 < len(unescaped) <= 200
    assert not unescaped.endswith(("...", "…", " "))
    words = "Winter sale: up to 60% off coats and boots Shop women's coats Shop men's "
    words += "coats Boots for every trail Scarves and gloves from 9 dollars New this "
    words += "week: the alpine collection Free delivery on orders over 50"
    assert unescaped == words[: words.rindex(" ", 0, 201)]


def test_a_marketing_body_is_google_s_conversion_mostly_link_addresses(d):
    (sale,) = _opened(d, SALE)["messages"]
    body = sale["plaintextBody"]
    assert len(body) > 10_000
    assert sum(len(link) for link in LINK.findall(body)) / len(body) > 0.8
    assert body.startswith("[image: Shoply]\n<https://click.shoply.example.com/")
    assert "Shop women's coats\n<https://" in body
    assert "[image: Boots for every trail] <https://" in body or (
        "[image: Boots for every trail]\n<https://" in body
    )
    # lines break near 75 characters; only a link stands longer on its own line
    long = [line for line in body.splitlines() if len(line) > 75]
    assert long and all(LINK.fullmatch(line) for line in long)
    # a plain email's body is its text as written
    (party,) = _opened(d, PARTY)["messages"]
    assert party["plaintextBody"] == (
        "Here's the plan for Tom & Jerry's party: bring \"snacks\" and <nothing> "
        "else.\nWe start at 7."
    )


def test_attachments_come_with_the_plain_text_format_only(d):
    (invoice,) = _opened(d, INVOICE)["messages"]
    (attachment,) = invoice["attachments"]
    assert set(attachment) == {"filename", "id", "mimeType", "partId"}
    assert attachment["filename"] == "invoice-november.pdf"
    assert attachment["mimeType"] == "application/pdf"
    assert attachment["partId"] == "1"
    assert re.fullmatch(r"[A-Za-z0-9_-]{404}", attachment["id"])
    assert invoice["attachmentIds"] == [attachment["id"]]
    assert (
        _opened(d, INVOICE)["messages"][0]["attachments"][0]["id"] == (attachment["id"])
    )
    for form in ("MINIMAL", "METADATA_ONLY"):
        (message,) = _opened(d, INVOICE, form)["messages"]
        assert "attachments" not in message and "attachmentIds" not in message
    (found,) = d.search_threads({"query": "invoice"})["threads"][0]["messages"]
    assert "attachments" not in found and "attachmentIds" not in found
    (party,) = _opened(d, PARTY)["messages"]
    assert "attachments" not in party and "attachmentIds" not in party


def test_the_text_block_is_the_structured_content_pretty_printed(d):
    for result in (_summary(d), _opened(d, SALE)):
        text = render(result)
        assert json.loads(text) == result
        assert text == json.dumps(result, indent=2, ensure_ascii=False)
    assert render(_summary(d)).startswith('{\n  "threads": [\n    {\n      "id": ')


def test_nothing_matched_is_an_empty_object(d):
    assert _summary(d, "zebra") == {}
    assert render(_summary(d, "zebra")) == "{}"


@pytest.mark.parametrize(
    ("query", "found"),
    [
        ("category:promotions", [SALE]),
        ("category:updates", [INVOICE]),
        ("category:primary", [PARTY, TRIP]),  # personal, or no category
        ("category:social", []),
        ("in:inbox category:promotions", [SALE]),
        ("in:inbox -category:promotions", [INVOICE, PARTY, TRIP]),
        ("-category:updates", [PARTY, SALE, TRIP]),
        ("is:starred", [PARTY]),
        ("is:read", [INVOICE, TRIP]),
        ("is:unread", [PARTY, SALE]),
        ("has:attachment", [INVOICE]),
        ("newer_than:2d", [INVOICE]),
        ("newer_than:5d", [INVOICE, PARTY, SALE]),
        ("newer_than:10d", [INVOICE, PARTY, SALE, TRIP]),
        ("in:sent", [TRIP]),
        ("winter", [SALE]),  # the readable text of a marketing email
        ("click", []),  # not its link addresses
    ],
)
def test_each_search_word(d, query, found):
    assert _found(d, query) == found


def test_labels_for_category_and_star(d):
    (sale,) = _opened(d, SALE)["messages"]
    (party,) = _opened(d, PARTY)["messages"]
    assert sale["labelIds"] == ["INBOX", "UNREAD", "CATEGORY_PROMOTIONS"]
    assert party["labelIds"] == ["INBOX", "UNREAD", "STARRED", "CATEGORY_PERSONAL"]


def test_newer_than_counts_back_from_the_day_dates_are_served_on():
    # dates written around 2026-11-29 and served ten days later slide with today
    d = Double(load(SYNTHETIC), Dates(date(2026, 11, 29), date(2026, 12, 9)))
    assert _found(d, "newer_than:2d") == [INVOICE]
    # served as written, on a day long after: nothing is that new
    late = Double(load(SYNTHETIC), Dates(today=date(2027, 6, 1)))
    assert _found(late, "newer_than:30d") == []


def test_a_mailbox_that_names_no_owner_gives_the_first_account_s_address(tmp_path):
    raw = json.loads(SYNTHETIC.read_text())
    del raw["account_email"]
    path = tmp_path / "mailbox.json"
    path.write_text(json.dumps(raw))
    opened = _opened(Double(load(path)), TRIP)
    assert opened["viewUrl"] == (
        f"https://mail.google.com/mail/?authuser=0#all/thread-f:{int(TRIP, 16)}"
    )
