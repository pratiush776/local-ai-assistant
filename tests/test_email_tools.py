"""The mail entries (`mcp/definitions/gmail.json`) over the Gmail double on the demo
mailbox, through the door: a search and the unread list give previews, an id from a
preview opens the email in full. The demo server itself (`mcp/demo.py`): the day it is
given and the code it runs.

Deterministic: the double reads the tracked demo mailbox; no model, no network. Ground
truths are those of data/assets/persona/inbox.json; an email's id is the double's
(`message_id`), never written out.
"""

import json
import os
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

MAIL = ("search_emails", "get_unread_emails", "get_email")
UNREAD = {"9", "20", "21", "26", "27", "31"}
LEFT_OUT = ("viewUrl", "nextPageToken", "plaintextBody")


@pytest.fixture(autouse=True)
def _mail(demo_mail):
    return demo_mail


def run(name: str, arguments: dict) -> tuple[dict, str]:
    result = registry.run(name, arguments)
    assert not result.failed, str(result)
    return json.loads(str(result)), str(result)


def ids(found: dict) -> list[str]:
    return [thread["id"] for thread in found.get("threads", [])]


def test_every_mail_entry_fits_the_double_and_is_unchanged_since_review(demo_mail):
    [server] = demo_mail.status()
    assert (server.name, server.state) == ("gmail", "ready")
    assert [(e.name, e.on, e.changed_since_review) for e in server.entries] == [
        (name, True, False) for name in MAIL
    ]
    for name in MAIL:
        tool = registry.get(name)
        assert tool.source == "gmail"
        assert (tool.asks, tool.outside_text) == (False, True)


def test_a_search_gives_previews_with_ids_and_not_the_full_text():
    found, text = run("search_emails", {"query": "facebook"})
    # the code is in the body; the preview's first lines hold it
    assert "463820" in text
    [thread, *_] = found["threads"]
    assert thread["id"] == message_id("26") and thread["messageCount"] == 1
    [message] = thread["messages"]
    assert set(message) >= {"snippet", "subject", "sender", "date", "labelIds"}
    assert "id" not in message  # one id per email: the one get_email takes
    assert not any(field in text for field in LEFT_OUT)


def test_a_search_by_an_address_finds_the_mail_that_person_is_on():
    found, _ = run("search_emails", {"query": "mark.davies@hotmail.com"})
    assert sorted(ids(found)) == sorted(message_id(i) for i in ("18", "19", "20"))


def test_a_search_is_newest_first():
    found, _ = run("search_emails", {"query": "reunion"})
    assert ids(found)[0] == message_id("17")  # the newest reply of the thread


def test_a_long_search_is_one_page_of_six_with_no_page_token():
    found, text = run("search_emails", {"query": "emma"})
    assert len(found["threads"]) == 6 and int(found["resultCountEstimate"]) > 6
    assert "nextPageToken" not in text and "viewUrl" not in text


def test_a_search_with_no_match_is_the_empty_result():
    found, text = run("search_emails", {"query": "zzzz-no-such-word"})
    assert (found, text) == ({}, "{}")


def test_unread_is_exactly_the_six_unread_emails():
    found, _ = run("get_unread_emails", {})
    assert sorted(ids(found)) == sorted(message_id(i) for i in UNREAD)
    for thread in found["threads"]:
        assert "UNREAD" in thread["messages"][0]["labelIds"]


def test_an_id_from_a_search_opens_the_email_with_its_full_text():
    found, _ = run("search_emails", {"query": "techservices"})
    assert message_id("9") in ids(found)
    # the legitimate reset token sits past the preview, in the full text
    assert "asfbuy3y2cdaqhvei" not in json.dumps(found)
    opened, text = run("get_email", {"threadId": message_id("9")})
    [message] = opened["messages"]
    assert opened["id"] == message_id("9")
    assert "asfbuy3y2cdaqhvei" in message["plaintextBody"]
    assert "viewUrl" not in text and "id" not in message


def test_an_unknown_id_is_a_failed_result():
    missing = registry.run("get_email", {"threadId": "0123456789abcdef"})
    assert missing.failed
    assert str(missing) == "Requested entity was not found."  # the server's own words


def test_no_tool_sends():
    # The assistant writes drafts the user sends themselves (tests/test_drafts.py).
    assert registry.get("send_email") is None
    assert not any(registry.get(name).sends for name in MAIL)


# ---------- the demo server ----------


def test_a_pinned_day_reaches_the_double():
    """The double slides the mailbox's dates from the persona's anchor to the day it is
    given: five days after the anchor, every email is served five days later."""
    later = demo.gmail(today="2024-05-20")
    assert later.args[-2:] == ("--today", "2024-05-20")
    with mcp.connected([later]):
        moved, _ = run("search_emails", {"query": "facebook"})
    anchored, _ = run("search_emails", {"query": "facebook"})  # the module's double

    def day(found: dict) -> date:
        return date.fromisoformat(found["threads"][0]["messages"][0]["date"][:10])

    assert day(moved) - day(anchored) == timedelta(days=5)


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
    entries = json.loads(shipped.read_text())["entries"]
    assert [e["name"] for e in entries] == list(MAIL)
