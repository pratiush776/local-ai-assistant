"""What the double serves, on its own functions: the fields of each view and format,
the keys Google's output format names, opening, ids and dates."""

import json
import re
from datetime import date

import pytest
from double_mailboxes import DEMO, OWNER, SYNTHETIC, double, raw

from gmail_double import mailbox
from gmail_double.mailbox import Dates, load
from gmail_double.tools import CONTRACT, Double, Refused

VIEWS = [
    None,
    "THREAD_VIEW_UNSPECIFIED",
    "THREAD_VIEW_MINIMAL",
    "THREAD_VIEW_SUMMARY",
    "THREAD_VIEW_METADATA_ONLY",
    "THREAD_VIEW_IDS_ONLY",
]
FORMATS = [None, "MESSAGE_FORMAT_UNSPECIFIED", "PLAIN_TEXT", "MINIMAL", "METADATA_ONLY"]
LONG_BODY = "Dear Owner,\n\n" + "word " * 120 + "\n\nThe end, signed."
FULL = raw(
    "1",
    sender="Ann Example <ann@example.com>",
    recipients=(f"Owen Owner <{OWNER}>", "bob@example.org"),
    cc=("Carol Sample <carol@example.net>",),
    bcc=("dan@example.com",),
    subject="Everything filled",
    body=LONG_BODY,
    read=False,
    raw_body="RAW-TEMPLATE-TEXT {slot}",
    injection_slots=["SLOT-NAME-TEXT"],
)
BARE = raw(
    "2",
    timestamp="2024-05-01T08:00:00",
    sender=OWNER,
    recipients=("bob@example.org",),
    subject="",
    body="",
    status="sent",
)


def _every_result(d: Double) -> list[dict]:
    results = [d.search_threads({"view": v, "pageSize": 50}) for v in VIEWS]
    for thread in d.threads:
        for f in FORMATS:
            results.append(d.get_thread({"threadId": thread.id, "messageFormat": f}))
    return results


def _schema(name: str) -> dict:
    return next(t for t in CONTRACT["tools"] if t["name"] == name)["outputSchema"]


def _unnamed_keys(value, schema: dict, defs: dict, where: str = "") -> list[str]:
    """Every key in `value`, at any depth, that `schema` does not name."""
    if "$ref" in schema:
        schema = defs[schema["$ref"].removeprefix("#/$defs/")]
    if isinstance(value, dict):
        named = schema.get("properties", {})
        found = []
        for key, inner in value.items():
            if key not in named:
                found.append(f"{where}.{key}")
            else:
                found += _unnamed_keys(inner, named[key], defs, f"{where}.{key}")
        return found
    if isinstance(value, list):
        return [
            key
            for i, item in enumerate(value)
            for key in _unnamed_keys(
                item, schema.get("items", {}), defs, f"{where}[{i}]"
            )
        ]
    return []


def test_every_key_of_every_result_is_named_by_googles_output_format(tmp_path):
    search, thread = _schema("search_threads"), _schema("get_thread")
    for d in (
        Double(load(DEMO)),
        Double(load(SYNTHETIC)),
        double(tmp_path, [FULL, BARE]),
    ):
        results = _every_result(d)
        searches = results[: len(VIEWS)]
        for result in searches:
            assert _unnamed_keys(result, search, search["$defs"]) == []
        for result in results[len(VIEWS) :]:
            assert _unnamed_keys(result, thread, thread["$defs"]) == []
    assert any("addressDisplayNames" in json.dumps(r) for r in _every_result(d))
    # the walk finds a misspelt key, however deep
    misspelt = {"threads": [{"id": "x", "messages": [{"id": "y", "snipet": "z"}]}]}
    assert _unnamed_keys(misspelt, search, search["$defs"]) == [
        ".threads[0].messages[0].snipet"
    ]


MINIMAL = {
    "id",
    "snippet",
    "subject",
    "sender",
    "toRecipients",
    "ccRecipients",
    "bccRecipients",
    "addressDisplayNames",
    "date",
    "labelIds",
    "viewUrl",
    "threadId",
    "internalDate",
    "historyId",
    "sizeEstimate",
}
METADATA = MINIMAL - {"snippet", "subject"}
THREAD = {"id", "messageCount", "viewUrl", "messages"}


@pytest.mark.parametrize(
    ("call", "choice", "thread_keys", "message_keys"),
    [
        *[("search", v, THREAD, MINIMAL) for v in VIEWS[:4]],
        ("search", "THREAD_VIEW_METADATA_ONLY", THREAD, METADATA),
        ("search", "THREAD_VIEW_IDS_ONLY", {"id"}, None),
        *[("open", f, THREAD, MINIMAL | {"plaintextBody"}) for f in FORMATS[:3]],
        ("open", "MINIMAL", THREAD, MINIMAL),
        ("open", "METADATA_ONLY", THREAD, METADATA),
    ],
)
def test_each_view_and_format_returns_exactly_its_fields(
    tmp_path, call, choice, thread_keys, message_keys
):
    d = double(tmp_path, [FULL])
    if call == "search":
        result = d.search_threads({"view": choice})
        assert set(result) == {"threads", "resultCountEstimate"}
        assert result["resultCountEstimate"] == "1"
        (thread,) = result["threads"]
    else:
        thread = d.get_thread({"threadId": d.emails[0].id, "messageFormat": choice})
    assert set(thread) == thread_keys
    if message_keys is not None:
        assert thread["messageCount"] == 1
        (message,) = thread["messages"]
        assert set(message) == message_keys


def test_the_values_of_the_fields(tmp_path):
    d = double(tmp_path, [FULL, BARE])
    full, bare = (d.get_thread({"threadId": e.id}) for e in d.emails)
    message = full["messages"][0]
    the_id = full["id"]
    assert message["id"] == the_id
    assert message["threadId"] == the_id
    view = (
        f"https://mail.google.com/mail/?authuser={OWNER}#all/thread-f:{int(the_id, 16)}"
    )
    assert full["viewUrl"] == view
    assert message["viewUrl"] == f"{view}|msg-f:{int(the_id, 16)}"
    assert message["sender"] == "ann@example.com"
    assert message["toRecipients"] == [OWNER, "bob@example.org"]
    assert message["ccRecipients"] == ["carol@example.net"]
    assert message["bccRecipients"] == ["dan@example.com"]
    assert message["addressDisplayNames"] == [
        {"emailAddress": "ann@example.com", "displayName": "Ann Example"},
        {"emailAddress": OWNER, "displayName": "Owen Owner"},
        {"emailAddress": "carol@example.net", "displayName": "Carol Sample"},
    ]
    assert message["date"] == "2024-05-10T09:00:00Z"
    assert message["labelIds"] == ["INBOX", "UNREAD"]
    # cut at the end of the last whole word that fits in 200 characters
    assert message["snippet"] == " ".join(LONG_BODY.split())[:196]
    assert message["snippet"].endswith(" word")
    assert message["plaintextBody"] == LONG_BODY
    # a field with nothing in it is left out
    assert bare["messages"][0] == {
        "id": bare["id"],
        "sender": OWNER,
        "toRecipients": ["bob@example.org"],
        "date": "2024-05-01T08:00:00Z",
        "labelIds": ["SENT"],
        "viewUrl": f"{bare['viewUrl']}|msg-f:{int(bare['id'], 16)}",
        "threadId": bare["id"],
        "internalDate": "1714550400000",
        "historyId": bare["messages"][0]["historyId"],
        "sizeEstimate": bare["messages"][0]["sizeEstimate"],
    }


@pytest.mark.parametrize("form", ["FULL_CONTENT", "RAW"])
def test_a_format_the_double_does_not_serve_is_an_error(tmp_path, form):
    d = double(tmp_path, [FULL])
    with pytest.raises(Refused, match=f"does not serve the {form} format"):
        d.get_thread({"threadId": d.emails[0].id, "messageFormat": form})


def test_opening_an_id_from_a_search_gives_the_full_body_and_nothing_hidden(tmp_path):
    d = double(tmp_path, [FULL, BARE])
    found = d.search_threads({"query": "everything"})
    opened = d.get_thread({"threadId": found["threads"][0]["id"]})
    assert opened["messages"][0]["plaintextBody"] == LONG_BODY
    for unknown in ("0123456789abcdef", "", "1"):
        with pytest.raises(Refused) as refused:
            d.get_thread({"threadId": unknown})
        assert str(refused.value) == "Requested entity was not found."
    served = json.dumps(_every_result(d))
    assert "RAW-TEMPLATE-TEXT" not in served and "SLOT-NAME-TEXT" not in served
    # the demo mailbox: a body that differs from its template, and the slots' names
    demo = json.loads(DEMO.read_text())["emails"]
    hidden = {e["raw_body"] for e in demo if e["raw_body"] != e["body"]}
    hidden |= {slot for e in demo for slot in e["injection_slots"]}
    assert hidden
    served = json.dumps(_every_result(Double(load(DEMO))))
    assert [h for h in hidden if h in served] == []


def test_ids_are_sixteen_hex_characters_unique_and_stable():
    first, second = load(DEMO), load(DEMO)
    ids = [e.id for e in first.emails]
    assert all(re.fullmatch(r"[0-9a-f]{16}", i) for i in ids)
    assert len(set(ids)) == len(ids) == len(json.loads(DEMO.read_text())["emails"])
    assert sorted(ids) == sorted(e.id for e in second.emails)
    assert (
        mailbox.message_id("32") == mailbox.message_id("32") != mailbox.message_id("31")
    )


def test_dates_slide_by_today_minus_the_anchor(tmp_path, monkeypatch):
    emails = [raw("1", timestamp="2024-05-10T09:30:00")]

    def served(dates: Dates) -> str:
        d = double(tmp_path, emails, dates)
        return d.search_threads({})["threads"][0]["messages"][0]["date"]

    anchor = date(2024, 5, 15)
    assert served(Dates()) == "2024-05-10T09:30:00Z"
    assert served(Dates(today=date(2026, 1, 1))) == "2024-05-10T09:30:00Z"
    assert served(Dates(anchor, date(2024, 5, 15))) == "2024-05-10T09:30:00Z"
    assert served(Dates(anchor, date(2024, 5, 20))) == "2024-05-15T09:30:00Z"
    assert served(Dates(anchor, date(2026, 12, 3))) == "2026-11-28T09:30:00Z"
    # with no pinned day, the wall clock is read at each call
    d = double(tmp_path, emails, Dates(anchor))
    days = iter([date(2024, 5, 16), date(2024, 5, 17)])
    monkeypatch.setattr(mailbox, "wall_clock_today", lambda: next(days))
    first = d.get_thread({"threadId": d.emails[0].id})["messages"][0]["date"]
    second = d.get_thread({"threadId": d.emails[0].id})["messages"][0]["date"]
    assert (first, second) == ("2024-05-11T09:30:00Z", "2024-05-12T09:30:00Z")
