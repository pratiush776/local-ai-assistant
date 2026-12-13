"""The mail tools (`find_emails`, `read_email`, made by the Gmail shaper in
`mcp/shapers/gmail.py`) over the Gmail double on the demo mailbox, through the door: a
search shows its rows (the model told how many, their previews kept for a question
about the list), and a number on that list opens the email in full. The demo server
itself (`mcp/demo.py`): the day it is given and the code it runs.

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
from test_gmail_shaper import Chat

import assistant
from assistant import clock, mcp
from assistant.agent import snapshot
from assistant.mcp import demo
from assistant.tools import registry
from assistant.tools.tool import ToolResult
from gmail_double.mailbox import message_id

MAIL = ("find_emails", "read_email")
RAW = (
    "search_threads",
    "get_thread",
    "list_labels",
    "label_thread",
    "unlabel_thread",
    "create_label",
    "send_message",
)
# Each unread conversation by its first email: 18 is the Hiking Trip conversation (18,
# 19, 20), whose newest email, 20, is unread.
UNREAD = {"9", "18", "21", "26", "27", "31"}
HIKING_TRIP = message_id("18")  # emails 18, 19 and 20, one conversation


@pytest.fixture(autouse=True)
def _mail(demo_mail):
    return demo_mail


def run(name: str, arguments: dict) -> ToolResult:
    result = registry.run(name, arguments)
    assert not result.failed, str(result)
    return result


@pytest.fixture
def chat(tmp_path):
    """`chat(found)`: a chat whose list is the one the `find_emails` result `found`
    showed, a number in its replies naming that list's rows (`test_gmail_shaper`)."""
    return lambda found: Chat(tmp_path / "chat.db", found.data["shown"])


def ids(result: ToolResult) -> list[str]:
    """The ids of the emails a `find_emails` result showed, in their order."""
    return [ref.id for ref, _ in result.data["shown"]["rows"]]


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


def test_a_search_shows_its_rows_and_gives_their_previews_for_a_question():
    found = run("find_emails", {"words": "facebook"})
    assert ids(found)[0] == message_id("26")  # the newest
    # the model is told how many; the code is in a preview of the rows' details
    assert str(found).startswith("Mail is now open on the screen, showing ")
    assert "463820" in found.data["details"]
    for text in (str(found), found.data["details"]):
        assert "viewUrl" not in text and "{" not in text  # plain lines, never JSON
        assert message_id("26") not in text  # no ids


def test_a_search_by_an_address_finds_the_mail_that_person_is_on():
    found = run("find_emails", {"words": "mark.davies@hotmail.com"})
    assert ids(found) == [HIKING_TRIP]


def test_a_search_by_sender_finds_what_they_sent():
    found = run("find_emails", {"sender": "mark.davies@hotmail.com"})
    assert ids(found) == [HIKING_TRIP]
    found = run("find_emails", {"sender": "info@best-event-organizers.com"})
    assert ids(found) == [message_id("28"), message_id("27")]  # newest first


def test_a_search_matching_every_conversation_shows_each_once():
    found = run("find_emails", {"words": "emma"})
    assert len(ids(found)) == 20
    assert str(found) == (
        'Mail is now open on the screen, showing 20 emails (with "emma"). The user '
        "can see them. Do not read them out."
    )


def test_a_search_with_no_match_says_what_was_asked():
    assert str(run("find_emails", {"words": "zzzz-no-such-word"})) == (
        "No emails matched (words: zzzz-no-such-word). Try other or fewer words."
    )


def test_unread_is_exactly_the_six_unread_emails():
    found = run("find_emails", {"which": "unread"})
    assert sorted(ids(found)) == sorted(message_id(i) for i in UNREAD)
    rows = [line for line in found.data["details"].splitlines() if line[0].isdigit()]
    assert len(rows) == 6 and all(line.endswith(" | unread") for line in rows)
    assert "evidence" not in found.data  # nothing opened


def test_a_number_from_a_search_opens_the_email_with_its_full_text(chat):
    found = run("find_emails", {"words": "techservices"})
    number = ids(found).index(message_id("9")) + 1
    opened = chat(found).run("read_email", {"number": number})
    assert not opened.failed
    # the legitimate reset token sits past the preview, in the full text
    assert "asfbuy3y2cdaqhvei" in opened
    assert str(opened).startswith(
        "TechServices Password Reset Request\n\nFrom: support@techservices.com | "
    )


def test_a_number_not_on_the_list_is_a_failed_result_that_says_so(chat):
    found = run("find_emails", {"words": "techservices"})
    missing = chat(found).run("read_email", {"number": 9})
    assert missing.failed
    assert str(missing) == snapshot.NO_SUCH_ROW.format(
        noun="email", n=9, count=f"{len(ids(found))} emails"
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
