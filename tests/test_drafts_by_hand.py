"""Mail's Drafts tab (`mail_view`): the drafts kept on this Mac listed newest change
first in batches, read without the mailbox, opened, and edited or deleted by hand
through the real app (`POST /v0/apps/mail/items/{id}/act`) with the draft tools' own
checks, each refusal, the quiet line in the chat on the screen, a question waiting on
the draft; what the model reads of the tab on the screen and of a draft open on it; and
`update_draft` after a change by hand acting on the stored draft.

The model is scripted, the tools stubbed where the app is served; no model server, no
network, no mailbox (the copy of the mail has no door), every test on a database of its
own.
"""

import pytest
import test_api_app
from fake_model_server import final, reply, tool_call
from test_api_app import new_thread, read_thread, whole_turn

from assistant import app_view, clock, mail_copy, mail_view
from assistant.agent import engine, snapshot
from assistant.app_view import Ref, What
from assistant.conversations import record
from assistant.conversations import store as conversations
from assistant.mcp.shapers import gmail
from assistant.tools import mail, screen, store

PROVIDER = mail_view.PROVIDER
DRAFTS = What("drafts", None, "drafts")

# the app served as `test_api_app` serves it
db = test_api_app.db
start = test_api_app.start
ran = test_api_app.ran
names = test_api_app.names
client = test_api_app.client


@pytest.fixture(autouse=True)
def tables(tmp_path, monkeypatch):
    """The tools' tables in this test's own database; no mailbox to read."""
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "tools.db")
    monkeypatch.setattr(store, "_db_ready", False)
    monkeypatch.setattr(mail_copy, "door", lambda: None)


def seed(*drafts: dict) -> list[int]:
    """Drafts stored in order (recipient, subject, body; `changed` and `reply_to` as
    given), their ids."""
    store.ensure_ready()
    made = []
    with store.connect() as conn:
        for n, draft in enumerate(drafts):
            row = {
                "recipient": f"person{n}@example.org",
                "subject": f"Subject {n}",
                "body": f"Body {n}",
                "changed": f"2024-05-1{n % 10}T09:00:00+00:00",
                **draft,
            }
            made.append(
                conn.execute(
                    f"INSERT INTO drafts ({','.join(row)}) "
                    f"VALUES ({','.join('?' * len(row))})",
                    tuple(row.values()),
                ).lastrowid
            )
    return made


def stored(did: int) -> dict:
    with store.connect() as conn:
        row = conn.execute("SELECT * FROM drafts WHERE id=?", (did,)).fetchone()
    return None if row is None else dict(row)


def ids(listed: app_view.Listed) -> list[str]:
    return [item.ref.id for item in listed.items]


FIELDS = {"to": "sam@example.org", "subject": "Sunday", "body": "9 works.\nEmma"}


# ---------- the tab ----------


def test_the_drafts_tab_lists_the_drafts_newest_change_first_without_the_mailbox():
    older, newer, same_moment = seed(
        {"changed": "2024-05-14T09:00:00+00:00"},
        {"changed": "2024-05-15T09:00:00+00:00", "body": "  Hello\n\n  there  "},
        {"changed": "2024-05-14T09:00:00+00:00"},
    )

    listed = PROVIDER.list("drafts", None, None)

    # the newest change first; a tie, the newest draft first
    assert ids(listed) == [f"draft-{newer}", f"draft-{same_moment}", f"draft-{older}"]
    assert (listed.what, listed.first, listed.next) == ("drafts", 1, None)
    top = listed.items[0]
    assert top.ref == Ref("draft", f"draft-{newer}")
    assert top.fields == {
        "to": "person1@example.org",
        "subject": "Subject 1",
        "preview": "Hello there",
        "when": gmail._page_when({"date": "2024-05-15T09:00:00+00:00"}),
    }
    said = gmail._when({"date": "2024-05-15T09:00:00+00:00"})
    assert top.line == f"person1@example.org | Subject 1 | changed {said}"
    assert top.outside_text is False


def test_the_drafts_tab_comes_in_batches_numbered_on():
    seed(*({} for _ in range(mail_view.BATCH + 3)))

    first = PROVIDER.list("drafts", None, None)
    second = PROVIDER.list("drafts", None, first.next)

    assert len(first.items) == mail_view.BATCH
    assert (len(second.items), second.first, second.next) == (3, 26, None)
    assert not set(ids(first)) & set(ids(second))
    for bad in ("nonsense", '["x", 1, 0]', "[1, 2]"):
        with pytest.raises(app_view.BadRequest, match="cursor"):
            PROVIDER.list("drafts", None, bad)


def test_no_drafts_is_an_empty_list():
    listed = PROVIDER.list("drafts", None, None)
    assert (listed.items, listed.what) == ((), "drafts")


def test_drafts_and_emails_by_id():
    [did] = seed({})
    assert set(PROVIDER.get([f"draft-{did}", "draft-99"])) == {f"draft-{did}"}
    # an email still needs the mailbox, which is not there; so does any id that is no
    # draft's as the store writes it ("draft-012" for 12)
    for email in ("18c2f4a9b7e01d55", f"draft-0{did}"):
        with pytest.raises(app_view.NotConnected):
            PROVIDER.get([f"draft-{did}", email])


# ---------- a draft opened ----------


def test_a_draft_opens_with_its_fields_and_reads_to_the_model_as_list_drafts_gives_it():
    plain, reply = seed({}, {"reply_to": "18c2f4a9b7e01d55"})

    opened = PROVIDER.open(f"draft-{plain}")

    assert opened == {
        "ref": {"kind": "draft", "id": f"draft-{plain}"},
        "to": "person0@example.org",
        "subject": "Subject 0",
        "body": "Body 0",
        "when": gmail._page_when({"date": "2024-05-10T09:00:00+00:00"}),
        "reply": None,
        "confirms": False,  # no Gmail here: the page asks its own question
        "text": mail.block(stored(plain)),
    }
    assert opened["text"] == (
        f"#{plain} · To: person0@example.org · Subject: Subject 0 · changed 2024-05-10"
        "\nBody 0"
    )
    # a reply whose email the copy does not hold (no mailbox here): no subject, no fetch
    assert PROVIDER.open(f"draft-{reply}")["reply"] == {
        "ref": {"kind": "mail", "id": "18c2f4a9b7e01d55"},
        "subject": None,
    }
    with pytest.raises(app_view.NotFound):
        PROVIDER.open("draft-99")


# ---------- a change by hand, on the provider ----------


def test_an_edit_writes_the_three_fields_and_moves_the_draft_to_the_top():
    first, second = seed({}, {})
    with store.connect() as conn:
        conn.execute("UPDATE drafts SET asked=1 WHERE id=?", (first,))

    changed = PROVIDER.act(f"draft-{first}", "edit", fields=FIELDS)

    assert changed == [Ref("draft", f"draft-{first}")]
    now = stored(first)
    assert (now["recipient"], now["subject"], now["body"]) == (
        "sam@example.org",
        "Sunday",
        "9 works.\nEmma",
    )
    assert now["asked"] == 0  # live again, as update_draft leaves it
    assert ids(PROVIDER.list("drafts", None, None))[0] == f"draft-{first}"
    assert stored(second)["subject"] == "Subject 1"


@pytest.mark.parametrize(
    ("fields", "word"),
    [
        ({**FIELDS, "to": "sam"}, "to"),
        ({**FIELDS, "subject": "   "}, "subject"),
        ({**FIELDS, "body": "\n"}, "body"),
        (
            {"to": "person0@example.org", "subject": "Subject 0", "body": "Body 0"},
            "unchanged",
        ),
        ({"to": "sam@example.org", "subject": "Sunday"}, "fields"),
        ({**FIELDS, "cc": "x@example.org"}, "fields"),
        (None, "fields"),
    ],
)
def test_an_edit_the_draft_tools_would_refuse_is_refused_and_writes_nothing(
    fields, word
):
    [did] = seed({})
    before = stored(did)

    with pytest.raises(app_view.BadRequest) as refused:
        PROVIDER.act(f"draft-{did}", "edit", fields=fields)

    assert refused.value.args[0] == word
    assert stored(did) == before


def test_an_email_and_a_draft_not_there_are_refused():
    with pytest.raises(app_view.BadRequest, match="action"):
        PROVIDER.act("18c2f4a9b7e01d55", "edit", fields=FIELDS)
    [did] = seed({})
    with pytest.raises(app_view.BadRequest, match="action"):
        PROVIDER.act(f"draft-{did}", "forward")
    with pytest.raises(app_view.NotFound):
        PROVIDER.act("draft-99", "delete")


def test_a_delete_removes_the_draft():
    first, second = seed({}, {})
    assert PROVIDER.act(f"draft-{first}", "delete") == [Ref("draft", f"draft-{first}")]
    assert stored(first) is None
    assert ids(PROVIDER.list("drafts", None, None)) == [f"draft-{second}"]


def test_a_draft_changed_between_its_read_and_the_write_is_refused(monkeypatch):
    [did] = seed({})
    check = mail._change

    def rewritten_meanwhile(*args):
        found = check(*args)
        with store.connect() as conn:  # Splash changed it after the read
            conn.execute(
                "UPDATE drafts SET body='Other', changed='2024-05-20T00:00:00+00:00'"
            )
        return found

    monkeypatch.setattr(mail, "_change", rewritten_meanwhile)
    with pytest.raises(app_view.Conflict, match="changed"):
        PROVIDER.act(f"draft-{did}", "edit", fields=FIELDS)
    assert stored(did)["body"] == "Other"

    read = mail_view._stored

    def deleted_meanwhile(ids):
        found = read(ids)
        with store.connect() as conn:
            conn.execute("DELETE FROM drafts")
        return found

    monkeypatch.setattr(mail, "_change", check)
    monkeypatch.setattr(mail_view, "_stored", deleted_meanwhile)
    with pytest.raises(app_view.NotFound):
        PROVIDER.act(f"draft-{did}", "delete")


def test_update_draft_after_a_change_by_hand_acts_on_the_stored_draft():
    [did] = seed({})
    PROVIDER.act(f"draft-{did}", "edit", fields=FIELDS)

    with clock.pinned("2024-05-16"):
        said = mail._update_draft(did, subject="Monday")

    now = stored(did)
    # what the hand wrote stays where the model gave nothing
    assert (now["recipient"], now["subject"], now["body"]) == (
        "sam@example.org",
        "Monday",
        "9 works.\nEmma",
    )
    assert "To: sam@example.org · Subject: Monday" in said


# ---------- what the model reads ----------


def screen_of(*dids, open_id=None) -> snapshot.Snapshot:
    rows = tuple((Ref("draft", f"draft-{d}"), n) for n, d in enumerate(dids, 1))
    opened = None if open_id is None else Ref("draft", f"draft-{open_id}")
    return snapshot.Snapshot("s_1", "screen", None, "mail", DRAFTS, rows, opened)


def test_the_drafts_tab_on_the_screen_reads_as_the_users_own_list():
    first, second = seed({"changed": "2024-05-15T09:00:00+00:00"}, {})
    one = gmail._when({"date": "2024-05-15T09:00:00+00:00"})
    two = gmail._when({"date": "2024-05-11T09:00:00+00:00"})

    rendered = snapshot.render(screen_of(first, second))

    assert rendered.text == (
        "Mail is open on the screen. The user is looking at their drafts (2 drafts, "
        "most recently changed first):\n"
        f"1. person0@example.org | Subject 0 | changed {one}\n"
        f"2. person1@example.org | Subject 1 | changed {two}\n"
        "The user can see this list: if they asked you to read it out, say all of it "
        "from here; else do not. A draft can be opened, "
        "changed or thrown away by its number."
    )
    assert rendered.outside_text == ()  # the person's own text: no fence
    assert snapshot.line(screen_of(first, second)) == (
        "[A list of 2 drafts was shown here (drafts). Its numbers no longer apply.]"
    )
    PROVIDER.act(f"draft-{second}", "delete")
    assert snapshot.render(screen_of(first, second)).text.endswith(
        "thrown away by its number.\n\n[Draft 2 is no longer there.]"
    )


def test_an_empty_drafts_tab_and_a_draft_open_on_it():
    empty = screen_of()
    assert snapshot.render(empty).text == (
        "Mail is open on the screen. Its list (drafts) is empty."
    )
    assert snapshot.line(empty) == "[An empty list of drafts was shown here (drafts).]"

    [did] = seed({})
    opened = screen_of(open_id=did)
    assert snapshot.render(opened).text == (
        "This draft is open on the screen. The user is reading it. Its full text:\n"
        f"#{did} · To: person0@example.org · Subject: Subject 0 · changed 2024-05-10\n"
        "Body 0\n"
        "The user can see this draft. Answer questions about it from this text."
    )
    assert snapshot.line(opened) == (
        "[One draft was shown here. Its number no longer applies.]"
    )
    PROVIDER.act(f"draft-{did}", "delete")
    assert snapshot.render(opened).text == "[The open draft is no longer there.]"


def test_the_screen_tool_goes_to_the_drafts_tab_and_back_to_it():
    first, second = seed({}, {})
    seen = screen_of(open_id=first)
    with pytest.raises(Exception) as asked:
        screen._switch(seen, "")
    assert str(asked.value) == "Say which tab in tab: All, Unread, Starred, Drafts."
    switched = screen._switch(seen, "my drafts")
    assert not switched.failed
    assert str(switched) == (
        "Mail is now open on the screen, showing 2 drafts (drafts). The user can see "
        "them. If they asked you to read them out, say all of them from here; else do "
        "not."
    )
    assert switched.data["answer"] == "Switched to Drafts."
    assert switched.data["shown"]["what"] == DRAFTS
    assert switched.data["shown"]["open"] is None
    assert switched.data["shown"]["rows"] == [
        (Ref("draft", f"draft-{second}"), 1),
        (Ref("draft", f"draft-{first}"), 2),
    ]

    back = screen._back(seen)
    assert back.data["shown"]["what"] == DRAFTS
    assert back.data["shown"]["rows"] == [
        (Ref("draft", f"draft-{second}"), 1),
        (Ref("draft", f"draft-{first}"), 2),
    ]


# ---------- through the app ----------


def chat_with_a_turn(db) -> str:
    thread_id = conversations.create_thread(title="Errands", db_path=db)
    record.append_user(thread_id, record.new_turn_id(), "hi", surface="web", db_path=db)
    return thread_id


def act(client, did, **body):
    return client.post(f"/v0/apps/mail/items/draft-{did}/act", json=body)


def test_an_edit_and_a_delete_by_hand_write_their_quiet_lines(client, db):
    first, second = seed({}, {})
    thread_id = chat_with_a_turn(db)

    edited = act(client, first, action="edit", fields=FIELDS, thread_id=thread_id)
    deleted = act(client, second, action="delete", thread_id=thread_id)

    assert edited.json() == {
        "changed": [{"kind": "draft", "id": f"draft-{first}"}],
        "line": "You edited the draft to sam@example.org.",
    }
    # gone, it is named as it was
    assert deleted.json() == {
        "changed": [{"kind": "draft", "id": f"draft-{second}"}],
        "line": "You deleted the draft to person1@example.org.",
    }
    [turn] = read_thread(client, thread_id)["turns"]
    assert [part["line"] for part in turn["parts"] if part["type"] == "hand"] == [
        "You edited the draft to sam@example.org.",
        "You deleted the draft to person1@example.org.",
    ]
    # the model reads them beside the next message, as every quiet line
    record.append_user(
        thread_id, record.new_turn_id(), "and?", surface="web", db_path=db
    )
    entries = record.entries(thread_id, db_path=db)
    beside = snapshot.texts(thread_id, entries, engine.context_settings(), running=None)
    assert beside[entries[-1].id].text == (
        "[By hand in the app, not by you: the person edited the draft to "
        "sam@example.org.]\n\n"
        "[By hand in the app, not by you: the person deleted the draft to "
        "person1@example.org.]"
    )


@pytest.mark.parametrize("attempt", ["edit", "delete"])
def test_stale_manual_draft_change_cannot_overwrite_newer_edit(client, attempt):
    [did] = seed({})
    initial = {"to": "person0@example.org", "subject": "Subject 0", "body": "Body 0"}
    before = {"before_" + k: v for k, v in initial.items()}
    fresh = {**initial, **before, "subject": "New subject"}
    assert act(client, did, action="edit", fields=fresh).status_code == 200
    stale = (
        {**initial, **before, "body": "Changed here"} if attempt == "edit" else initial
    )
    result = act(client, did, action=attempt, fields=stale)
    assert result.status_code == 409 and result.json() == {"error": "changed"}
    assert stored(did)["subject"] == "New subject"
    assert stored(did)["body"] == "Body 0"


def test_incomplete_original_is_never_treated_as_an_unconditional_edit(client):
    [did] = seed({})
    result = act(
        client,
        did,
        action="edit",
        fields={**FIELDS, "before_to": "person0@example.org"},
    )
    assert result.status_code == 422 and result.json() == {"error": "fields"}
    assert stored(did)["body"] == "Body 0"


def test_atomic_edit_refuses_a_racing_change_with_same_timestamp(monkeypatch):
    [did] = seed({})
    check = mail._change

    def edit(*args):
        found = check(*args)
        with store.connect() as conn:
            conn.execute(
                "UPDATE drafts SET subject='Changed elsewhere' WHERE id=?", (did,)
            )
        return found

    monkeypatch.setattr(mail, "_change", edit)
    with pytest.raises(app_view.Conflict, match="changed"):
        PROVIDER.act(f"draft-{did}", "edit", fields=FIELDS)
    assert stored(did)["subject"] == "Changed elsewhere"
    assert stored(did)["body"] == "Body 0"


def test_the_refusals_of_a_change_by_hand_through_the_app(client):
    [did] = seed({})

    def refused(**body):
        answer = act(client, did, **body)
        return answer.status_code, answer.json()

    assert refused(action="edit", fields={**FIELDS, "to": "sam"}) == (
        422,
        {"error": "to"},
    )
    assert refused(action="edit", fields={"to": 1}) == (422, {"error": "fields"})
    assert refused(action="edit", fields=["to"]) == (422, {"error": "fields"})
    assert refused(action="edit") == (422, {"error": "fields"})
    assert refused(action="forward") == (422, {"error": "action"})
    assert (
        client.post(
            "/v0/apps/mail/items/draft-99/act", json={"action": "delete"}
        ).status_code
        == 404
    )
    assert stored(did)["subject"] == "Subject 0"


@pytest.mark.usefixtures("asks_first")
def test_a_question_waiting_on_a_draft_holds_its_change_by_hand(
    client, db, model_server
):
    first, second = seed({}, {})
    thread_id = new_thread(client)
    model_server.script(
        final(tool_calls=[tool_call("delete_draft", {"draft_id": first})])
    )
    messages = whole_turn(client, thread_id, "delete that draft")
    assert messages[-1]["data"] == {"stopped": "needs_decision"}
    [asked] = client.get("/v0/waiting").json()["waiting"]
    assert asked["refs"] == [{"kind": "draft", "id": f"draft-{first}"}]

    held = act(client, first, action="edit", fields=FIELDS, thread_id=thread_id)

    assert (held.status_code, held.json()) == (409, {"error": "waiting"})
    assert stored(first)["subject"] == "Subject 0"
    assert act(client, second, action="delete").status_code == 200


def test_a_message_sent_with_the_drafts_tab_or_a_draft_open_on_the_screen_is_taken(
    client, model_server
):
    first, second = seed({}, {})
    thread_id = new_thread(client)
    rows = [
        {"ref": {"kind": "draft", "id": f"draft-{did}"}, "pos": n}
        for n, did in enumerate((first, second), 1)
    ]
    for client_id, open_ref in (("c1", None), ("c2", rows[0]["ref"])):
        model_server.script(reply("It is to person0."))
        on_screen = {
            "app": "mail",
            "what": {"tab": "drafts"},
            "rows": [] if open_ref else rows,
            "open": open_ref,
        }
        with client.stream(
            "POST",
            f"/v0/threads/{thread_id}/messages",
            json={"text": "who is it to?", "client_id": client_id, "screen": on_screen},
        ) as response:
            assert response.status_code == 200
            response.read()
        test_api_app.idle(client, thread_id)

    listed, opened = (
        chat.json["messages"][-1]["content"] for chat in model_server.chats[-2:]
    )
    assert "The user is looking at their drafts (2 drafts" in listed
    assert "1. person0@example.org | Subject 0 | changed" in listed
    assert "This draft is open on the screen." in opened
    assert f"#{first} · To: person0@example.org · Subject: Subject 0" in opened
