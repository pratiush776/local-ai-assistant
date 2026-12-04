"""The calls of `web/API.md` (v0), through the real app and the real turn engine.

The model is scripted (tests/fake_model_server.py), the tools are stubbed, every test
has its own database and its own trace folder, and the start-up's read-ahead is
recorded instead of sent. No model server, no network: the app is driven in process
(Starlette's test client streams a response as the app writes it).
"""

import importlib.metadata
import json
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest
from fake_model_server import Stalled, final, piece, reply, tool_call
from fastapi.testclient import TestClient

from assistant import mcp
from assistant.agent import engine, security
from assistant.api import app as api
from assistant.api import labels, runs
from assistant.conversations import record
from assistant.conversations import store as conversations
from assistant.models import gateway
from assistant.tools import registry
from assistant.tools.tool import ToolResult
from assistant.trace import recorder

HERE = "http://127.0.0.1:8000"  # the address the page and its calls are served at


@pytest.fixture
def db(tmp_path):
    return tmp_path / "app.db"


@pytest.fixture
def start(monkeypatch, tmp_path):
    """What the app's start-up and the opening of a thread reach for, recorded: the
    model kept loaded, the read-aheads. Traces go to a folder of this test."""
    seen = SimpleNamespace(keep_loaded=0, read_ahead=[])

    def keep_loaded():
        seen.keep_loaded += 1

    def read_ahead(thread_id=None, *, settings, db_path):
        seen.read_ahead.append((thread_id, settings, db_path))
        return True

    monkeypatch.setattr(gateway, "keep_loaded", keep_loaded)
    monkeypatch.setattr(engine, "read_ahead", read_ahead)
    monkeypatch.setattr(security, "known_contacts", lambda: frozenset())
    monkeypatch.setattr(recorder, "TRACE_DIR", tmp_path / "traces")
    return seen


@pytest.fixture
def ran(monkeypatch):
    """Every tool returns a fixed result (`results[name]`, or "<name> ok")."""
    state = SimpleNamespace(calls=[], results={})

    def execute(name, args):
        state.calls.append((name, args))
        result = state.results.get(name, f"{name} ok")
        return result if isinstance(result, ToolResult) else ToolResult(result)

    monkeypatch.setattr(registry, "run", execute)
    return state


@contextmanager
def serving(db, web_dist=None):
    app = api.create_app(db_path=db, web_dist=web_dist or db.parent / "no-dist")
    with TestClient(app, base_url=HERE) as client:
        yield client


@pytest.fixture
def client(db, start, model_server, ran):
    with serving(db) as client:
        yield client


def until(condition, what, seconds=5.0):
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, f"timed out waiting for {what}"
        time.sleep(0.02)


def parse(response):
    """The messages of an event stream as they arrive: {"id", "event", "data"}, or
    {"comment"} for a comment line."""
    message: dict = {}
    for line in response.iter_lines():
        if not line:
            if message:
                yield message
                message = {}
        elif line.startswith(":"):
            message["comment"] = line[1:].strip()
        else:
            field, _, value = line.partition(": ")
            if field == "data":
                message[field] = json.loads(value)
            elif field == "id":
                message[field] = int(value)
            else:
                message[field] = value
    if message:
        yield message


def new_thread(client) -> str:
    created = client.post("/v0/threads")
    assert created.status_code == 201
    return created.json()["thread_id"]


def send(client, thread_id, text, client_id="c1"):
    return client.stream(
        "POST",
        f"/v0/threads/{thread_id}/messages",
        json={"text": text, "client_id": client_id},
    )


def whole_turn(client, thread_id, text, client_id="c1"):
    with send(client, thread_id, text, client_id) as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        return list(parse(response))


def read_thread(client, thread_id):
    got = client.get(f"/v0/threads/{thread_id}")
    assert got.status_code == 200
    return got.json()


def idle(client, thread_id):
    until(lambda: not read_thread(client, thread_id)["running"], "the turn to end")


def glued(messages):
    return "".join(m["data"]["text"] for m in messages if m["event"] == "delta")


def user_messages(db, thread_id):
    return [
        e.payload["text"]
        for e in record.entries(thread_id, db_path=db)
        if e.kind == "user"
    ]


# ---------- 1. status ----------


def test_status_is_waking_while_the_start_up_warm_up_runs_then_ready(
    db, start, monkeypatch
):
    release = threading.Event()
    warmed = []

    def slow_warm():
        warmed.append(True)
        release.wait(5)

    monkeypatch.setattr(gateway, "warm", slow_warm)
    with serving(db) as client:
        assert client.get("/v0/status").json() == {
            "model": "waking",
            "version": api.VERSION,
        }
        release.set()
        until(lambda: client.get("/v0/status").json()["model"] == "ready", "ready")
    assert warmed == [True]
    assert start.keep_loaded == 1
    assert api.VERSION == importlib.metadata.version("assistant")


def test_a_failed_warm_up_is_unreachable_and_a_later_status_call_heals_it(
    db, start, monkeypatch
):
    with serving(db) as client:  # no model server: the warm-up fails

        def status():
            return client.get("/v0/status").json()["model"]

        until(lambda: status() == "unreachable", "the failed warm-up")
        loads = []
        monkeypatch.setattr(gateway, "warm", lambda: loads.append(True))
        assert status() == "unreachable"
        assert loads == []  # not within HEAL_SECONDS of the last try
        monkeypatch.setattr(api, "HEAL_SECONDS", 0)
        assert status() == "unreachable"  # this call starts one warm-up...
        until(lambda: status() == "ready", "the healing warm-up")
        assert loads == [True]  # ...and only one, however many calls came meanwhile


def test_start_up_reads_ahead_with_a_web_turns_settings(db, start, model_server):
    with serving(db):
        until(lambda: start.read_ahead, "the start-up read-ahead")
    [(thread_id, settings, db_path)] = start.read_ahead
    assert (thread_id, db_path) == (None, db)
    assert settings == runs.settings()


def test_start_up_opens_the_door_before_it_reads_ahead(db, start, monkeypatch):
    order = []

    def door():
        order.append("door")
        return ["a problem of the settings"]  # logged, and the app starts

    def read_ahead(thread_id=None, *, settings, db_path):
        order.append("read-ahead")
        return True

    monkeypatch.setattr(mcp, "start", door)
    monkeypatch.setattr(engine, "read_ahead", read_ahead)
    with serving(db) as client:
        until(lambda: "read-ahead" in order, "the start-up read-ahead")
        assert client.get("/v0/status").status_code == 200
    assert order == ["door", "read-ahead"]


def test_a_door_that_can_not_start_does_not_stop_the_app(db, start, monkeypatch):
    def broken():
        raise RuntimeError("no settings file")

    monkeypatch.setattr(mcp, "start", broken)
    with serving(db) as client:
        assert client.post("/v0/threads").status_code == 201
        until(lambda: start.read_ahead, "the start-up read-ahead")


# ---------- 2. threads ----------


def test_threads_are_created_listed_newest_first_and_read(client, db, model_server):
    first = new_thread(client)
    second = new_thread(client)
    assert read_thread(client, first) == {
        "thread_id": first,
        "title": "",
        "turns": [],
        "running": False,
    }
    model_server.script(reply("Hello there."))
    whole_turn(client, first, "Say hello to me")

    listed = client.get("/v0/threads").json()["threads"]
    assert [t["thread_id"] for t in listed] == [first, second]
    assert listed[0]["title"] == "Say hello to me"
    assert set(listed[0]) == {"thread_id", "title", "last_message_at", "running"}
    assert listed[0]["last_message_at"].endswith("+00:00")  # ISO 8601, UTC
    shown = read_thread(client, first)
    [only] = shown["turns"]
    assert set(only) == {"turn_id", "user", "answer", "stopped"}
    assert (only["user"], only["answer"], only["stopped"]) == (
        "Say hello to me",
        "Hello there.",
        None,
    )


def test_job_threads_are_not_listed(client, db):
    conversations.create_thread(job_id="morning-brief", db_path=db)
    chat = new_thread(client)
    listed = client.get("/v0/threads").json()["threads"]
    assert [t["thread_id"] for t in listed] == [chat]


def test_an_unknown_or_deleted_thread_is_404(client, db):
    assert client.get("/v0/threads/nope").status_code == 404
    gone = new_thread(client)
    with conversations.connect(db) as conn:
        conn.execute(
            "UPDATE conversations SET status = 'deleted' WHERE thread_id = ?", (gone,)
        )
    assert client.get(f"/v0/threads/{gone}").status_code == 404
    assert client.get(f"/v0/threads/{gone}").json() == {"error": "not_found"}


def test_opening_a_thread_reads_it_ahead_with_web_settings(client, start, db):
    thread_id = new_thread(client)
    read_thread(client, thread_id)
    until(lambda: any(t == thread_id for t, _, _ in start.read_ahead), "read-ahead")
    [(_, settings, db_path)] = [r for r in start.read_ahead if r[0] == thread_id]
    assert settings == runs.settings() and db_path == db


def test_running_is_true_only_while_a_turn_runs(client, model_server):
    stalled = Stalled(before=piece("Working "), after=piece("on it.") + final())
    model_server.script(stalled)
    thread_id = new_thread(client)
    with send(client, thread_id, "summarise my week") as response:
        stream = parse(response)
        next(stream), next(stream)  # turn, then the first delta
        assert read_thread(client, thread_id)["running"] is True
        assert client.get("/v0/threads").json()["threads"][0]["running"] is True
        stalled.finish()
        list(stream)
    assert read_thread(client, thread_id)["running"] is False
    assert client.get("/v0/threads").json()["threads"][0]["running"] is False


# ---------- 3. a plain turn ----------


def test_a_plain_turn_streams_turn_deltas_and_done(client, model_server):
    model_server.script(reply(pieces=["Hello ", "there."]))
    thread_id = new_thread(client)

    messages = whole_turn(client, thread_id, "  hi  ", client_id="abc")

    assert messages[0] == {
        "id": 1,
        "event": "turn",
        "data": {"thread_id": thread_id, "client_id": "abc"},
    }
    assert [m["id"] for m in messages] == list(range(1, len(messages) + 1))
    assert [m["event"] for m in messages] == ["turn", "delta", "delta", "done"]
    assert messages[-1]["data"] == {"stopped": None}
    [only] = read_thread(client, thread_id)["turns"]
    assert glued(messages) == only["answer"] == "Hello there."
    assert only["user"] == "hi"  # stripped


# ---------- 4. a turn that looks something up ----------


def test_a_look_up_streams_its_label_and_the_engines_ok(client, model_server, ran):
    model_server.script(
        final(
            tool_calls=[
                tool_call("list_events", {"date": "2024-05-16"}),
                tool_call("no_such_tool", {}),
            ]
        ),
        reply("You have a dentist appointment."),
    )
    thread_id = new_thread(client)

    messages = whole_turn(client, thread_id, "what's on thursday?")

    looked = [m for m in messages if m["event"] in ("tool_call", "tool_result")]
    assert [(m["event"], m["data"]) for m in looked] == [
        ("tool_call", {"name": "list_events", "label": "Checking your calendar…"}),
        ("tool_result", {"name": "list_events", "ok": True}),
        ("tool_call", {"name": "no_such_tool", "label": "Working…"}),
        ("tool_result", {"name": "no_such_tool", "ok": False}),
    ]
    assert glued(messages) == "You have a dentist appointment."
    assert ran.calls == [("list_events", {"date": "2024-05-16"})]


def test_a_tool_that_fails_is_not_ok(client, model_server, ran):
    ran.results["calculate"] = ToolResult("Error: bad expression", failed=True)
    model_server.script(
        final(tool_calls=[tool_call("calculate", {"expression": "1/"})]),
        reply("I could not work that out."),
    )
    thread_id = new_thread(client)

    messages = whole_turn(client, thread_id, "what is 1/?")

    [result] = [m["data"] for m in messages if m["event"] == "tool_result"]
    assert result == {"name": "calculate", "ok": False}


def test_every_tool_that_runs_without_asking_has_a_label():
    for name in sorted(registry.names()):
        if not registry.get(name).asks:
            assert name in labels.LABELS, f"no label for {name}"
    assert labels.label("something_new") == labels.WORKING == "Working…"


# ---------- 5. nothing changes without a decision ----------


def test_a_change_stops_at_the_question_and_nothing_is_changed(
    client, model_server, ran, db
):
    model_server.script(
        piece("I'll set that reminder.")
        + final(
            tool_calls=[
                tool_call("add_reminder", {"text": "buy milk", "date": "2024-05-16"})
            ]
        ),
        reply("Your day is free."),
    )
    thread_id = new_thread(client)

    messages = whole_turn(client, thread_id, "remind me to buy milk")

    # the model is offered the whole menu, as on every surface
    offered = [s["function"]["name"] for s in model_server.chats[0].json["tools"]]
    assert offered == [entry["function"]["name"] for entry in registry.menu()]
    assert "add_reminder" in offered
    # the turn's stream ends at the question, which step 1 can not show
    assert [m["event"] for m in messages] == ["turn", "delta", "done"]
    assert messages[-1]["data"] == {"stopped": "needs_decision"}
    assert ran.calls == []
    # read back, the turn says the same while the question waits
    idle(client, thread_id)
    [only] = read_thread(client, thread_id)["turns"]
    assert (only["answer"], only["stopped"]) == (
        "I'll set that reminder.",
        "needs_decision",
    )
    assert engine.pending_approval(thread_id, db_path=db) is not None

    after = whole_turn(client, thread_id, "never mind. what's on today?", "c2")

    # the next message leaves the question behind: nothing ran, then or now
    assert after[-1]["data"] == {"stopped": None}
    earlier, latest = read_thread(client, thread_id)["turns"]
    assert earlier["stopped"] is None
    assert (latest["answer"], latest["stopped"]) == ("Your day is free.", None)
    assert engine.pending_approval(thread_id, db_path=db) is None
    assert ran.calls == []


def test_a_draft_is_written_without_asking(client, model_server, ran):
    model_server.script(
        final(
            tool_calls=[
                tool_call(
                    "draft_email",
                    {
                        "to": "mark@example.com",
                        "subject": "Saturday",
                        "body": "8 works.",
                    },
                )
            ]
        ),
        reply("I drafted it. It has not been sent."),
    )
    thread_id = new_thread(client)

    messages = whole_turn(client, thread_id, "draft a reply to Mark: 8 works")

    assert ("tool_call", {"name": "draft_email", "label": "Writing a draft…"}) in [
        (m["event"], m["data"]) for m in messages
    ]
    assert messages[-1]["data"] == {"stopped": None}
    assert [name for name, _ in ran.calls] == ["draft_email"]


# ---------- a new chat is prepared ----------


def test_prepare_reads_ahead_what_a_new_chat_begins_with(client, start, db):
    until(lambda: start.read_ahead, "the start-up read-ahead")
    start.read_ahead.clear()

    assert client.post("/v0/prepare").status_code == 204

    until(lambda: start.read_ahead, "the read-ahead")
    assert start.read_ahead == [(None, runs.settings(), db)]


def test_prepare_does_nothing_while_a_turn_runs(client, start, model_server):
    stalled = Stalled(before=piece("Working "), after=piece("on it.") + final())
    model_server.script(stalled)
    thread_id = new_thread(client)
    until(lambda: start.read_ahead, "the start-up read-ahead")
    with send(client, thread_id, "summarise my week") as response:
        stream = parse(response)
        next(stream), next(stream)
        start.read_ahead.clear()
        assert client.post("/v0/prepare").status_code == 204
        time.sleep(0.1)
        assert start.read_ahead == []  # the model answers one thing at a time
        stalled.finish()
        list(stream)


# ---------- 6. the page closed ----------


def test_a_reader_that_goes_away_does_not_stop_the_turn(client, model_server):
    stalled = Stalled(before=piece("Part one, "), after=piece("part two.") + final())
    model_server.script(stalled)
    thread_id = new_thread(client)

    with send(client, thread_id, "tell me in two parts") as response:
        stream = parse(response)
        assert next(stream)["event"] == "turn"
        assert next(stream)["data"] == {"text": "Part one, "}
    # the page is gone; the turn goes on
    assert not stalled.closed.is_set()
    stalled.finish()
    idle(client, thread_id)

    [only] = read_thread(client, thread_id)["turns"]
    assert (only["answer"], only["stopped"]) == ("Part one, part two.", None)


# ---------- 7. rejoin ----------


def test_a_reader_rejoins_a_running_turn_from_any_point(client, model_server):
    stalled = Stalled(before=piece("A"), after=piece("B") + final())
    model_server.script(stalled)
    thread_id = new_thread(client)
    events = f"/v0/threads/{thread_id}/events"

    with send(client, thread_id, "go") as response:
        first = parse(response)
        next(first), next(first)
        with client.stream("GET", f"{events}?after=0") as again:
            replay = parse(again)
            assert [next(replay)["id"], next(replay)["id"]] == [1, 2]
            stalled.finish()
            rest = list(replay)
        assert [m["id"] for m in rest] == list(range(3, 3 + len(rest)))
        assert rest[-1]["event"] == "done"
        assert [m["id"] for m in first] == [m["id"] for m in rest]

    with client.stream("GET", f"{events}?after=2") as later:
        tail = list(parse(later))
    assert tail == rest  # still joinable after it ended: from k+1 to done


def test_events_is_204_when_nothing_runs_and_after_the_keep_time(
    client, model_server, monkeypatch
):
    thread_id = new_thread(client)
    events = f"/v0/threads/{thread_id}/events?after=0"
    assert client.get(events).status_code == 204
    assert client.get("/v0/threads/nope/events?after=0").status_code == 204

    model_server.script(reply("I thought about it."))
    whole_turn(client, thread_id, "think")
    with client.stream("GET", events) as joined:  # inside the keep time (a minute)
        assert joined.status_code == 200
        assert [m["event"] for m in parse(joined)] == ["turn", "delta", "done"]
    # The keep time is read at each call, so the test moves it, not the clock: a short
    # real wait made this fail on a busy machine.
    monkeypatch.setattr(runs, "KEEP_SECONDS", 0)
    assert client.get(events).status_code == 204


# ---------- 8. stop ----------


def test_stop_ends_the_turn_as_cancelled_and_the_next_message_is_answered(
    client, model_server
):
    stalled = Stalled(before=piece("Rain until noon, "))
    model_server.script(stalled, reply("Sunny tomorrow."))
    thread_id = new_thread(client)

    with send(client, thread_id, "the forecast?") as response:
        stream = parse(response)
        next(stream), next(stream)
        assert client.post(f"/v0/threads/{thread_id}/stop").json() == {"stopped": True}
        rest = list(stream)
    assert rest[-1] == {"id": 3, "event": "done", "data": {"stopped": "cancelled"}}
    assert client.post(f"/v0/threads/{thread_id}/stop").json() == {"stopped": False}
    [only] = read_thread(client, thread_id)["turns"]
    assert (only["answer"], only["stopped"]) == ("Rain until noon, ", "cancelled")

    after = whole_turn(client, thread_id, "and tomorrow?", client_id="c2")

    assert after[-1]["data"] == {"stopped": None}
    assert glued(after) == "Sunny tomorrow."


def test_stop_with_nothing_running_is_false(client):
    thread_id = new_thread(client)
    assert client.post(f"/v0/threads/{thread_id}/stop").json() == {"stopped": False}


# ---------- 9. busy ----------


def test_a_second_message_while_a_turn_runs_is_busy_unless_it_is_a_retry(
    client, model_server, db
):
    stalled = Stalled(before=piece("Working "), after=piece("on it.") + final())
    model_server.script(stalled)
    thread_id = new_thread(client)

    with send(client, thread_id, "summarise my week", client_id="c1") as response:
        stream = parse(response)
        next(stream), next(stream)

        other = client.post(
            f"/v0/threads/{thread_id}/messages",
            json={"text": "and my calendar?", "client_id": "c2"},
        )
        assert other.status_code == 409
        assert other.json() == {"error": "busy"}

        with send(client, thread_id, "summarise my week", client_id="c1") as retry:
            joined = parse(retry)
            assert next(joined) == {
                "id": 1,
                "event": "turn",
                "data": {"thread_id": thread_id, "client_id": "c1"},
            }
            stalled.finish()
            rest = list(joined)
        assert rest[-1]["event"] == "done"
        list(stream)

    assert user_messages(db, thread_id) == ["summarise my week"]
    assert len(model_server.chats) == 1


def test_the_same_client_id_after_the_turn_ended_joins_it(client, model_server, db):
    model_server.script(reply("Once."), reply("Twice."))
    thread_id = new_thread(client)
    first = whole_turn(client, thread_id, "say it", client_id="same")
    again = whole_turn(client, thread_id, "say it", client_id="same")
    assert again == first
    assert user_messages(db, thread_id) == ["say it"]
    assert len(model_server.chats) == 1


# ---------- 10. endings ----------


def test_a_cut_off_turn_streams_no_closing_sentence(client, model_server, db):
    model_server.script(reply("The three steps are: one, two", done_reason="length"))
    thread_id = new_thread(client)

    messages = whole_turn(client, thread_id, "the three steps?")

    assert glued(messages) == "The three steps are: one, two"
    assert messages[-1]["data"] == {"stopped": "cut_off"}
    [only] = read_thread(client, thread_id)["turns"]
    assert (only["answer"], only["stopped"]) == (
        "The three steps are: one, two",
        "cut_off",
    )
    sentence = engine.ENDINGS["cut_off"]
    assert engine.history(thread_id, db_path=db)[-1]["content"] == (
        f"The three steps are: one, two{engine.SHOWN_SEPARATOR}⚠️ {sentence}"
    )


# ---------- 11. the trace ----------


def test_a_trace_is_captured_once_per_turn(client, model_server, tmp_path):
    model_server.script(reply("One."), reply("Two."))
    thread_id = new_thread(client)
    whole_turn(client, thread_id, "first", client_id="a")
    whole_turn(client, thread_id, "second", client_id="b")

    [day] = (tmp_path / "traces").glob("*.jsonl")
    traces = [json.loads(line) for line in day.read_text().splitlines()]
    assert [(t["query"], t["answer"]) for t in traces] == [
        ("first", "One."),
        ("second", "Two."),
    ]
    assert all(t["model_calls"] for t in traces)  # the engine's events, in full


# ---------- 12. bad messages ----------


def test_empty_text_is_422_and_an_unknown_thread_is_404(client, db):
    thread_id = new_thread(client)
    empty = client.post(
        f"/v0/threads/{thread_id}/messages", json={"text": "   ", "client_id": "c"}
    )
    assert empty.status_code == 422
    unknown = client.post(
        "/v0/threads/nope/messages", json={"text": "hi", "client_id": "c"}
    )
    assert unknown.status_code == 404
    assert user_messages(db, thread_id) == []
    assert conversations.get_thread("nope", db_path=db) is None


# ---------- 13. the page ----------


def test_the_built_web_app_is_served_outside_the_calls(db, start, tmp_path):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<p>Splash</p>")
    (dist / "assets" / "app.js").write_text("console.log('splash')")
    (tmp_path / "secret.txt").write_text("not served")

    with serving(db, web_dist=dist) as client:
        for path in ("/", "/c/abc"):
            page = client.get(path)
            assert page.status_code == 200 and page.text == "<p>Splash</p>"
            assert page.headers["cache-control"] == "no-cache"
        script = client.get("/assets/app.js")
        assert script.text == "console.log('splash')"
        nope = client.get("/v0/nope")
        assert nope.status_code == 404
        assert nope.headers["content-type"] == "application/json"
        assert client.post("/v0/nope").status_code == 404
        assert client.get("/v0/status").status_code == 200
    # a path that climbs out of the folder gets the page, never the file it names
    assert api._page(dist, "/../secret.txt") == (dist / "index.html").resolve()


def test_without_the_built_web_app_the_calls_still_work(db, start, tmp_path):
    with serving(db, web_dist=tmp_path / "missing") as client:
        assert client.get("/").status_code == 404
        assert client.get("/v0/status").status_code == 200
        assert client.post("/v0/threads").status_code == 201


def test_the_default_web_app_folder(monkeypatch, tmp_path):
    monkeypatch.setenv(api.WEB_DIST_ENV, str(tmp_path))
    assert api._default_dist() == tmp_path
    monkeypatch.delenv(api.WEB_DIST_ENV)
    repo = Path(__file__).resolve().parents[1]
    assert api._default_dist() == repo / "web" / "dist"


# ---------- 14. the comment line ----------


def test_a_comment_line_is_sent_after_each_silence(client, model_server, monkeypatch):
    monkeypatch.setattr(runs, "HEARTBEAT_SECONDS", 0.1)
    stalled = Stalled(before=piece("Hmm"), after=piece(".") + final())
    model_server.script(stalled)
    thread_id = new_thread(client)

    with send(client, thread_id, "think slowly") as response:
        stream = parse(response)
        next(stream), next(stream)
        assert next(stream) == {"comment": "waiting"}
        assert next(stream) == {"comment": "waiting"}
        stalled.finish()
        rest = [m for m in stream if "comment" not in m]
    assert [m["event"] for m in rest] == ["delta", "done"]


# ---------- 15. shutdown ----------


def test_shutdown_stops_a_running_turn_and_it_is_recorded_as_stopped(
    db, start, model_server, ran
):
    stalled = Stalled(before=piece("Half an answer"))
    model_server.script(stalled)
    with serving(db) as client:
        thread_id = new_thread(client)
        with send(client, thread_id, "a long question") as response:
            stream = parse(response)
            next(stream), next(stream)
    # the client has left, the app has shut down: the turn ended as stopped
    assert stalled.closed.is_set()
    [only] = engine.turns(thread_id, db_path=db)
    assert (only["answer"], only["stopped"]) == ("Half an answer", "cancelled")


# ---------- only this Mac's own pages ----------


def threads(db):
    return conversations.list_threads(db_path=db)


@pytest.mark.parametrize(
    "headers",
    [
        {"host": "evil.example:8000"},  # a website's own name, pointed at this Mac
        {"host": "evil.example"},
        {"origin": "https://evil.example"},  # a page of another website
        {"origin": "http://127.0.0.1:9999"},  # another program's page on this Mac
        {"origin": "null"},  # a page that hides where it came from
    ],
)
def test_a_request_another_website_sent_is_refused(client, db, headers):
    for refused in (
        client.post("/v0/threads", headers=headers),
        client.get("/v0/threads", headers=headers),
        client.get("/", headers=headers),
    ):
        assert refused.status_code == 403
        assert refused.json() == {"error": "forbidden"}
    assert threads(db) == []


@pytest.mark.parametrize(
    "headers",
    [
        {},  # the address bar, a command line: no origin
        {"origin": HERE},  # the page this server served
        {"host": "localhost:8000", "origin": "http://localhost:8000"},
        # the development server, passing its own page's calls on
        {"host": "localhost:5173", "origin": "http://localhost:5173"},
    ],
)
def test_a_request_this_servers_own_page_sent_is_served(client, db, headers):
    assert client.post("/v0/threads", headers=headers).status_code == 201
    assert len(threads(db)) == 1


# ---------- a trace that can not be written ----------


def test_a_trace_that_fails_is_logged_and_the_turn_is_whole(
    client, model_server, monkeypatch, caplog
):
    def full_disk(query, events):
        raise OSError("no space left on device")

    monkeypatch.setattr(recorder, "capture", full_disk)
    model_server.script(reply("One."), reply("Two."))
    thread_id = new_thread(client)

    first = whole_turn(client, thread_id, "first", client_id="a")
    idle(client, thread_id)
    second = whole_turn(client, thread_id, "second", client_id="b")

    assert (glued(first), glued(second)) == ("One.", "Two.")
    assert "the trace of the turn" in caplog.text
    assert "the loop failed after the answer" not in caplog.text
