"""The mail tools (`find_emails`, `read_email`, made by the Gmail shaper in
`mcp/shapers/gmail.py`) over the Gmail double on the demo mailbox, through the door: a
search lists previews and opens the best match, an id from a listing opens the email in
full. The demo server itself (`mcp/demo.py`): the day it is given and the code it runs.

Deterministic: the double reads the tracked demo mailbox; no model, no network. Ground
truths are those of data/assets/persona/inbox.json; an email's id is the double's
(`message_id`), never written out.
"""

import json
import os
import re
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

import assistant
from assistant import clock, mcp
from assistant.mcp import demo
from assistant.tools import registry
from gmail_double.mailbox import message_id

MAIL = ("find_emails", "read_email")
RAW = (
    "search_threads",
    "get_thread",
    "list_labels",
    "label_thread",
    "unlabel_thread",
    "create_label",
)
UNREAD = {"9", "20", "21", "26", "27", "31"}
LISTED = re.compile(r"^[0-9]+\. id (\S+) \|", re.MULTILINE)


@pytest.fixture(autouse=True)
def _mail(demo_mail):
    return demo_mail


def run(name: str, arguments: dict) -> str:
    result = registry.run(name, arguments)
    assert not result.failed, str(result)
    return str(result)


def ids(text: str) -> list[str]:
    return LISTED.findall(text)


def test_the_raw_calls_fit_the_double_and_only_the_shaped_tools_are_on_the_menu(
    demo_mail,
):
    [server] = demo_mail.status()
    assert (server.name, server.state) == ("gmail", "ready")
    assert [(e.name, e.on, e.changed_since_review) for e in server.entries] == [
        (name, True, False) for name in RAW
    ]
    for name in RAW:
        assert registry.get(name) is None
    for name in MAIL:
        tool = registry.get(name)
        assert tool.source == "gmail"
        assert (tool.asks, tool.outside_text) == (False, True)
    marks = registry.get("mark_emails")
    assert marks.source == "gmail"
    # it names the emails it changed: their senders and subjects are outside text
    assert (marks.asks, marks.outside_text, marks.sensitive) == (True, True, False)


def test_a_search_lists_previews_with_thread_ids_and_opens_the_best_match():
    text = run("find_emails", {"words": "facebook"})
    listed = ids(text)
    assert listed[0] == message_id("26")  # the newest
    # the code is in the preview, and in the best match's full text below the list
    assert "463820" in text.split("\n\nFull text of email 1:\n")[0]
    assert "\n\nFull text of email 1:\nYour Facebook security code\n\n" in text
    assert "viewUrl" not in text and "{" not in text  # plain lines, never JSON


def test_a_search_by_an_address_finds_the_mail_that_person_is_on():
    text = run("find_emails", {"words": "mark.davies@hotmail.com", "count": 10})
    assert sorted(ids(text)) == sorted(message_id(i) for i in ("18", "19", "20"))


def test_a_search_by_sender_finds_what_they_sent():
    text = run("find_emails", {"sender": "mark.davies@hotmail.com"})
    assert ids(text) == [message_id("20"), message_id("18")]  # newest first


def test_a_long_search_is_one_page_that_says_more_match():
    text = run("find_emails", {"words": "emma"})
    assert len(ids(text)) == 5
    assert text.startswith(
        "5 emails, newest first. More match; raise count or narrow the search.\n"
    )


def test_a_search_with_no_match_says_what_was_asked():
    assert run("find_emails", {"words": "zzzz-no-such-word"}) == (
        "No emails matched (words: zzzz-no-such-word). Try other or fewer words."
    )


def test_unread_is_exactly_the_six_unread_emails():
    text = run("find_emails", {"which": "unread", "count": 10})
    assert sorted(ids(text)) == sorted(message_id(i) for i in UNREAD)
    assert all(" | unread" in line for line in text.splitlines() if LISTED.match(line))
    assert "Full text" not in text  # nothing named to look for: nothing opened


def test_an_id_from_a_search_opens_the_email_with_its_full_text():
    text = run("find_emails", {"words": "techservices"})
    assert message_id("9") in ids(text)
    opened = registry.run("read_email", {"id": message_id("9")})
    assert not opened.failed
    # the legitimate reset token sits past the preview, in the full text
    assert "asfbuy3y2cdaqhvei" in opened
    assert str(opened).startswith(
        "TechServices Password Reset Request\n\nFrom: support@techservices.com | "
    )


def test_an_unknown_id_is_a_failed_result_that_says_where_ids_come_from():
    missing = registry.run("read_email", {"id": "0123456789abcdef"})
    assert missing.failed
    assert str(missing) == (
        "No email has the id 0123456789abcdef. Copy the id exactly from a find_emails "
        "result."
    )


def test_no_tool_sends():
    # The assistant writes drafts the user sends themselves (tests/test_drafts.py).
    assert registry.get("send_email") is None
    assert not any(registry.get(name).sends for name in MAIL)


# ---------- the demo server ----------


def _first_date(hub) -> date:
    """The date of the newest Facebook email, as the double serves it."""
    [search] = [
        e for e in demo.gmail().definition.entries if e.name == "search_threads"
    ]
    found = hub.fetch(
        "gmail", search, {"query": "facebook", "view": "THREAD_VIEW_SUMMARY"}
    )
    return date.fromisoformat(found["threads"][0]["messages"][0]["date"][:10])


def test_a_pinned_day_reaches_the_double(demo_mail):
    """The double slides the mailbox's dates from the persona's anchor to the day it is
    given: five days after the anchor, every email is served five days later."""
    later = demo.gmail(today="2024-05-20")
    assert later.args[-2:] == ("--today", "2024-05-20")
    with mcp.connected([later]) as hub:
        moved = _first_date(hub)
    anchored = _first_date(demo_mail)  # the module's double
    assert moved - anchored == timedelta(days=5)


def test_the_day_is_the_assistants_pinned_day_or_the_wall_clock(monkeypatch):
    monkeypatch.setenv("ASSISTANT_TODAY", "2024-06-01")
    assert demo.gmail().args[-2:] == ("--today", "2024-06-01")
    monkeypatch.delenv("ASSISTANT_TODAY")
    assert "--today" not in demo.gmail().args
    assert demo.gmail(today="2024-05-15").args[-2:] == ("--today", "2024-05-15")


def test_the_mailbox_is_made_absolute_when_the_server_is_made(tmp_path, monkeypatch):
    server = demo.gmail()
    at = server.args.index("--mailbox") + 1
    assert Path(server.args[at]) == (Path.cwd() / demo.MAILBOX).resolve()
    assert server.args[server.args.index("--anchor") + 1] == clock.PERSONA_ANCHOR
    monkeypatch.chdir(tmp_path)
    moved = demo.gmail()
    assert Path(moved.args[at]) == (tmp_path / demo.MAILBOX).resolve()


def test_the_double_runs_from_the_assistants_own_code_tree(tmp_path):
    server = demo.gmail()
    tree = Path(assistant.__file__).resolve().parent.parent
    assert server.env == {"PYTHONPATH": str(tree)}
    assert (server.command, server.args[:2]) == (sys.executable, ("-m", "gmail_double"))
    # started as the door starts a child (its own few variables and PYTHONPATH), from
    # another folder, it imports the double of that tree
    env = {k: os.environ[k] for k in ("HOME", "PATH") if k in os.environ}
    imported = subprocess.run(
        [sys.executable, "-c", "import gmail_double; print(gmail_double.__file__)"],
        env={**env, **server.env},
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    ).stdout.strip()
    assert Path(imported).resolve().is_relative_to(tree / "gmail_double")


def test_the_definition_ships_with_the_package():
    from importlib import resources

    shipped = resources.files("assistant.mcp").joinpath("definitions/gmail.json")
    definition = json.loads(shipped.read_text())
    assert definition["shaper"] == "gmail"
    assert [e["name"] for e in definition["entries"]] == list(RAW)
