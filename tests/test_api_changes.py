"""A change made at once, as the page gets it, and its Undo
(`POST /v0/threads/{id}/changes/{request_id}/undo`): through the real app and the real
tools, the model scripted, every test on databases of its own."""

import pytest
import test_api_app
import test_private_chat
from fake_model_server import final, reply, tool_call
from test_api_app import (
    HeldDistiller,
    answered,
    glued,
    idle,
    new_thread,
    read_thread,
    save,
    serving,
    until,
    whole_turn,
)

from assistant.media.keeper import Keeper
from assistant.tools import store

BANK = {"text": "Call the bank", "date": "2024-05-16", "time": "9 AM"}
LINE = "Removed again: Call the bank, Thursday, May 16 at 9:00 AM."

# the app served as `test_api_app` serves it, with the tools as they are
db = test_api_app.db
start = test_api_app.start
names = test_api_app.names


@pytest.fixture(autouse=True)
def tables(tmp_path, monkeypatch):
    """The tools' tables in this test's own database."""
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "tools.db")
    monkeypatch.setattr(store, "_db_ready", False)


@pytest.fixture
def client(db, start, model_server, names):
    with serving(db) as client:
        yield client


def reminders():
    store.ensure_ready()
    with store.connect() as conn:
        return [row["text"] for row in conn.execute("SELECT text FROM reminders")]


def adding(client, model_server):
    """A chat whose turn added the reminder: the chat, and the turn's messages."""
    model_server.script(
        final(tool_calls=[tool_call("add_reminder", BANK)]), reply("Done.")
    )
    thread_id = new_thread(client)
    messages = whole_turn(client, thread_id, "Remind me to call the bank.")
    idle(client, thread_id)
    return thread_id, messages


def undo(client, thread_id, request_id, **more):
    return client.post(f"/v0/threads/{thread_id}/changes/{request_id}/undo", **more)


def test_a_change_made_at_once_is_streamed_and_read_back_as_the_same(
    client, model_server
):
    thread_id, messages = adding(client, model_server)

    events = [m["event"] for m in messages]
    assert "decision" not in events and "tool_result" not in events
    assert events.index("tool_call") < events.index("change") < events.index("done")
    [change] = [m["data"] for m in messages if m["event"] == "change"]
    assert (change["outcome"], change["undo"]) == ("done", "open")
    assert change["change"]["done"] == "Reminder added"
    assert messages[-1]["data"] == {"stopped": None}
    assert glued(messages) == ""
    assert reminders() == ["Call the bank"]
    [turn] = read_thread(client, thread_id)["turns"]
    assert turn["parts"] == [{"type": "change", **change}]
    assert turn["steps"] == []


def test_undo_takes_it_back_and_a_second_press_changes_nothing(client, model_server):
    thread_id, messages = adding(client, model_server)
    [change] = [m["data"]["change"] for m in messages if m["event"] == "change"]

    for _ in range(2):
        answer = undo(client, thread_id, change["request_id"])
        assert answer.status_code == 200
        body = answer.json()
        assert (body["undo"], body["line"]) == ("done", LINE)
        assert [ref["kind"] for ref in body["changed"]] == ["reminder"]
        assert reminders() == []
    [[part]] = [turn["parts"] for turn in read_thread(client, thread_id)["turns"]]
    assert (part["outcome"], part["undo"]) == ("done", "done")


def test_undo_leaves_what_was_changed_since(client, model_server):
    thread_id, messages = adding(client, model_server)
    [change] = [m["data"]["change"] for m in messages if m["event"] == "change"]
    with store.connect() as conn:
        conn.execute("UPDATE reminders SET text = 'Call the other bank'")

    body = undo(client, thread_id, change["request_id"]).json()

    assert body["undo"] is None
    assert body["line"].endswith("was changed since, so I left it as it is.")
    assert reminders() == ["Call the other bank"]
    [[part]] = [turn["parts"] for turn in read_thread(client, thread_id)["turns"]]
    assert part["undo"] is None


def test_the_words_after_a_change_say_that_they_follow_its_receipt(
    client, model_server
):
    model_server.script(
        final(tool_calls=[tool_call("add_reminder", BANK)]),
        reply(pieces=["It's set. Which bank?", " Yours?"]),
        reply("Hello."),
    )
    thread_id = new_thread(client)
    messages = whole_turn(client, thread_id, "Remind me to call the bank.")
    idle(client, thread_id)
    assert [m["data"] for m in messages if m["event"] == "delta"] == [
        {"text": "It's set. Which bank?", "after_receipt": True},
        {"text": " Yours?"},
    ]
    messages = whole_turn(client, thread_id, "Hi.", client_id="c2")
    assert [m["data"] for m in messages if m["event"] == "delta"] == [
        {"text": "Hello."}
    ]


def test_undo_in_words_is_streamed_with_the_change_it_took_back(client, model_server):
    thread_id, messages = adding(client, model_server)
    [change] = [m["data"]["change"] for m in messages if m["event"] == "change"]

    messages = whole_turn(client, thread_id, "Undo that.", client_id="c2")

    assert [m["data"] for m in messages if m["event"] == "undone"] == [
        {"request_id": change["request_id"], "undo": "done"}
    ]
    assert glued(messages) == LINE
    assert reminders() == []


@pytest.mark.usefixtures("asks_first")
def test_a_change_said_yes_to_can_be_undone_too(client, model_server):
    model_server.script(
        final(tool_calls=[tool_call("add_reminder", BANK)]), reply("Done.")
    )
    thread_id = new_thread(client)
    messages = whole_turn(client, thread_id, "Remind me to call the bank.")
    idle(client, thread_id)
    [card] = [m["data"] for m in messages if m["event"] == "decision"]
    messages = answered(client, thread_id, card["request_id"], "yes")
    idle(client, thread_id)

    [outcome] = [m["data"] for m in messages if m["event"] == "outcome"]
    assert (outcome["outcome"], outcome["undo"]) == ("done", "open")
    [[part]] = [turn["parts"] for turn in read_thread(client, thread_id)["turns"]]
    assert (part["type"], part["undo"]) == ("decision", "open")
    assert undo(client, thread_id, card["request_id"]).json()["undo"] == "done"
    assert reminders() == []


def test_undo_of_what_is_not_there_is_404(client, model_server):
    thread_id, _ = adding(client, model_server)
    other = new_thread(client)
    request_id = read_thread(client, thread_id)["turns"][0]["parts"][0]["change"][
        "request_id"
    ]
    assert undo(client, "no-such-chat", request_id).status_code == 404
    assert undo(client, thread_id, "x:9").status_code == 404
    assert undo(client, other, request_id).status_code == 404  # another chat's
    assert reminders() == ["Call the bank"]


def test_undo_waits_while_splash_is_away_or_the_chat_is_held(
    db, start, model_server, names, monkeypatch
):
    distill = HeldDistiller()
    with serving(db, distill=distill) as client:
        thread_id, messages = adding(client, model_server)
        [change] = [m["data"]["change"] for m in messages if m["event"] == "change"]
        with monkeypatch.context() as held:
            held.setattr(Keeper, "away", lambda self: {"job": "video"})
            away = undo(client, thread_id, change["request_id"])
            assert (away.status_code, away.json()) == (409, {"error": "away"})
        assert save(client, thread_id).status_code == 202
        until(lambda: distill.calls, "the distiller")
        busy = undo(client, thread_id, change["request_id"])
        assert (busy.status_code, busy.json()) == (409, {"error": "busy"})
        assert reminders() == ["Call the bank"]
        distill.release()


def test_a_private_chat_asks_and_can_undo_its_own(client, model_server):
    thread_id, headers = test_private_chat.begin(client)
    model_server.script(
        final(tool_calls=[tool_call("add_reminder", BANK)]), reply("Done.")
    )
    messages = test_private_chat.ask(
        client, thread_id, headers, "Remind me to call the bank."
    )
    [card] = [m["data"] for m in messages if m["event"] == "decision"]
    path = f"/v0/threads/{thread_id}/decisions/{card['request_id']}"
    assert client.post(path, json={"answer": "yes"}, headers=headers).status_code == 200
    until(lambda: reminders() == ["Call the bank"], "the change")

    assert undo(client, thread_id, card["request_id"]).status_code == 404
    answer = undo(client, thread_id, card["request_id"], headers=headers)

    assert answer.json()["undo"] == "done"
    assert reminders() == []
