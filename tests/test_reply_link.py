"""A reply draft linked by code to the email it answers (`mail_view.reply_link`, run by
`draft_email` and by `update_draft` when the recipient changes): the model's
``reply_to`` considered when the address and explicit reply subject match, else found among what the turn has in front of it (the email open on the
screen, the emails the turn opened, the rows of its list) by the recipient being a
sender, the subject deciding between several; and the send of a linked draft inside
its conversation. As in Gmail, a reply lives in its conversation (the email opened
carries it, its row is marked) and keeps it while its recipients change; a new subject
makes it a new email (`mail_view.kept_link`).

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
    given = drafted(tmp_path, to_mark("Sure", reply_to=HIKE), listed=(BILL,))
    assert given["reply_to"] == HIKE


def test_real_thread_for_another_person_or_subject_cannot_capture_a_reply(tmp_path):
    other_person = drafted(tmp_path, to_mark("Sure", reply_to=PARTY), listed=(BILL,))
    assert other_person["reply_to"] is None
    wrong_subject = drafted(tmp_path, to_mark(reply_to=HIKE), listed=(HIKE,))
    assert wrong_subject["reply_to"] is None
    corrected = drafted(tmp_path, to_mark(reply_to="1"), listed=(HIKE, REUNION))
    assert corrected["reply_to"] == REUNION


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


# ---------- a reply draft in its conversation, as in Gmail ----------


def stored(reply_to: str | None, subject: str = "Re: Family Reunion") -> int:
    """A draft to Mark stored as linked by code to the conversation `reply_to`."""
    with store.connect() as conn:
        return conn.execute(
            "INSERT INTO drafts (recipient,subject,body,reply_to,changed) "
            "VALUES (?,?,?,?,?)",
            (MARK, subject, "Count me in.", reply_to, "2026-12-01T09:00:00+00:00"),
        ).lastrowid


def link_of(did: int) -> str | None:
    with store.connect() as conn:
        row = conn.execute("SELECT reply_to FROM drafts WHERE id=?", (did,))
        return row.fetchone()[0]


def edit(did: int, **change: str) -> None:
    """A hand edit of the draft `did` (`act` "edit"): its fields as stored but
    `change`."""
    with store.connect() as conn:
        row = conn.execute("SELECT * FROM drafts WHERE id=?", (did,)).fetchone()
    fields = {"to": row["recipient"], "subject": row["subject"], "body": row["body"]}
    mail_view.PROVIDER.act(f"draft-{did}", "edit", fields={**fields, **change})


def test_an_opened_conversation_carries_the_drafts_that_answer_it_oldest_first():
    first = stored(REUNION)
    stored(HIKE, "Re: Hiking on Saturday")
    second = stored(REUNION, "Re: family reunion")
    stored(None, "Party")

    opened = mail_view.PROVIDER.open(REUNION)

    drafts = opened["drafts"]
    assert [d["ref"] for d in drafts] == [
        {"kind": "draft", "id": f"draft-{first}"},
        {"kind": "draft", "id": f"draft-{second}"},
    ]
    assert drafts[0] == {
        "ref": {"kind": "draft", "id": f"draft-{first}"},
        "to": MARK,
        "subject": "Re: Family Reunion",
        "body": "Count me in.",
        "when": drafts[0]["when"],
        "reply": {"ref": {"kind": "mail", "id": REUNION}, "subject": "Family Reunion"},
        "confirms": False,  # the demo double asks no confirmation of its own
    }
    # the model's text of the conversation holds no draft
    assert "Count me in." not in opened["text"]
    assert mail_view.PROVIDER.open(PARTY)["drafts"] == []


def test_a_reply_draft_opened_names_its_conversation_for_the_page():
    did = stored(REUNION)
    assert mail_view.PROVIDER.open(f"draft-{did}")["reply"] == {
        "ref": {"kind": "mail", "id": REUNION},
        "subject": "Family Reunion",
    }


def test_a_row_of_a_conversation_a_draft_answers_is_marked():
    stored(HIKE, "Re: Hiking on Saturday")
    rows = mail_view.PROVIDER.list("all", None, None).items
    marked = {item.ref.id: item.fields["draft"] for item in rows}
    assert marked == {PARTY: False, BILL: False, HIKE: True, REUNION: False}
    # the line the model reads is unchanged
    hike = next(item for item in rows if item.ref.id == HIKE)
    assert "draft" not in hike.line.lower()
    found = mail_view.PROVIDER.get([HIKE, BILL])
    assert (found[HIKE].fields["draft"], found[BILL].fields["draft"]) == (True, False)


def test_a_hand_edit_to_another_subject_starts_a_new_email():
    did = stored(REUNION)
    edit(did, body="Count me in twice.")
    assert link_of(did) == REUNION
    edit(did, subject="RE: fwd:  family   REUNION")  # the same, as reply_link reads it
    assert link_of(did) == REUNION
    edit(did, subject="Dinner on Sunday")
    assert link_of(did) is None
    # a draft that answers nothing is not linked again by a subject
    edit(did, subject="Re: Family Reunion")
    assert link_of(did) is None


def test_a_hand_edit_of_the_recipients_keeps_the_conversation():
    did = stored(REUNION)
    edit(did, to="Mark Davies <mark@example.org>, tom@example.org")
    assert link_of(did) == REUNION


def test_update_draft_to_another_subject_starts_a_new_email():
    did = stored(REUNION)
    assert not registry.run("update_draft", {"draft_id": did, "body": "Yes."}).failed
    assert link_of(did) == REUNION
    same = {"draft_id": did, "subject": "Fwd: Family reunion"}
    assert not registry.run("update_draft", same).failed
    assert link_of(did) == REUNION
    other = {"draft_id": did, "subject": "Something else"}
    assert not registry.run("update_draft", other).failed
    assert link_of(did) is None


def test_a_conversation_the_copy_does_not_hold_keeps_its_link():
    did = stored("0123456789abcdef")
    edit(did, subject="Another subject")
    assert link_of(did) == "0123456789abcdef"
