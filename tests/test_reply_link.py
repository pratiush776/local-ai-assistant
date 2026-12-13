"""A reply draft linked by code to the email it answers (`mail_view.reply_link`, run by
`draft_email` and by `update_draft` when the recipient changes): the model's
``reply_to`` taken when it is a conversation the copy of the mailbox holds or a number
on the list, else found among what the turn has in front of it (the email open on the
screen, the emails the turn opened, the rows of its list) by the recipient being a
sender, the subject deciding between several; and the send of a linked draft inside
its conversation.

Over the Gmail double on a small mailbox of its own; no model, no network.
"""

import dataclasses
import json

import pytest

from assistant import mail_copy, mail_view
from assistant.agent import snapshot
from assistant.app_view import Ref, What
from assistant.conversations import record
from assistant.conversations import store as conversations
from assistant.tools import registry, store
from gmail_double.mailbox import message_id

REUNION = message_id("reunion-1")  # from Mark: "Family Reunion"
HIKE = message_id("hike-1")  # from Mark too: "Hiking on Saturday"
BILL = message_id("bill-1")
PARTY = message_id("party-1")  # from Tom
MARK = "Mark Davies <mark@example.org>"


def email(id: str, sender: str, subject: str, day: int) -> dict:
    return {
        "id": id,
        "timestamp": f"2026-11-{day:02d}T09:00:00",
        "sender": sender,
        "recipients": ["Owen Owner <owner@example.com>"],
        "cc": [],
        "bcc": [],
        "subject": subject,
        "body": f"About {subject}.",
        "status": "received",
        "read": True,
    }


@pytest.fixture(autouse=True)
def mailbox(tmp_path, monkeypatch, mail_from):
    """The tools' tables and the copy in this test's database; the double over a
    mailbox of four conversations, each held in the copy."""
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "tools.db")
    monkeypatch.setattr(store, "_db_ready", False)
    path = tmp_path / "mailbox.json"
    path.write_text(
        json.dumps(
            {
                "account_email": "owner@example.com",
                "emails": [
                    email("party-1", "Tom <tom@example.org>", "Party", 18),
                    email("bill-1", "billing@shop.example", "Your invoice", 17),
                    email("hike-1", MARK, "Hiking on Saturday", 16),
                    email("reunion-1", MARK, "Family Reunion", 15),
                ],
            }
        )
    )
    connected = mail_from(path)
    store.ensure_ready()
    door = mail_copy.door()
    assert mail_copy.threads(mail_copy.search(door, "in:inbox", 10, None))
    return connected


def rows(*ids: str) -> dict:
    return {
        "app": "mail",
        "what": What(None, None, "emails"),
        "rows": [(Ref("mail", i), n) for n, i in enumerate(ids, start=1)],
        "open": None,
    }


def drafted(
    tmp_path,
    arguments: dict,
    *,
    screen_open: str | None = None,
    opened: str | None = None,
    listed: tuple[str, ...] = (),
) -> dict:
    """Run `draft_email` with `arguments` in a turn that had `screen_open` open on the
    screen as it began, opened `opened` with a tool, and whose list holds `listed`;
    the draft as stored."""
    db = tmp_path / "chat.db"
    thread = conversations.create_thread(db_path=db)
    record.append_user(thread, "t1", "reply to Mark", surface="web", db_path=db)
    if screen_open is not None:
        shown = {**rows(), "open": Ref("mail", screen_open)}
        screen = snapshot.from_tool("screen", shown)
        screen = dataclasses.replace(screen, source="screen", request_id=None)
        snapshot.record(thread, "t1", screen, db_path=db)
    if opened is not None:
        shown = {**rows(*listed), "open": Ref("mail", opened)}
        snapshot.record(thread, "t1", snapshot.from_tool("c1", shown), db_path=db)
    if listed:
        snapshot.record(
            thread, "t1", snapshot.from_tool("c2", rows(*listed)), db_path=db
        )
    asked = record.append_assistant(
        thread,
        "t1",
        "",
        requests=[{"name": "draft_email", "arguments": arguments}],
        stop_reason=None,
        db_path=db,
    )
    with snapshot.request(thread, asked.payload["requests"][0]["id"], db):
        result = registry.run("draft_email", arguments)
    assert not result.failed, str(result)
    with store.connect() as conn:
        return dict(conn.execute("SELECT * FROM drafts ORDER BY id DESC").fetchone())


def to_mark(subject: str = "Re: Family Reunion", **more) -> dict:
    return {
        "to": "mark@example.org",
        "subject": subject,
        "body": "Count me in.",
        **more,
    }


def test_a_reply_with_the_email_open_on_the_screen_is_linked_to_it(tmp_path):
    draft = drafted(tmp_path, to_mark("Sure"), screen_open=REUNION, listed=(HIKE,))
    assert draft["reply_to"] == REUNION


def test_a_reply_to_the_email_the_turn_opened_is_linked_to_it(tmp_path):
    draft = drafted(tmp_path, to_mark("Sure"), opened=HIKE, listed=(REUNION, HIKE))
    assert draft["reply_to"] == HIKE


def test_a_reply_after_a_search_with_one_email_from_them_is_linked(tmp_path):
    draft = drafted(tmp_path, to_mark("Sure"), listed=(BILL, REUNION, PARTY))
    assert draft["reply_to"] == REUNION


def test_two_conversations_from_them_the_subject_decides(tmp_path):
    listed = (REUNION, HIKE)
    hike = drafted(tmp_path, to_mark("RE: fwd:  hiking on  saturday"), listed=listed)
    assert hike["reply_to"] == HIKE
    neither = drafted(tmp_path, to_mark("Sunday?"), listed=listed)
    assert neither["reply_to"] is None


def test_a_number_given_as_reply_to_names_the_email_on_the_list(tmp_path):
    draft = drafted(tmp_path, to_mark("Sure", reply_to="2"), listed=(BILL, HIKE))
    assert draft["reply_to"] == HIKE
    # a conversation id the copy holds is taken as given
    given = drafted(tmp_path, to_mark("Sure", reply_to=PARTY), listed=(BILL,))
    assert given["reply_to"] == PARTY


def test_a_made_up_reply_to_is_dropped(tmp_path):
    made_up = drafted(tmp_path, to_mark(reply_to="0123456789abcdef"))
    assert made_up["reply_to"] is None
    # dropped, the reply is still found in view
    found = drafted(tmp_path, to_mark(reply_to="email-7"), listed=(BILL, REUNION))
    assert found["reply_to"] == REUNION
    off_the_list = drafted(tmp_path, to_mark(reply_to="9"), listed=(BILL,))
    assert off_the_list["reply_to"] is None


def test_a_new_email_to_someone_not_in_view_is_not_linked(tmp_path):
    draft = drafted(
        tmp_path,
        {"to": "new@example.org", "subject": "Re: Family Reunion", "body": "Hi."},
        screen_open=REUNION,
        listed=(REUNION, HIKE),
    )
    assert draft["reply_to"] is None


def test_outside_a_turn_nothing_is_linked():
    registry.run("draft_email", to_mark(reply_to=REUNION))
    with store.connect() as conn:
        assert conn.execute("SELECT reply_to FROM drafts").fetchone()[0] is None


def test_a_new_recipient_is_linked_again_from_what_is_in_view(tmp_path):
    draft = drafted(tmp_path, to_mark("Sure"), listed=(REUNION, PARTY))
    assert draft["reply_to"] == REUNION
    db = tmp_path / "chat.db"
    [thread] = [t.thread_id for t in conversations.list_threads(db_path=db)]
    arguments = {"draft_id": draft["id"], "to": "tom@example.org"}
    asked = record.append_assistant(
        thread,
        "t1",
        "",
        requests=[{"name": "update_draft", "arguments": arguments}],
        stop_reason=None,
        db_path=db,
    )
    with snapshot.request(thread, asked.payload["requests"][0]["id"], db):
        assert not registry.run("update_draft", arguments).failed
    with store.connect() as conn:
        row = conn.execute("SELECT reply_to FROM drafts WHERE id=?", (draft["id"],))
        assert row.fetchone()[0] == PARTY


def test_a_linked_draft_is_sent_inside_its_conversation(tmp_path, mailbox, monkeypatch):
    draft = drafted(tmp_path, to_mark(), screen_open=REUNION)
    sent = []
    real = mailbox.fetch

    def fetch(server_name, entry, arguments):
        if entry.name == mail_view.SEND_CALL:
            sent.append(arguments)
        return real(server_name, entry, arguments)

    monkeypatch.setattr(mailbox, "fetch", fetch)
    fields = {
        "to": draft["recipient"],
        "subject": draft["subject"],
        "body": draft["body"],
    }
    mail_view.PROVIDER.act(f"draft-{draft['id']}", "send", fields=fields)
    assert [a.get("replyThreadId") for a in sent] == [REUNION]
    thread = mail_copy.door().thread(REUNION)
    assert thread["messageCount"] == 2
