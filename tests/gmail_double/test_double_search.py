"""Searching: the stated subset of Gmail's search words, refusals that name what is
not supported, and paging."""

import pytest
from double_mailboxes import OWNER, double, raw

from gmail_double.tools import Refused

HIKE = raw(
    "hike",
    timestamp="2024-05-01T10:00:00",
    sender="Mark Trail <mark@example.com>",
    subject="Weekend hike",
    body="Shall we go hiking on Saturday?",
)
BUDGET = raw(
    "budget",
    timestamp="2024-05-02T10:00:00",
    sender="ann@example.com",
    cc=("carol@example.org",),
    subject="Budget",
    body="The quarterly budget review is due on Friday.",
    read=False,
)
LUNCH = raw(
    "lunch",
    timestamp="2024-05-03T10:00:00",
    sender=OWNER,
    recipients=("Dan Fox <dan@example.net>",),
    bcc=("erin@example.com",),
    subject="Lunch plans",
    body="Lunch on Friday? A short HIKE after.",
    status="sent",
)


@pytest.fixture
def mail(tmp_path):
    d = double(tmp_path, [HIKE, BUDGET, LUNCH])
    names = {
        d.get_thread({"threadId": e.id})["messages"][0]["subject"]: e.id
        for e in d.emails
    }

    def found(query: str) -> list[str]:
        """The subjects found for `query`, in the order served."""
        result = d.search_threads({"query": query})
        by_id = {v: k for k, v in names.items()}
        return [by_id[t["id"]] for t in result.get("threads", [])]

    return found


@pytest.mark.parametrize(
    ("query", "subjects"),
    [
        ("", ["Lunch plans", "Budget", "Weekend hike"]),  # newest first
        ("hike", ["Lunch plans", "Weekend hike"]),  # whole words, any case
        ("hiking", ["Weekend hike"]),
        ("HiKiNg", ["Weekend hike"]),
        ("plan", []),  # not a part of a word
        ("hik", []),
        ("budget review", ["Budget"]),
        ("budget AND review", ["Budget"]),
        ("budget lunch", []),
        ("friday", ["Lunch plans", "Budget"]),
        ('"review is due"', ["Budget"]),
        ('"due is review"', []),
        ("from:mark", ["Weekend hike"]),
        ("from:Trail", ["Weekend hike"]),
        ("from:ann@example.com", ["Budget"]),
        ("from:example.com", ["Lunch plans", "Budget", "Weekend hike"]),
        ("to:dan", ["Lunch plans"]),
        ("to:carol@example.org", ["Budget"]),
        ("to:erin", ["Lunch plans"]),
        ("subject:budget", ["Budget"]),
        ('subject:"lunch plans"', ["Lunch plans"]),
        ("subject:review", []),
        ("is:unread", ["Budget"]),
        ("is:read", ["Lunch plans", "Weekend hike"]),
        ("in:inbox", ["Budget", "Weekend hike"]),
        ("in:sent", ["Lunch plans"]),
        ("-in:sent", ["Budget", "Weekend hike"]),
        ("-is:unread friday", ["Lunch plans"]),
        ("-label:nothing budget", ["Budget"]),
        ("in:inbox friday", ["Budget"]),
        ("fox", ["Lunch plans"]),  # a display name
        ("erin@example.com", ["Lunch plans"]),  # only in bcc
        ("carol@example.org", ["Budget"]),  # only in cc
        ("dan@example.net", ["Lunch plans"]),
    ],
)
def test_search(mail, query, subjects):
    assert mail(query) == subjects


@pytest.mark.parametrize(
    ("query", "named"),
    [
        ("older_than:7d", "`older_than:`"),
        ("newer_than:2m", "only a number of days"),
        ("project has:drive", "`has:drive`"),
        ("category:inbox", "`category:inbox`"),
        ("before:2024/05/01", "`before:`"),
        ("after:2024/05/01", "`after:`"),
        ("from:amy OR from:david", "`OR`"),
        ("-movie", "a leading `-`"),
        ("is:unread -from:mark", "a leading `-`"),
        ("-is:important", "`-is:important`"),
        ("-category:inbox", "`-category:inbox`"),
        ("subject:(dinner film)", "`( )` or `{ }`"),
        ("{from:amy from:david}", "`( )` or `{ }`"),
        ("+holiday", "`+word`"),
        ("holiday AROUND 10 vacation", "`AROUND`"),
        ("is:important", "`is:important`"),
        ("in:trash", "`in:trash`"),
        ('"unclosed phrase', "an unclosed quote"),
        ("from:", "with nothing after it"),
        ("***", "no word to search for"),
    ],
)
def test_each_unsupported_form_is_an_error_that_names_it(tmp_path, query, named):
    d = double(tmp_path, [HIKE])
    with pytest.raises(Refused) as refused:
        d.search_threads({"query": f"hike {query}"})
    assert named in str(refused.value)
    assert str(refused.value).startswith("This double does not support ")


def test_paging_walks_every_match_once(tmp_path):
    emails = [raw(str(n), timestamp=f"2024-05-{n:02d}T10:00:00") for n in range(1, 26)]
    d = double(tmp_path, emails)
    newest_first = [e.id for e in d.emails]

    first = d.search_threads({})  # the page size is 20 when unset
    assert len(first["threads"]) == 20 and first["resultCountEstimate"] == "25"

    seen, token = [], None
    while True:
        args = {"pageSize": 7} | ({"pageToken": token} if token else {})
        page = d.search_threads(args)
        assert page["resultCountEstimate"] == "25"
        seen += [t["id"] for t in page["threads"]]
        token = page.get("nextPageToken")
        if token is None:
            break
    assert seen == newest_first
    assert len(d.search_threads({"pageSize": 50})["threads"]) == 25
    assert "nextPageToken" not in d.search_threads({"pageSize": 25})
    # an empty token is the first page
    assert d.search_threads({"pageToken": "", "pageSize": 3}) == d.search_threads(
        {"pageSize": 3}
    )


def test_bad_tokens_page_sizes_and_no_match(tmp_path):
    d = double(tmp_path, [raw(str(n)) for n in range(1, 6)] + [HIKE])
    token = d.search_threads({"pageSize": 2})["nextPageToken"]
    for bad in ("abc", "MjpmZmZm", token + "x"):
        with pytest.raises(Refused, match="Invalid page token"):
            d.search_threads({"pageSize": 2, "pageToken": bad})
    # a token issued for another query
    with pytest.raises(Refused, match="Invalid page token"):
        d.search_threads({"query": "hello", "pageSize": 2, "pageToken": token})
    for size in (0, -1, 51, 1.5, "10", True):
        with pytest.raises(Refused, match="pageSize"):
            d.search_threads({"pageSize": size})
    assert len(d.search_threads({"pageSize": 1})["threads"]) == 1
    assert d.search_threads({"query": "nothing-here-at-all"}) == {}
    assert d.search_threads({"query": "zebra", "view": "THREAD_VIEW_IDS_ONLY"}) == {}
    assert d.search_threads({"includeTrash": True}) == d.search_threads({})
    with pytest.raises(Refused, match="Unknown argument: maxResults"):
        d.search_threads({"maxResults": 5})
