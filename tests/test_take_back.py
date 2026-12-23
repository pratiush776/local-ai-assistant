"""A spoken message taken back: while nothing of its answer was heard, shown or done, its
turn is erased, and the chat is as if it had never been sent.

What is left is looked for as `tests/test_delete_leaves_nothing.py` looks for a deleted
chat: long tokens in everything a turn holds, then the bytes of every file under the
test's data folder. The chat's own rows are compared whole with those before the message.
"""

import json
import sqlite3
import threading
import time
from contextlib import closing
from types import SimpleNamespace

import pytest
import test_api_app
import test_delete_leaves_nothing as deleted
import test_first_run as first_run
import test_guided_intro as intro
import test_private_chat as private
from fake_model_server import Stalled, final, piece, reply, tool_call, untimed
from test_api_app import (
    VOICED,
    listed,
    named,
    new_thread,
    parse,
    read_thread,
    serving,
    switched_on,
    until,
    voice_state,
    whole_turn,
    workers,
)
from test_delete_leaves_nothing import everything, found, token, traced_ids, turn_ids

from assistant.agent import snapshot
from assistant.api import runs
from assistant.conversations import record, take_back
from assistant.conversations import store as conversations
from assistant.knowledge.evidence import Evidence
from assistant.tools import registry, store
from assistant.tools.tool import ToolResult

start, names, engines = test_api_app.start, test_api_app.names, test_api_app.engines
db, data, profile = deleted.db, deleted.data, intro.profile
launch = first_run.launch


@pytest.fixture
def ran(monkeypatch):
    """Every tool returns `results[name]`, or "<name> ok", and notes when it ran."""
    state = SimpleNamespace(calls=[], results={})

    def execute(name, args):
        state.calls.append((name, time.monotonic()))
        result = state.results.get(name, f"{name} ok")
        return result if isinstance(result, ToolResult) else ToolResult(result)

    monkeypatch.setattr(registry, "run", execute)
    return state


@pytest.fixture
def client(db, data, names, ran):
    with serving(db) as client:
        yield client


def speak(client, thread_id, text, client_id="c1", headers=None, **more):
    """Send `text` as a spoken message that can be taken back."""
    said = {"text": text, "client_id": client_id, "voice_input": True, "open": True}
    return client.stream(
        "POST",
        f"/v0/threads/{thread_id}/messages",
        json={**said, **more},
        headers=headers,
    )


def whole(client, thread_id, text, client_id="c1", **more):
    with speak(client, thread_id, text, client_id, **more) as response:
        assert response.status_code == 200
        return list(parse(response))


def taken(client, thread_id, client_id="c1", headers=None) -> bool:
    answer = client.post(
        f"/v0/threads/{thread_id}/take-back",
        json={"client_id": client_id},
        headers=headers,
    )
    assert answer.status_code == 200
    return answer.json()["taken"]


def rows(db) -> dict[str, list]:
    """What the database holds of the chats, whole."""
    with closing(sqlite3.connect(db)) as con:
        return {
            table: sorted(con.execute(f"SELECT * FROM {table}").fetchall(), key=repr)
            for table in ("conversations", "thread_entries", "harvest_retries")
        }


def looks_up(ran, tokens):
    """What the model says to look something up, whose result and source are tokens."""
    passage = Evidence(id="memory:7", text=f"the {tokens['passage']}", score=1.0)
    ran.results["calculate"] = ToolResult(tokens["result"], {"evidence": [passage]})
    return final(tool_calls=[tool_call("calculate", {"expression": "2+2"})])


# ---------- nothing of the turn is left ----------


@pytest.mark.parametrize("earlier", [False, True], ids=["first", "later"])
@pytest.mark.parametrize("when", ["reading", "writing", "looked_up", "done", "named"])
def test_nothing_of_a_turn_taken_back_is_left(
    client, db, data, model_server, names, ran, monkeypatch, when, earlier
):
    thread_id = new_thread(client)
    if earlier:
        model_server.script(reply("The boiler is fine."))
        whole_turn(client, thread_id, "how is the boiler?", "c0")
        until(lambda: not workers(), "the earlier turn's work to end")
    before, turns_before = rows(db), turn_ids(db, thread_id)
    tokens = {k: token(k) for k in ("message", "reply", "result", "passage", "name")}
    held = Stalled(before=piece(f"It is {tokens['reply']}"))
    whole_reply = [looks_up(ran, tokens), reply(f"It is {tokens['reply']}.")]
    model_server.script(
        *{
            "reading": [Stalled()],
            "writing": [held],
            "looked_up": [looks_up(ran, tokens), held],
        }.get(when, whole_reply)
    )
    names.script(named(f"Trip {tokens['name']}"))
    monkeypatch.setattr(runs, "FOLLOW_SECONDS", 0 if when == "named" else 30)

    with speak(client, thread_id, f"I think {tokens['message']} and") as response:
        stream = parse(response)
        next(stream)
        if when in ("done", "named"):
            assert list(stream)[-1]["data"] == {"stopped": None}
        else:
            wait = held if when != "reading" else None
            until(
                lambda: (
                    wait.stalled.is_set() if wait else len(model_server.chats) > earlier
                ),
                "the model",
            )
        if when == "named":
            until(lambda: not workers(), "the name")
            if not earlier:
                title = listed(client, thread_id)["title"]
                assert title == f"Trip {tokens['name']}"
        ids = turn_ids(db, thread_id) | traced_ids(data, thread_id)
        [turn_id] = ids - turns_before
        wanted = {**tokens, "turn": turn_id}
        message = str(record.turn_entries(thread_id, turn_id, db_path=db)[0].id)
        beside = snapshot.Rendered(None, snapshot.Part("a page", "a page"))
        snapshot.keep(thread_id, message, beside)
        assert "message" in found(everything(data), tokens)
        if when in ("looked_up", "done", "named"):
            assert {"message", "result"} <= set(found(everything(data), tokens))

        assert taken(client, thread_id)

        if when not in ("done", "named"):
            assert list(stream)[-1]["data"] == {"stopped": "taken_back"}
    until(lambda: not workers(), "the worker to end")

    assert found(everything(data), wanted) == {}
    assert rows(db) == before
    assert snapshot.kept(thread_id, message) is None
    assert read_thread(client, thread_id)["naming"] is False

    model_server.script(reply("You are not sure."))
    after = whole(client, thread_id, "I think I am not sure", "c2")

    assert after[-1]["data"] == {"stopped": None}
    asked = json.dumps(untimed(model_server.chats[-1].json["messages"]))
    assert "I think I am not sure" in asked
    assert [k for k, v in tokens.items() if v in asked] == []
    turns = read_thread(client, thread_id)["turns"]
    assert len(turns) == earlier + 1 and turns[-1]["user"] == "I think I am not sure"


def test_a_private_chat_takes_a_message_back(db, start, names, ran, model_server):
    with serving(db) as client:
        thread_id, headers = private.begin(client)
        marker = token("private")
        stalled = Stalled(before=piece("Well, "))
        model_server.script(stalled, reply("All of it."))

        with speak(client, thread_id, marker, headers=headers) as response:
            stream = parse(response)
            next(stream), next(stream)
            assert taken(client, thread_id, headers=headers)
            assert list(stream)[-1]["data"] == {"stopped": "taken_back"}

        view = client.get(f"/v0/threads/{thread_id}", headers=headers).json()
        assert view["turns"] == []
        whole(client, thread_id, "The whole of it.", "c2", headers=headers)
        assert marker not in str(model_server.chats[-1].json["messages"])


def test_the_speech_of_a_turn_taken_back_stops(
    db, start, names, ran, engines, model_server
):
    db.parent.mkdir()
    switched_on(db, "voice_on")
    stalled = Stalled(before=piece("One sentence. Another one. And "))
    model_server.script(stalled)
    with serving(db, machine=VOICED) as client:
        until(lambda: voice_state(client) == "ready", "the engines to load")
        thread_id = new_thread(client)
        with speak(client, thread_id, "tell me", speak=True) as response:
            stream = parse(response)
            next(stream), next(stream)
            assert taken(client, thread_id)
        assert ("cancel",) in engines.speakers[0].heard
        gone = f"/v0/threads/{thread_id}/speech?client_id=c1"
        assert client.get(gone).status_code == 404


def test_what_the_message_undid_of_an_earlier_turn_is_done_again(
    client, db, model_server, ran
):
    """The question it left behind waits again, and a chat that was put away and saved
    to memory is so again."""
    asks = {"text": "milk", "date": "2024-05-16"}
    model_server.script(final(tool_calls=[tool_call("add_reminder", asks)]))
    thread_id = new_thread(client)
    assert whole_turn(client, thread_id, "remind me", "c0")[-1]["data"] == {
        "stopped": "needs_decision"
    }
    until(lambda: not workers(), "the turn's work to end")
    with conversations.connect(db) as con:
        con.execute(
            "UPDATE conversations SET status = 'retired', extracted_at = 'then'"
        )
        con.execute(
            "INSERT INTO harvest_retries VALUES (?, 2, 5.5)",
            (thread_id,),
        )
    before = rows(db)
    model_server.script(Stalled())

    with speak(client, thread_id, "or no") as response:
        next(parse(response))
        until(lambda: len(model_server.chats) == 2, "the model")
        assert rows(db) != before
        assert taken(client, thread_id)

    assert rows(db) == before
    turn = read_thread(client, thread_id)["turns"][0]
    assert turn["stopped"] == "needs_decision"


def test_what_happened_beside_the_turn_stays(client, db, model_server, monkeypatch):
    """A change made by hand while the answer was read aloud is under the turn before; a
    summary that covers the turn is gone."""
    monkeypatch.setattr(runs, "FOLLOW_SECONDS", 30)
    thread_id = new_thread(client)
    model_server.script(reply("Two."), reply("Three."))
    whole_turn(client, thread_id, "one", "c0")
    until(lambda: not workers(), "the turn's work to end")
    [first] = turn_ids(db, thread_id)
    last = record.entries(thread_id, db_path=db)[-1].id
    whole(client, thread_id, "two and", "c1")
    second = next(iter(turn_ids(db, thread_id) - {first}))
    line = {"app": "clock", "action": "done", "refs": [], "line": "Done: the bins"}
    record.append_note(thread_id, second, snapshot.HAND, line, db_path=db)
    for through in (last, record.entries(thread_id, db_path=db)[-1].id):
        note = {"text": "so far", "through": through}
        record.append_note(thread_id, None, "summary", note, db_path=db)

    assert taken(client, thread_id)

    since = record.entries(thread_id, after=last, db_path=db)
    assert [(e.turn_id, e.payload["what"]) for e in since] == [
        (None, "summary"),
        (first, snapshot.HAND),
    ]
    assert since[0].payload["data"]["through"] == last
    assert since[1].payload["data"] == line


# ---------- what can not be taken back ----------


def test_only_the_latest_open_message_is_taken_back(client, db, model_server):
    thread_id = new_thread(client)
    model_server.script(*[reply(f"Answer {n}.") for n in range(4)])
    path = f"/v0/threads/{thread_id}/take-back"

    assert not taken(client, thread_id)  # nothing was said
    whole_turn(client, thread_id, "typed", "c1")
    assert not taken(client, thread_id, "c1")
    whole(client, thread_id, "older", "c2")
    whole(client, thread_id, "latest", "c3")
    assert not taken(client, thread_id, "c2")
    assert not taken(client, thread_id, "another")
    assert len(read_thread(client, thread_id)["turns"]) == 3
    assert taken(client, thread_id, "c3")
    assert not taken(client, thread_id, "c3")
    assert [t["user"] for t in read_thread(client, thread_id)["turns"]] == [
        "typed",
        "older",
    ]
    assert client.post(path, json={}).status_code == 422
    gone = client.post("/v0/threads/nope/take-back", json={"client_id": "c"})
    assert gone.status_code == 404


def test_only_a_spoken_message_without_files_can_be_open(client):
    thread_id = new_thread(client)
    path = f"/v0/threads/{thread_id}/messages"
    said = {"text": "go on", "client_id": "c1", "open": True}
    for wrong in ({}, {"voice_input": False}, {"voice_input": True, "attachments": []}):
        wrong = {**said, **wrong}
        if "attachments" in wrong:
            wrong["attachments"] = ["one"]
        refused = client.post(path, json=wrong)
        assert (refused.status_code, refused.json()) == (422, {"error": "open"})
    assert read_thread(client, thread_id)["turns"] == []


def test_a_chat_held_for_its_delete_or_its_save_keeps_its_message(
    client, db, model_server
):
    live = runs.Runs(db)
    thread_id = new_thread(client)
    model_server.script(reply("Fine."))
    run = live.start(thread_id, "all of it", "c1", voice_input=True, open=True)
    assert run.finished.wait(5)
    assert live.hold(thread_id, "saving") == "held"
    assert not live.take_back(thread_id, "c1")
    live.release(thread_id, gone=False)
    assert not live.take_back(thread_id, "c1")  # it is saved: it stands


def test_nothing_starts_in_the_chat_while_a_message_is_taken_back(
    client, db, model_server, monkeypatch
):
    live = runs.Runs(db)
    thread_id = new_thread(client)
    model_server.script(Stalled())
    live.start(thread_id, "all of it", "c1", voice_input=True, open=True)
    real, seen = take_back.erase, []

    def erase(*args, **kwargs):
        seen.append(live.start(thread_id, "next", "c2"))
        seen.append(live.hold(thread_id, "deleting"))
        seen.append(live.when_idle(lambda: None))
        real(*args, **kwargs)

    monkeypatch.setattr(take_back, "erase", erase)
    assert live.take_back(thread_id, "c1")
    assert seen == ["busy", "busy", False]
    assert live.when_idle(lambda: None)


def test_work_that_does_not_end_in_time_is_stopped_and_stands(
    client, db, model_server, monkeypatch
):
    monkeypatch.setattr(runs, "SHUTDOWN_SECONDS", 0.1)
    live = runs.Runs(db)
    thread_id = new_thread(client)
    stalled = Stalled()
    model_server.script(stalled)
    monkeypatch.setattr(runs.engine, "cancel", lambda thread_id: False)
    run = live.start(thread_id, "all of it", "c1", voice_input=True, open=True)
    assert not live.take_back(thread_id, "c1")
    assert run.stop_asked and not run.taken
    assert not live.take_back(thread_id, "c1")
    stalled.finish()
    assert run.over.wait(5)
    assert record.entries(thread_id, db_path=db)


def test_a_chat_is_settled_once_the_step_that_can_not_be_stopped_has_ended(
    client, db, model_server, monkeypatch
):
    """The one who asks again and again (`private_chat`) waits meanwhile."""
    monkeypatch.setattr(runs, "SHUTDOWN_SECONDS", 0.2)
    began, let_go = threading.Event(), threading.Event()

    def looks(name, args):
        began.set()
        assert let_go.wait(5)
        return ToolResult("Nothing.")

    monkeypatch.setattr(registry, "run", looks)
    live = runs.Runs(db)
    thread_id = new_thread(client)
    model_server.script(final(tool_calls=[tool_call("day", {})]))
    run = live.start(thread_id, "what is on today?", "c1")
    assert began.wait(5)
    live.stop_all()

    asked = time.monotonic()
    assert live.settle(thread_id) is False
    assert time.monotonic() - asked >= 0.2

    let_go.set()
    assert live.settle(thread_id) is True and run.drained.is_set()


# ---------- nothing is done before the message is old enough ----------

ADDRESS = "https://example.org/tides"
ACTS = {
    "a card": ("add_reminder", {"text": "buy milk", "date": "2024-05-16"}),
    "a deletion": ("delete_reminder", {"reminder_id": 1}),
    "a web search": ("web_search", {"query": "tides"}),
    "a page": ("web_fetch", {"url": ADDRESS, "query": "tides"}),
}


@pytest.fixture
def reminders(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "reminders.db")
    monkeypatch.setattr(store, "_db_ready", False)
    store.ensure_ready()
    with store.connect() as con:
        con.execute("INSERT INTO reminders(text, date) VALUES ('milk', '2024-05-15')")


@pytest.mark.parametrize("act", ACTS)
def test_a_step_that_can_not_be_undone_waits(
    client, model_server, ran, reminders, monkeypatch, act
):
    monkeypatch.setattr(runs, "OPEN_SECONDS", 0.7)
    name, arguments = ACTS[act]
    model_server.script(
        final(tool_calls=[tool_call("calculate", {"expression": "2+2"})]),
        final(tool_calls=[tool_call(name, arguments)]),
        reply("There."),
    )
    thread_id = new_thread(client)
    began = time.monotonic()
    with speak(client, thread_id, f"look, {ADDRESS} about milk") as response:
        seen = [(m["event"], time.monotonic() - began) for m in parse(response)]

    assert ran.calls[0][0] == "calculate"
    assert ran.calls[0][1] - began < 0.6  # reading goes on without the wait
    done = dict(seen).get("decision") or ran.calls[1][1] - began
    assert done >= 0.7
    assert name in ("add_reminder", "delete_reminder") or ran.calls[1][0] == name
    assert not taken(client, thread_id)
    assert len(read_thread(client, thread_id)["turns"]) == 1


def test_a_typed_message_waits_for_nothing(client, model_server, ran, monkeypatch):
    monkeypatch.setattr(runs, "OPEN_SECONDS", 30)
    model_server.script(
        final(tool_calls=[tool_call("web_search", {"query": "tides"})]), reply("High.")
    )
    whole_turn(client, new_thread(client), "tides?")
    assert [name for name, _ in ran.calls] == ["web_search"]


def test_a_stop_ends_the_wait_and_nothing_is_done(
    client, model_server, ran, monkeypatch
):
    monkeypatch.setattr(runs, "OPEN_SECONDS", 30)
    model_server.script(final(tool_calls=[tool_call("web_search", {"query": "tides"})]))
    thread_id = new_thread(client)
    with speak(client, thread_id, "tides?") as response:
        stream = parse(response)
        next(stream)
        until(lambda: model_server.chats, "the model")
        assert client.post(f"/v0/threads/{thread_id}/stop").json()["stopped"]
        assert list(stream)[-1]["data"] == {"stopped": "cancelled"}
    assert ran.calls == []


def test_a_step_let_through_is_never_taken_back_and_the_other_way_round(
    client, model_server, ran, monkeypatch
):
    """Twenty times with both at about the same moment, the first and the last apart, so
    each of the two outcomes is seen."""
    monkeypatch.setattr(runs, "OPEN_SECONDS", 0.12)
    outcomes = []
    for n in range(20):
        ran.calls.clear()
        model_server.script(
            final(tool_calls=[tool_call("web_search", {"query": "tides"})]),
            reply("High."),
        )
        thread_id = new_thread(client)
        said = []

        def later(thread_id=thread_id, said=said, n=n):
            time.sleep({0: 0, 19: 0.4}.get(n, 0.1))
            said.append(taken(client, thread_id))

        with speak(client, thread_id, "tides?") as response:
            stream = parse(response)
            next(stream)
            worker = threading.Thread(target=later)
            worker.start()
            ended = list(stream)[-1]["data"]["stopped"]
        worker.join(5)
        until(lambda: not workers(), "the worker to end")
        [was_taken] = said
        assert was_taken == (not ran.calls), (n, ended)
        assert len(read_thread(client, thread_id)["turns"]) == (not was_taken)
        outcomes.append(was_taken)
        model_server._script.clear()
    assert outcomes[0] is True and outcomes[-1] is False


# ---------- the work after the answer ----------


def test_the_work_after_an_open_answer_waits(client, model_server, names, monkeypatch):
    monkeypatch.setattr(runs, "FOLLOW_SECONDS", 0.5)
    model_server.script(reply("Fine."))
    names.script(named("The boiler"))
    thread_id = new_thread(client)
    whole(client, thread_id, "how is the boiler?")
    ended = time.monotonic()
    assert read_thread(client, thread_id)["naming"] is True
    time.sleep(0.2)
    assert names.chats == []
    until(lambda: names.chats, "the name")
    assert time.monotonic() - ended >= 0.4


def test_a_name_that_comes_after_the_message_was_taken_back_is_not_written(
    client, db, model_server, names, monkeypatch
):
    monkeypatch.setattr(runs, "FOLLOW_SECONDS", 0)
    writing, let = threading.Event(), threading.Event()

    def name(seen):
        writing.set()
        assert let.wait(5)
        return named("The boiler")

    names.script(name)
    model_server.script(reply("Fine."))
    thread_id = new_thread(client)
    before = rows(db)
    whole(client, thread_id, "how is the")
    assert writing.wait(5)

    assert taken(client, thread_id)
    let.set()
    until(lambda: not workers(), "the worker to end")

    assert rows(db) == before


# ---------- the first conversation ----------


@pytest.mark.parametrize("setup", [False, True], ids=["later", "at the first start"])
def test_nothing_of_a_message_taken_back_is_noted_in_the_first_conversation(
    launch, profile, start, names, ran, monkeypatch, setup
):
    monkeypatch.setattr(runs, "OPEN_SECONDS", 1)
    app = launch() if setup else serving(profile[0], desktop=True)
    with app as web:
        thread_id = first_run.current(web) if setup else intro.begin(web)
        before = intro.review(web, thread_id)["guide"]
        with speak(web, thread_id, "I am Rory") as response:
            next(parse(response))
            assert taken(web, thread_id)
        assert intro.review(web, thread_id)["guide"] == before

        assert "Rory" in test_api_app.glued(whole(web, thread_id, "I am Rory", "c2"))
        assert not taken(web, thread_id, "c2")
        notes = intro.review(web, thread_id)["guide"]["notes"]
        assert intro.texts(notes) == {"name": "Rory"}


def test_an_introductions_notes_are_prepared_only_once_the_message_stands(
    client, db, model_server, monkeypatch
):
    monkeypatch.setattr(runs, "OPEN_SECONDS", 0.5)
    noted = []
    introduction = SimpleNamespace(answered=lambda *said: noted.append(said))
    live = runs.Runs(db, introduction=introduction)
    thread_id = conversations.create_thread(meeting=True, db_path=db)
    model_server.script(*[reply("Tell me more.")] * 2)

    run = live.start(thread_id, "I play the", "c1", voice_input=True, open=True)
    assert live.take_back(thread_id, "c1") and run.taken and not noted

    run = live.start(thread_id, "I play the cello", "c2", voice_input=True, open=True)
    assert run.finished.wait(5) and noted
    assert not live.take_back(thread_id, "c2")
