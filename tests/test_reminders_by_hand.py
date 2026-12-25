"""A reminder edited or deleted by hand in its row (`reminders_view`), through the real
app (`POST /v0/apps/reminders/items/{id}/act`): the reminder tools' own checks, each
refusal, the row's new place on its tab (or off it), the quiet line in the chat on the
screen, and a question waiting on the reminder holding the change.

The model is scripted where the app is served; no model server, no network; every test
on a database of its own. The suite pins today to 2024-05-15 (a Wednesday).
"""

import pytest
import test_api_app
from fake_model_server import final, tool_call
from test_api_app import new_thread, read_thread, whole_turn

from assistant import reminders_view
from assistant.agent import engine, snapshot
from assistant.app_view import BadRequest, Conflict, NotFound, Ref
from assistant.conversations import record
from assistant.conversations import store as conversations
from assistant.tools import reminders as tool
from assistant.tools import store

PROVIDER = reminders_view.PROVIDER

# the app served as `test_api_app` serves it
db = test_api_app.db
start = test_api_app.start
ran = test_api_app.ran
names = test_api_app.names
client = test_api_app.client


@pytest.fixture(autouse=True)
def tables(tmp_path, monkeypatch):
    """The tools' tables in this test's own database."""
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "tools.db")
    monkeypatch.setattr(store, "_db_ready", False)


def remind(text, date, time=None, done=0) -> str:
    """A reminder in the store, by its id on the page."""
    store.ensure_ready()
    with store.connect() as conn:
        rid = conn.execute(
            "INSERT INTO reminders (text,date,time,done) VALUES (?,?,?,?)",
            (text, date, time, done),
        ).lastrowid
    return f"reminder-{rid}"


def number(rid: str) -> int:
    """The number the store holds a reminder's page id (`remind`) by."""
    return int(rid.removeprefix("reminder-"))


def stored(rid: str) -> tuple | None:
    with store.connect() as conn:
        row = conn.execute(
            "SELECT text,date,time,done FROM reminders WHERE id=?", (number(rid),)
        ).fetchone()
    return None if row is None else tuple(row)


def texts(tab: str) -> list[str]:
    return [item.fields["text"] for item in PROVIDER.list(tab, None, None).items]


def fields(text="Call the bank", date="2024-05-15", time="17:00") -> dict:
    return {"text": text, "date": date, "time": time}


# ---------- the provider ----------


def test_the_reminders_take_an_edit_and_a_delete():
    assert PROVIDER.actions == ("done", "undone", "edit", "delete")


def test_a_row_carries_its_day_and_time_as_stored_for_the_page_and_its_line_is_the_same():
    rid = remind("Call the bank", "2024-05-16", "17:00")
    untimed = remind("Water the plants", "2024-05-15")

    items = PROVIDER.get([rid, untimed])

    assert items[rid].fields["date"] == "2024-05-16"
    assert items[rid].fields["time"] == "17:00"
    assert items[untimed].fields["time"] is None
    # what the model reads of the row is as it was
    assert items[rid].line == "Call the bank | Thursday, May 16 at 5:00 PM"


def test_an_edit_writes_the_three_fields_and_the_row_moves_to_its_new_place():
    first = remind("Call the bank", "2024-05-15", "17:00")
    remind("Pay rent", "2024-05-15", "09:00")

    changed = PROVIDER.act(
        first, "edit", fields=fields("Call the bank about the card", time="08:30")
    )

    assert changed == [Ref("reminder", first)]
    assert stored(first) == ("Call the bank about the card", "2024-05-15", "08:30", 0)
    assert texts("today") == ["Call the bank about the card", "Pay rent"]

    PROVIDER.act(first, "edit", fields=fields("Call the bank", "2024-06-30", ""))

    assert stored(first) == ("Call the bank", "2024-06-30", None, 0)  # no time
    assert texts("today") == ["Pay rent"]  # it left Today
    assert texts("later") == ["Call the bank"]


def test_a_time_is_read_as_the_tools_read_it():
    rid = remind("Call the bank", "2024-05-15")
    PROVIDER.act(rid, "edit", fields=fields(time="5 PM"))
    assert stored(rid) == ("Call the bank", "2024-05-15", "17:00", 0)


@pytest.mark.parametrize(
    ("given", "word"),
    [
        ({"text": "  "}, "text"),
        ({"date": "tomorrow"}, "date"),
        ({"date": "2024-02-30"}, "date"),
        ({"date": ""}, "date"),
        ({"time": "25:99"}, "time"),
        ({"time": "teatime"}, "time"),
    ],
)
def test_an_edit_the_tools_would_refuse_is_refused_by_its_field(given, word):
    rid = remind("Call the bank", "2024-05-15", "17:00")
    with pytest.raises(BadRequest) as refused:
        PROVIDER.act(rid, "edit", fields={**fields(), **given})
    assert refused.value.args == (word,)
    assert stored(rid) == ("Call the bank", "2024-05-15", "17:00", 0)


def test_an_edit_that_changes_nothing_is_unchanged():
    rid = remind("Call the bank", "2024-05-15", "17:00")
    with pytest.raises(BadRequest) as refused:
        PROVIDER.act(rid, "edit", fields=fields(" Call the bank ", time="5 PM"))
    assert refused.value.args == ("unchanged",)


@pytest.mark.parametrize(
    "given",
    [
        None,
        {"text": "x", "date": "2024-05-15"},
        {**fields(), "done": "yes"},
        {**fields(), "time": None},
    ],
)
def test_fields_that_are_not_the_three_strings_are_refused(given):
    rid = remind("Call the bank", "2024-05-15")
    with pytest.raises(BadRequest) as refused:
        PROVIDER.act(rid, "edit", fields=given)
    assert refused.value.args == ("fields",)


def test_a_delete_removes_the_reminder():
    rid = remind("Call the bank", "2024-05-15")
    assert PROVIDER.act(rid, "delete") == [Ref("reminder", rid)]
    assert stored(rid) is None
    with pytest.raises(NotFound):
        PROVIDER.act(rid, "delete")
    with pytest.raises(NotFound):
        PROVIDER.act(rid, "edit", fields=fields())


def test_a_reminder_changed_between_the_read_and_the_write_is_refused_as_changed(
    monkeypatch,
):
    rid = remind("Call the bank", "2024-05-15")
    real = tool._change

    def meanwhile(*args):
        found = real(*args)
        with store.connect() as conn:
            conn.execute(
                "UPDATE reminders SET text='Rewritten' WHERE id=?", (number(rid),)
            )
        return found

    monkeypatch.setattr(tool, "_change", meanwhile)
    with pytest.raises(Conflict) as refused:
        PROVIDER.act(rid, "edit", fields=fields(time="09:00"))
    assert refused.value.args == ("changed",)
    assert stored(rid) == ("Rewritten", "2024-05-15", None, 0)


def test_a_tick_is_as_it_was():
    rid = remind("Call the bank", "2024-05-15")
    assert PROVIDER.act(rid, "done") == [Ref("reminder", rid)]
    assert stored(rid)[3] == 1
    PROVIDER.act(rid, "undone", fields=fields("ignored"))
    assert stored(rid) == ("Call the bank", "2024-05-15", None, 0)


# ---------- through the app ----------


def chat_with_a_turn(db) -> str:
    thread_id = conversations.create_thread(title="Errands", db_path=db)
    record.append_user(thread_id, record.new_turn_id(), "hi", surface="web", db_path=db)
    return thread_id


def act(client, rid, **body):
    return client.post(f"/v0/apps/reminders/items/{rid}/act", json=body)


def test_an_edit_and_a_delete_by_hand_write_their_quiet_lines(client, db):
    first = remind("Call the bank", "2024-05-15")
    second = remind("Pay rent", "2024-05-18")
    thread_id = chat_with_a_turn(db)

    edited = act(
        client,
        first,
        action="edit",
        fields=fields("Call the bank about the card", time=""),
        thread_id=thread_id,
    )
    deleted = act(client, second, action="delete", thread_id=thread_id)

    assert edited.json() == {
        "changed": [{"kind": "reminder", "id": first}],
        "line": 'You changed the reminder "Call the bank about the card".',
    }
    # gone, it is named as it was
    assert deleted.json() == {
        "changed": [{"kind": "reminder", "id": second}],
        "line": 'You deleted the reminder "Pay rent".',
    }
    record.append_user(
        thread_id, record.new_turn_id(), "and?", surface="web", db_path=db
    )
    entries = record.entries(thread_id, db_path=db)
    beside = snapshot.texts(thread_id, entries, engine.context_settings(), running=None)
    assert beside[entries[-1].id].text == (
        "[By hand in the app, not by you: the person changed the reminder "
        '"Call the bank about the card".]\n\n'
        "[By hand in the app, not by you: the person deleted the reminder "
        '"Pay rent".]'
    )
    turn = read_thread(client, thread_id)["turns"][0]
    assert [part["line"] for part in turn["parts"] if part["type"] == "hand"] == [
        'You changed the reminder "Call the bank about the card".',
        'You deleted the reminder "Pay rent".',
    ]


def test_the_refusals_of_a_change_by_hand_through_the_app(client):
    rid = remind("Call the bank", "2024-05-15", "17:00")

    def refused(**body):
        answer = act(client, rid, **body)
        return answer.status_code, answer.json()

    assert refused(action="edit", fields=fields(text="")) == (422, {"error": "text"})
    assert refused(action="edit", fields=fields(date="x")) == (422, {"error": "date"})
    assert refused(action="edit", fields=fields(time="x")) == (422, {"error": "time"})
    assert refused(action="edit", fields=fields()) == (422, {"error": "unchanged"})
    assert refused(action="edit", fields={"text": 1}) == (422, {"error": "fields"})
    assert refused(action="edit") == (422, {"error": "fields"})
    assert refused(action="archive") == (422, {"error": "action"})
    assert act(client, "reminder-9999", action="delete").status_code == 404
    assert stored(rid) == ("Call the bank", "2024-05-15", "17:00", 0)


@pytest.mark.usefixtures("asks_first")
def test_a_question_waiting_on_a_reminder_holds_its_change_by_hand(
    client, model_server
):
    first = remind("Call the bank", "2024-05-15")
    second = remind("Pay rent", "2024-05-18")
    thread_id = new_thread(client)
    model_server.script(
        final(tool_calls=[tool_call("delete_reminder", {"reminder_id": number(first)})])
    )
    messages = whole_turn(client, thread_id, "delete that reminder")
    assert messages[-1]["data"] == {"stopped": "needs_decision"}

    held = act(client, first, action="edit", fields=fields(time=""))

    assert (held.status_code, held.json()) == (409, {"error": "waiting"})
    assert act(client, first, action="delete").json() == {"error": "waiting"}
    assert stored(first) == ("Call the bank", "2024-05-15", None, 0)
    assert act(client, second, action="delete").status_code == 200
