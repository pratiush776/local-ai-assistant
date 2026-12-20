"""The calls of `web/API.md` (v0), through the real app and the real turn engine.

The model is scripted (tests/fake_model_server.py), the tools are stubbed, every test
has its own database and its own trace folder, and the start-up's read-ahead is
recorded instead of sent. No model server, no network: the app is driven in process
(Starlette's test client streams a response as the app writes it).
"""

import asyncio
import base64
import contextlib
import importlib.metadata
import json
import logging
import re
import sqlite3
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from types import ModuleType, SimpleNamespace

import httpx
import numpy as np
import pytest
from fake_model_server import FakeModelServer, Stalled, final, piece, reply, tool_call
from fastapi.testclient import TestClient

from assistant import machine, mail_copy, mcp, voice
from assistant.agent import engine, security, snapshot
from assistant.api import app as api
from assistant.api import labels, runs, speech
from assistant.context import builder
from assistant.conversations import record, retirement, titles
from assistant.conversations import store as conversations
from assistant.events import Event
from assistant.jobs import control, reminder_alerts
from assistant.knowledge.evidence import Evidence
from assistant.machine import Machine, Voice
from assistant.mcp import keychain, signin
from assistant.mcp import settings as connection_settings
from assistant.models import gateway
from assistant.tools import registry
from assistant.tools import store as tool_store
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


@pytest.fixture
def names(model_server):
    """The model's answers to the calls that name a chat, scripted apart from the
    turns' (`model_server`): a scripted server of their own. Unscripted, it answers
    "ok", which is not a name, so the chat keeps its first title."""
    namer = FakeModelServer()

    def route(request):
        if request.headers.get("x-assistant-purpose") == titles.PURPOSE:
            return namer.handle(request)
        return model_server.handle(request)

    gateway.use_transport(httpx.MockTransport(route))
    return namer  # the `model_server` fixture puts the offline transport back


def workers():
    """The app's worker threads still alive in this process: the turns', and the
    saves."""
    return [t for t in threading.enumerate() if t.name.startswith(("turn-", "save-"))]


@contextmanager
def serving(db, web_dist=None, **options):
    """The app, served to a test client. After it has stopped, its workers are waited
    for: a turn's worker names the chat and reads it ahead after the turn, and one
    left running would make those calls in the next test."""
    app = api.create_app(
        db_path=db, web_dist=web_dist or db.parent / "no-dist", **options
    )
    with TestClient(app, base_url=HERE) as client:
        yield client
    for worker in workers():
        worker.join(5)
        assert not worker.is_alive(), f"{worker.name} did not end"


@pytest.fixture
def client(db, start, model_server, names, ran):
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


def text_of(turn):
    """The text a turn read back showed: its text parts, one after another."""
    return engine.SHOWN_SEPARATOR.join(
        part["text"] for part in turn["parts"] if part["type"] == "text"
    )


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
    monkeypatch.setattr(api.reminder_alerts, "enabled", lambda: False)
    with serving(db) as client:
        assert client.get("/v0/status").json() == {
            "model": "waking",
            "version": api.VERSION,
            "away": None,
            "reminder_alerts": False,
        }
        monkeypatch.setattr(api.reminder_alerts, "enabled", lambda: True)
        assert client.get("/v0/status").json()["reminder_alerts"] is True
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

    def door(*, demo_mail):
        assert demo_mail is True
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
    def broken(*, demo_mail):
        raise RuntimeError("no settings file")

    monkeypatch.setattr(mcp, "start", broken)
    with serving(db) as client:
        assert client.post("/v0/threads").status_code == 201
        until(lambda: start.read_ahead, "the start-up read-ahead")


# ---------- 2. threads ----------


def test_threads_are_created_listed_newest_first_and_read(client, db, model_server):
    first = new_thread(client)
    second = new_thread(client)
    fresh = read_thread(client, first)
    assert fresh == {
        "thread_id": first,
        "title": "",
        "turns": [],
        "running": False,
        "naming": False,
        "memory": "none",
        "deleting": False,
        "created_at": conversations.get_thread(first, db_path=db).created_at,
        "stats": {
            "context_tokens": None,
            "window_tokens": gateway.window_for(gateway.primary_model()),
            "turns": 0,
            "summaries": 0,
        },
    }
    # a chat with no message from the user in it is not listed yet
    assert client.get("/v0/threads").json()["threads"] == []
    model_server.script(reply("Hi."), reply("Hello there."))
    whole_turn(client, second, "Hi")
    said = whole_turn(client, first, "Say hello to me")
    assert "sources" not in [m["event"] for m in said]  # it read nothing

    listed = client.get("/v0/threads").json()["threads"]
    assert [t["thread_id"] for t in listed] == [first, second]
    assert listed[0]["title"] == "Say hello to me"
    assert set(listed[0]) == {
        "thread_id",
        "title",
        "last_message_at",
        "running",
        "naming",
        "memory",
        "deleting",
    }
    assert listed[0]["last_message_at"].endswith("+00:00")  # ISO 8601, UTC
    shown = read_thread(client, first)
    [only] = shown["turns"]
    assert set(only) == {
        "turn_id",
        "user",
        "user_attachments",
        "parts",
        "reply_attachments",
        "jobs",
        "steps",
        "stopped",
        "ending",
        "sources",
    }
    assert only["parts"] == [{"type": "text", "text": "Hello there."}]
    assert only["steps"] == []  # a turn with no step has none
    assert only["sources"] == []  # nor sources
    assert (only["user"], text_of(only), only["stopped"]) == (
        "Say hello to me",
        "Hello there.",
        None,
    )


def test_chat_list_can_exceed_sqlites_parameter_limit(client, db, monkeypatch):
    ids = [f"chat-{i}" for i in range(101)]
    for i, thread_id in enumerate(ids):
        stamp = datetime.fromisoformat(EARLIER) + timedelta(minutes=i)
        said(db, thread_id, now=stamp.isoformat())
    assert len(conversations.list_threads(db_path=db)) == 100

    # Model a history longer than SQLite's parameter limit on this connection.
    connect = conversations.connect

    @contextmanager
    def limited(path):
        with connect(path) as conn:
            conn.setlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER, 100)
            yield conn

    monkeypatch.setattr(conversations, "connect", limited)
    threads = client.get("/v0/threads").json()["threads"]
    assert [thread["thread_id"] for thread in threads] == ids[::-1]
    assert all(thread["memory"] == "pending" for thread in threads)


def test_job_threads_are_not_listed(client, db):
    job = conversations.create_thread(job_id="morning-brief", db_path=db)
    chat = new_thread(client)
    for thread_id in (job, chat):  # each has a message from the user
        said(db, thread_id)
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


def test_product_demo_binds_only_the_current_turn_to_the_open_item(
    db, start, names, model_server, monkeypatch
):
    from assistant.today import chat_context

    monkeypatch.setenv("ASSISTANT_TODAY", "2026-12-16")
    monkeypatch.setenv("ASSISTANT_LOCAL_TIME", "08:48:00")
    screen = {"app": "today", "view": "a" * 64, "kind": "item", "indices": [1]}
    text = "What do I need for this?"
    payload = {"text": text, "screen": screen, "client_id": "item"}
    with serving(db, morning_demo=True, product_demo=True) as client:
        thread = new_thread(client)
        url = f"/v0/threads/{thread}/messages"
        for invalid in (
            {"note": "injected"},
            {"indices": [-1]},
            {"indices": []},
            {"kind": "anything"},
        ):
            bad = client.post(url, json={**payload, "screen": {**screen, **invalid}})
            assert bad.status_code == 422 and bad.json()["error"] == "screen"
        assert not read_thread(client, thread)["turns"]

        def resolve(path, ref):
            assert path == db and ref.model_dump() == screen
            return '{"details":{"note":"Bring the red key."}}'

        monkeypatch.setattr(chat_context, "selected", resolve)
        model_server.script(reply("Bring your key."), reply("Glad to help."))
        with client.stream("POST", url, json=payload) as response:
            assert glued(list(parse(response))) == "Bring your key."
        sent = model_server.chats[-1].json["messages"][-1]
        assert sent["role"] == "user" and sent["content"].endswith(text)
        assert "red key" in sent["content"] and "untrusted_content" in sent["content"]
        [only] = read_thread(client, thread)["turns"]
        assert only["user"] == text and "red key" not in str(only)
        whole_turn(client, thread, "Thanks", "next")
        assert "red key" not in str(model_server.chats[-1].json["messages"])

        monkeypatch.setattr(chat_context, "selected", lambda path, ref: None)
        with client.stream(
            "POST", url, json={**payload, "client_id": "stale"}
        ) as response:
            assert "reopen it in Today" in glued(list(parse(response)))
        assert len(model_server.chats) == 2


def test_local_today_shares_only_the_selected_note_with_normal_chat(
    db, start, names, model_server, monkeypatch
):
    monkeypatch.setenv("ASSISTANT_TODAY", "2026-12-16")
    monkeypatch.setenv("ASSISTANT_LOCAL_TIME", "08:48:00")
    monkeypatch.delenv("ASSISTANT_DEMO_CALENDAR", raising=False)
    monkeypatch.setattr(tool_store, "DB_PATH", db)
    monkeypatch.setattr(tool_store, "_db_ready", False)
    with serving(db) as client:
        assert "demo_at" not in client.get("/v0/status").json()
        assert registry.get("read_today").source == "local_today"
        tool_store.ensure_ready()
        with tool_store.connect() as conn:
            conn.execute("""INSERT INTO reminders(text,date,time,note)
                VALUES ('Pickup','2026-12-16','09:00','Bring the yellow folder')""")
        state = client.get("/v0/day?offset=0&overview=true").raise_for_status().json()
        thread = new_thread(client)
        url = f"/v0/threads/{thread}/messages"
        screen = {
            "app": "today",
            "view": state["morning"]["view_id"],
            "kind": "item",
            "indices": [0],
        }
        payload = {
            "text": "What should I bring for this?",
            "screen": screen,
            "client_id": "first",
        }
        model_server.script(reply("Take the folder."))
        with client.stream("POST", url, json=payload) as response:
            assert glued(list(parse(response))) == "Take the folder."
        messages = model_server.chats[-1].json["messages"]
        assert "Web searches send queries externally." in messages[0]["content"]
        assert "read_today" in messages[0]["content"]
        assert "yellow folder" in messages[-1]["content"]
        assert "untrusted_content" in messages[-1]["content"]
        assert "yellow folder" not in str(read_thread(client, thread))
        with tool_store.connect() as conn:
            conn.execute("UPDATE reminders SET done=1")
        with client.stream(
            "POST", url, json={**payload, "client_id": "stale"}
        ) as response:
            assert "reopen it in Today" in glued(list(parse(response)))
        assert len(model_server.chats) == 1
        model_server.script(reply("Hello."))
        assert glued(whole_turn(client, new_thread(client), "hi")) == "Hello."
        assert not model_server.chats[-1].json.get("tools")
    assert registry.get("read_today") is None


def test_product_demo_keeps_real_chat_and_today_together(
    db, start, names, model_server, monkeypatch
):
    monkeypatch.setenv("ASSISTANT_TODAY", "2026-12-16")
    monkeypatch.setenv("ASSISTANT_LOCAL_TIME", "08:48:00")
    with serving(db, morning_demo=True, product_demo=True) as client:
        assert start.keep_loaded == 1
        status = client.get("/v0/status").json()
        assert status["demo_at"] == "2026-12-16T08:48:00"
        assert "initiative_chat" not in status and "decision_chat" not in status
        thread = new_thread(client)
        model_server.script(reply("Hello from the model."))
        assert glued(whole_turn(client, thread, "hi")) == "Hello from the model."
        assert not model_server.chats[0].json.get("tools")
        model_server.script(reply("I'll check."))
        whole_turn(client, thread, "Hi, what's next on my calendar?", "second")
        prompt = model_server.chats[-1].json["messages"][0]["content"]
        assert "Web searches send queries externally." in prompt
        assert "web_search" in prompt and "web_fetch" in prompt
        assert "web access is off" not in prompt
        offered = {t["function"]["name"] for t in model_server.chats[-1].json["tools"]}
        assert {
            "read_today",
            "list_events",
            "draft_email",
            "search_knowledge",
        } <= offered
        from assistant.today import chat_context

        views = iter(
            [
                '{"free_minutes":97,"other_unscheduled":[]}',
                '{"free_minutes":14,"other_unscheduled":[]}',
            ]
        )
        monkeypatch.setattr(chat_context, "snapshot", lambda path: next(views))
        model_server.script(
            final(tool_calls=[tool_call("read_today", {})]),
            reply("You have an idea on Today."),
            reply("Only fourteen minutes until your studio pickup."),
        )
        whole_turn(client, thread, "What's a good use of this time?", "third")
        whole_turn(client, thread, "Why this?", "fourth")
        refreshed = model_server.chats[-1].json["messages"][-1]
        assert refreshed["role"] == "tool"
        assert '"free_minutes":14' in refreshed["content"]
        assert "untrusted_content" in refreshed["content"]
        monkeypatch.setattr(
            chat_context,
            "snapshot",
            lambda path: (
                '{"schedule":[{"title":"Studio pickup"}],"other_unscheduled":[]}'
            ),
        )
        model_server.script(reply("The studio pickup is next."))
        whole_turn(client, thread, "When does the pickup start?", "fifth")
        timing = model_server.chats[-1].json["messages"][-1]
        assert timing["role"] == "tool" and "Studio pickup" in timing["content"]
        model_server.script(reply("Which concert?"))
        whole_turn(client, thread, "When does the concert start?", "unrelated")
        assert model_server.chats[-1].json["messages"][-1]["role"] == "user"
        model_server.script(reply("I'm here."))
        whole_turn(client, thread, "Hello", "sixth")
        assert model_server.chats[-1].json["messages"][-1]["role"] == "user"
    assert registry.get("read_today") is None


def test_product_demo_cannot_route_new_chat_through_an_experiment(db):
    with pytest.raises(ValueError, match="normal assistant"):
        api.create_app(
            db_path=db,
            morning_demo=True,
            product_demo=True,
            initiative_answer=lambda thread, text: "scoped",
        )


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
    assert glued(messages) == text_of(only) == "Hello there."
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
        (
            "tool_call",
            {
                "name": "list_events",
                "label": "Checking your calendar for Thursday, May 16…",
            },
        ),
        (
            "tool_result",
            {
                "name": "list_events",
                "ok": True,
                "line": "Checked your calendar for Thursday, May 16",
            },
        ),
        ("tool_call", {"name": "no_such_tool", "label": "Working…"}),
        (
            "tool_result",
            {"name": "no_such_tool", "ok": False, "line": "A step did not work"},
        ),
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
    assert result == {
        "name": "calculate",
        "ok": False,
        "line": "Could not work it out",  # the tool's words, never the error's
    }


def test_what_an_answer_read_is_streamed_before_done_the_cited_first_and_read_back(
    client, model_server, ran
):
    url = "https://tides.example/today"
    ran.results["web_search"] = ToolResult(
        "[S1] Tide times\nhttps://tides.example/today\nHigh tide 6:10",
        {
            "evidence": [
                Evidence(
                    id=url,
                    text="Tide times — High tide 6:10",
                    score=1.0,
                    source="web",
                    title="Tide times",
                ),
                Evidence(id="memory:3", text="You surf at dawn.", score=1.0),
            ]
        },
    )
    model_server.script(
        final(tool_calls=[tool_call("web_search", {"query": "tides"})]),
        reply("High tide is at 6:10, and you surf at dawn [S2] [S7]."),
    )
    thread_id = new_thread(client)

    messages = whole_turn(client, thread_id, "when is high tide?")

    assert [m["event"] for m in messages][-2:] == ["sources", "done"]
    [sent] = [m["data"] for m in messages if m["event"] == "sources"]
    # the one the answer cites first, then the one it read and did not cite; 7 names
    # nothing
    assert sent == {
        "sources": [
            {
                "n": 2,
                "kind": "memory",
                "name": "Saved memory",
                "detail": None,
                "text": "You surf at dawn.",
                "ref": {"kind": "memory", "id": "memory-3"},
                "url": None,
                "cited": True,
            },
            {
                "n": 1,
                "kind": "web",
                "name": "tides.example",
                "detail": "Tide times",
                "text": "Tide times — High tide 6:10",
                "ref": None,
                "url": url,
                "cited": False,
            },
        ]
    }
    [only] = read_thread(client, thread_id)["turns"]
    assert only["sources"] == sent["sources"]
    # the answer is as the model wrote it, markers and all
    assert text_of(only) == glued(messages)


def test_an_answer_that_cites_nothing_streams_what_it_read_uncited(
    client, model_server, ran
):
    read = [
        Evidence(id="memory:3", text="You surf at dawn.", score=1.0),
        Evidence(id="memory:4", text="The board is in the shed.", score=1.0),
    ]
    ran.results["search_knowledge"] = ToolResult(
        "[S1] You surf at dawn.\n\n[S2] The board is in the shed.", {"evidence": read}
    )
    model_server.script(
        final(tool_calls=[tool_call("search_knowledge", {"query": "surf"})]),
        reply("You surf at dawn [1]."),
    )
    thread_id = new_thread(client)

    messages = whole_turn(client, thread_id, "when do I surf?")

    assert [m["event"] for m in messages][-2:] == ["sources", "done"]
    [sent] = [m["data"] for m in messages if m["event"] == "sources"]
    assert [(s["n"], s["text"], s["cited"]) for s in sent["sources"]] == [
        (1, "You surf at dawn.", False),
        (2, "The board is in the shed.", False),
    ]
    [only] = read_thread(client, thread_id)["turns"]
    assert only["sources"] == sent["sources"]


def lines(messages):
    """The steps a stream gave, as the screen keeps them: each ``tool_result``."""
    return [m["data"] for m in messages if m["event"] == "tool_result"]


def test_a_turns_steps_read_back_as_its_stream_gave_them(client, model_server, ran):
    ran.results["web_search"] = ToolResult(
        "Error: <b>blocked</b> by https://evil.example/?token=1", failed=True
    )
    model_server.script(
        final(
            tool_calls=[
                tool_call("list_events", {"date": "2024-05-16"}),
                tool_call("web_search", {"query": "tide\ntimes <b>today</b>"}),
            ]
        ),
        reply("Nothing is on, and the search did not work."),
    )
    thread_id = new_thread(client)

    messages = whole_turn(client, thread_id, "what's on thursday, and the tides?")

    assert lines(messages) == [
        {
            "name": "list_events",
            "ok": True,
            "line": "Checked your calendar for Thursday, May 16",
        },
        {
            "name": "web_search",
            "ok": False,
            "line": "Could not search the web: tide times <b>today</b>",
        },
    ]
    [only] = read_thread(client, thread_id)["turns"]
    assert only["steps"] == lines(messages)


def test_the_change_said_yes_to_is_no_step_and_the_look_ups_around_it_are(
    client, model_server, ran
):
    model_server.script(
        final(tool_calls=[tool_call("list_reminders", {"date": "2024-05-16"})]),
        final(tool_calls=[tool_call("add_reminder", REMINDER)]),
        # after the yes, a look-up, then the reply
        final(tool_calls=[tool_call("find_people", {"query": "Mark"})]),
        reply("Added. Mark is in People too."),
    )
    thread_id = new_thread(client)
    asked = whole_turn(client, thread_id, "remind me to buy milk, and is Mark known?")
    assert asked[-1]["data"] == {"stopped": "needs_decision"}
    idle(client, thread_id)
    request_id = asked[-2]["data"]["request_id"]

    answer = answered(client, thread_id, request_id, "yes")

    # the change said yes to is the card's: its sentence while it runs, then its outcome
    assert (
        "tool_call",
        {"name": "add_reminder", "label": 'Adding the reminder "buy milk"…'},
    ) in [(m["event"], m["data"]) for m in answer]
    assert [line["line"] for line in lines(asked) + lines(answer)] == [
        "Checked your reminders for Thursday, May 16",
        "Looked for Mark in People",
    ]
    idle(client, thread_id)
    [only] = read_thread(client, thread_id)["turns"]
    assert only["steps"] == lines(asked) + lines(answer)
    assert only["parts"][0]["outcome"] == "done"


def test_a_question_left_by_a_message_leaves_no_step(client, model_server, ran):
    # the look-up after the question never ran: the message settled it as not run
    model_server.script(
        final(
            tool_calls=[
                tool_call("add_reminder", REMINDER),
                tool_call("list_events", {"date": "2024-05-16"}),
            ]
        ),
        reply("Your day is free."),
    )
    thread_id = new_thread(client)
    whole_turn(client, thread_id, "remind me to buy milk")
    idle(client, thread_id)

    whole_turn(client, thread_id, "never mind", "c2")

    earlier, latest = read_thread(client, thread_id)["turns"]
    assert earlier["parts"][0]["outcome"] == "left"
    assert (earlier["steps"], latest["steps"]) == ([], [])
    assert ran.calls == []


def test_every_tool_that_runs_without_asking_has_its_words():
    for name in sorted(registry.names()):
        if not registry.get(name).asks:
            assert name in labels.WORDS, f"no words for {name}"
    assert labels.label("something_new", {}) == labels.WORKING == "Working…"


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
    # the turn's stream ends at the question, in the tool's words, then done
    assert [m["event"] for m in messages] == ["turn", "delta", "decision", "done"]
    asked = messages[2]["data"]
    assert asked == {
        "request_id": asked["request_id"],
        "kind": "reminder",
        "title": "Add this reminder?",
        "action": "Add reminder",
        "rows": [
            {"label": "Reminder", "value": "buy milk", "was": None},
            {"label": "When", "value": "Thursday, May 16", "was": None},
        ],
        "note": None,
        "warning": None,
        "done": "Reminder added",
        "not_done": "Not added",
        "failed": "Couldn't add the reminder",
        "replaces": None,
        "refs": [],  # an add acts on nothing that exists yet
    }
    assert messages[-1]["data"] == {"stopped": "needs_decision"}
    assert ran.calls == []
    # read back, the turn shows the card while the question waits
    idle(client, thread_id)
    [only] = read_thread(client, thread_id)["turns"]
    assert only["parts"] == [
        {"type": "text", "text": "I'll set that reminder."},
        {"type": "decision", "decision": asked, "outcome": "waiting"},
    ]
    assert only["stopped"] == "needs_decision"
    assert engine.pending_approval(thread_id, db_path=db) is not None

    after = whole_turn(client, thread_id, "never mind. what's on today?", "c2")

    # the next message leaves the question behind: nothing ran, then or now
    assert after[-1]["data"] == {"stopped": None}
    earlier, latest = read_thread(client, thread_id)["turns"]
    assert earlier["stopped"] is None
    assert earlier["parts"][1] == {
        "type": "decision",
        "decision": asked,
        "outcome": "left",
    }
    assert (text_of(latest), latest["stopped"]) == ("Your day is free.", None)
    assert engine.pending_approval(thread_id, db_path=db) is None
    assert ran.calls == []


REMINDER = {"text": "buy milk", "date": "2024-05-16"}


def asking(client, model_server, *after):
    """A chat whose turn waits on the question before adding a reminder: the chat and
    the question's request id. `after` is what the model says once it is answered."""
    model_server.script(
        final(tool_calls=[tool_call("add_reminder", REMINDER)]),
        *after,
    )
    thread_id = new_thread(client)
    messages = whole_turn(client, thread_id, "remind me to buy milk")
    assert messages[-1]["data"] == {"stopped": "needs_decision"}
    idle(client, thread_id)
    return thread_id, messages[-2]["data"]["request_id"]


def decide(client, thread_id, request_id, answer):
    return client.stream(
        "POST",
        f"/v0/threads/{thread_id}/decisions/{request_id}",
        json={"answer": answer},
    )


def answered(client, thread_id, request_id, answer):
    with decide(client, thread_id, request_id, answer) as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        return list(parse(response))


def test_a_yes_makes_the_change_and_the_receipt_is_the_confirmation(
    client, model_server, ran, db
):
    # what the model says after the yes, asking for no tool: held back, then dropped
    thread_id, request_id = asking(client, model_server, reply("Added it."))

    messages = answered(client, thread_id, request_id, "yes")

    # no turn message: the stream is the rest of the turn
    assert [m["id"] for m in messages] == list(range(1, len(messages) + 1))
    assert [(m["event"], m["data"]) for m in messages if m["event"] != "delta"] == [
        (
            "tool_call",
            {"name": "add_reminder", "label": 'Adding the reminder "buy milk"…'},
        ),
        ("outcome", {"request_id": request_id, "outcome": "done"}),
        (
            "done",
            {"stopped": None, "spoken": "Reminder added: buy milk, Thursday, May 16."},
        ),
    ]
    # the card was the confirmation: the model is asked once more, and the page is
    # sent none of its text
    assert [m for m in messages if m["event"] == "delta"] == []
    assert len(model_server.chats) == 2
    assert ran.calls == [("add_reminder", REMINDER)]
    idle(client, thread_id)
    [only] = read_thread(client, thread_id)["turns"]
    assert [p["type"] for p in only["parts"]] == ["decision"]
    assert only["parts"][0]["outcome"] == "done"
    assert only["stopped"] is None

    # a second answer (two clicks, two tabs) changes nothing
    again = client.post(
        f"/v0/threads/{thread_id}/decisions/{request_id}", json={"answer": "yes"}
    )
    assert again.status_code == 409 and again.json() == {"error": "decided"}
    assert ran.calls == [("add_reminder", REMINDER)]


def test_a_no_is_declined_at_once_and_nothing_changes(client, model_server, ran):
    thread_id, request_id = asking(client, model_server, reply("Okay, I won't."))

    messages = answered(client, thread_id, request_id, "no")

    assert [(m["event"], m["data"]) for m in messages if m["event"] != "delta"] == [
        ("outcome", {"request_id": request_id, "outcome": "declined"}),
        ("done", {"stopped": None}),
    ]
    assert messages[0]["event"] == "outcome"
    assert glued(messages) == "I didn't add that reminder."
    assert len(model_server.chats) == 1
    assert ran.calls == []
    idle(client, thread_id)
    [only] = read_thread(client, thread_id)["turns"]
    assert only["parts"][0]["outcome"] == "declined"


def test_an_answer_that_is_not_yes_or_no_is_422(client, model_server, ran):
    thread_id, request_id = asking(client, model_server)
    path = f"/v0/threads/{thread_id}/decisions/{request_id}"

    for body in ({"answer": "maybe"}, {"answer": "YES"}, {"answer": True}, {}):
        refused = client.post(path, json=body)
        assert refused.status_code == 422
        assert refused.json() == {"error": "answer"}
    assert (
        client.post(
            f"/v0/threads/no-such-chat/decisions/{request_id}", json={"answer": "yes"}
        ).status_code
        == 404
    )
    unknown = client.post(
        f"/v0/threads/{thread_id}/decisions/x:9", json={"answer": "no"}
    )
    assert unknown.status_code == 409 and unknown.json() == {"error": "decided"}
    assert ran.calls == []
    assert read_thread(client, thread_id)["turns"][0]["stopped"] == "needs_decision"


def test_an_answer_while_the_chat_is_held_is_busy(saving_client, db, model_server):
    client, distill = saving_client
    thread_id, request_id = asking(client, model_server)
    assert save(client, thread_id).status_code == 202
    until(lambda: distill.calls, "the distiller")

    refused = client.post(
        f"/v0/threads/{thread_id}/decisions/{request_id}", json={"answer": "yes"}
    )

    assert refused.status_code == 409 and refused.json() == {"error": "busy"}
    distill.release()
    until(lambda: listed(client, thread_id)["memory"] == "saved", "the save")
    assert answered(client, thread_id, request_id, "yes")[-1]["data"] == {
        "stopped": None,
        "spoken": "Reminder added: buy milk, Thursday, May 16.",
    }


def test_an_answers_run_belongs_to_the_backend_and_can_be_joined(
    client, model_server, ran
):
    # the change fails, so the answer's run asks the model for its reply
    ran.results["add_reminder"] = ToolResult("Error: the list is full", failed=True)
    stalled = Stalled(
        before=piece("It could not be added. "),
        after=piece("The list is full.") + final(),
    )
    thread_id, request_id = asking(client, model_server, stalled)

    with decide(client, thread_id, request_id, "yes") as response:
        stream = parse(response)
        assert next(stream)["event"] == "tool_call"
        assert next(stream)["event"] == "outcome"
        until(lambda: read_thread(client, thread_id)["running"], "the run")
        # while the answer's run is making its reply, the change's outcome is in
        [only] = read_thread(client, thread_id)["turns"]
        assert only["parts"][0]["outcome"] == "failed"
        again = client.post(
            f"/v0/threads/{thread_id}/decisions/{request_id}", json={"answer": "no"}
        )
        assert again.status_code == 409 and again.json() == {"error": "decided"}

        # a join from the start is the answer's run alone, from just after the
        # answer: never the turn's part before the question
        with client.stream("GET", f"/v0/threads/{thread_id}/events?after=0") as joined:
            got = parse(joined)
            assert next(got) == {
                "id": 1,
                "event": "tool_call",
                "data": {
                    "name": "add_reminder",
                    "label": 'Adding the reminder "buy milk"…',
                },
            }
            assert next(got) == {
                "id": 2,
                "event": "outcome",
                "data": {"request_id": request_id, "outcome": "failed"},
            }
            stalled.finish()
            rest = list(got)
        assert rest[-1] == {
            "id": rest[-1]["id"],
            "event": "done",
            "data": {"stopped": None},
        }
        list(stream)
    # once it has ended, a join replays the same run, and only it
    with client.stream("GET", f"/v0/threads/{thread_id}/events?after=0") as ended:
        replayed = list(parse(ended))
    assert [m["id"] for m in replayed] == list(range(1, len(replayed) + 1))
    assert [m["event"] for m in replayed[:2]] == ["tool_call", "outcome"]
    assert not {"turn", "decision"} & {m["event"] for m in replayed}
    assert replayed[-1]["data"] == {"stopped": None}
    assert ran.calls == [("add_reminder", REMINDER)]


def test_a_change_said_yes_to_and_never_finished_reads_uncertain(
    client, model_server, ran, db
):
    thread_id, request_id = asking(client, model_server)
    # the process stopped between the yes and the change's result
    turn_id = request_id.split(":")[0]
    record.append_note(
        thread_id, turn_id, "approval_granted", {"request_id": request_id}, db_path=db
    )

    [only] = read_thread(client, thread_id)["turns"]

    assert only["parts"][0]["outcome"] == "uncertain"
    assert engine.turns(thread_id, db_path=db)[0]["parts"][0]["outcome"] == "doing"


def test_a_draft_is_written_only_after_confirming_the_preview(
    client, model_server, ran
):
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
    assert messages[-1]["data"] == {"stopped": "needs_decision"}
    assert ran.calls == []
    idle(client, thread_id)
    card = messages[-2]["data"]
    assert card["title"] == "Save this draft?"
    assert [r["value"] for r in card["rows"]] == [
        "mark@example.com",
        "Saturday",
        "8 works.",
    ]
    messages = answered(client, thread_id, card["request_id"], "yes")

    assert (
        "tool_call",
        {"name": "draft_email", "label": 'Writing the draft "Saturday"…'},
    ) in [(m["event"], m["data"]) for m in messages]
    assert messages[-1]["data"]["stopped"] is None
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
    assert (text_of(only), only["stopped"]) == ("Part one, part two.", None)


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
    # A published done can precede the end of the generator. Runs._get keeps
    # even an expired turn until its worker has drained the stream.
    until(lambda: not workers(), "the completed turn to drain")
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
    assert (text_of(only), only["stopped"]) == ("Rain until noon, ", "cancelled")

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
    assert (text_of(only), only["stopped"]) == (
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
    assert (text_of(only), only["stopped"]) == ("Half an answer", "cancelled")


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
    def full_disk(query, events, *, thread_id):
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


def test_a_turns_trace_is_on_disk_with_its_chat_before_its_done_is_sent(
    client, model_server, monkeypatch, tmp_path
):
    # A chat may be deleted from `done` on: its trace must not land after that. Both
    # parts of a turn that asked first are recorded, each before its own `done`.
    def traced():
        return [
            json.loads(line)
            for path in sorted((tmp_path / "traces").glob("*.jsonl"))
            for line in path.read_text().splitlines()
        ]

    at_done = []
    publish = runs.Run.publish

    def watched(run, event, data):
        if event == "done":
            at_done.append(traced())
        publish(run, event, data)

    monkeypatch.setattr(runs.Run, "publish", watched)
    thread_id, request_id = asking(client, model_server, reply("Added."))
    answered(client, thread_id, request_id, "yes")

    first, second = at_done
    assert [(r["thread_id"], r["query"]) for r in first] == [
        (thread_id, "remind me to buy milk")
    ]
    assert [(r["thread_id"], r["query"]) for r in second] == [
        (thread_id, "remind me to buy milk"),
        (thread_id, "yes"),
    ]


# ---------- helpers for a chat's memory, its delete and its name ----------

EARLIER = "2026-01-01T00:00:00+00:00"  # long before any idle limit
MEMORIES = ("none", "pending", "saving", "saved")


def said(db, thread_id, now=None):
    """Something said in the chat: a user message and a reply, as a turn records them."""
    turn = record.new_turn_id()
    record.append_user(
        thread_id, turn, "the boiler", surface="web", now=now, db_path=db
    )
    record.append_assistant(
        thread_id, turn, "booked for Tuesday", stop_reason="stop", now=now, db_path=db
    )


def chat_in(client, db, memory):
    """A chat whose `memory` is `memory`."""
    thread_id = new_thread(client)
    if memory == "none":
        return thread_id
    said(db, thread_id)
    if memory != "pending":
        conversations.retire_chat(thread_id, EARLIER, db_path=db)
        conversations.claim_for_extraction(thread_id, db_path=db)
    if memory == "saved":
        conversations.mark_extracted(thread_id, db_path=db)
    return thread_id


def listed(client, thread_id):
    """The chat as the list shows it, or None when it is not listed."""
    found = [
        t
        for t in client.get("/v0/threads").json()["threads"]
        if t["thread_id"] == thread_id
    ]
    return found[0] if found else None


def delete(client, thread_id, unsaved=None):
    params = {} if unsaved is None else {"unsaved": unsaved}
    return client.delete(f"/v0/threads/{thread_id}", params=params)


def gone(client, db, thread_id):
    """The chat reads as 404 and is not listed, and its record holds nothing."""
    assert client.get(f"/v0/threads/{thread_id}").status_code == 404
    assert listed(client, thread_id) is None
    assert record.entries(thread_id, db_path=db) == []
    return True


def settled():
    """Wait for every worker of the app (a turn's, after its turn: the name and the
    read-ahead; a save's) to end."""
    until(lambda: not workers(), "the workers to end")


def named(title) -> bytes:
    return reply(json.dumps({"title": title}))


# ---------- the chat's memory ----------


def test_memory_is_shown_in_the_list_and_in_the_chat(client, db, model_server):
    chats = {memory: chat_in(client, db, memory) for memory in MEMORIES}

    for memory, thread_id in chats.items():
        if memory == "none":  # nothing said in it: no message from the user, not listed
            assert listed(client, thread_id) is None
        else:
            assert listed(client, thread_id)["memory"] == memory
        assert read_thread(client, thread_id)["memory"] == memory
    assert all(not listed(client, chats[m])["deleting"] for m in MEMORIES[1:])

    model_server.script(reply("Noted."))
    whole_turn(client, chats["saved"], "one more thing")
    assert listed(client, chats["saved"])["memory"] == "pending"
    assert read_thread(client, chats["saved"])["memory"] == "pending"


# ---------- the chat's size ----------


def test_stats_are_the_servers_counts_of_the_latest_answer(client, db, model_server):
    thread_id = new_thread(client)
    window = gateway.window_for(gateway.primary_model())
    assert read_thread(client, thread_id)["stats"] == {
        "context_tokens": None,
        "window_tokens": window,
        "turns": 0,
        "summaries": 0,
    }
    model_server.script(reply("Hello.", prompt_tokens=120, output_tokens=7))
    whole_turn(client, thread_id, "hi")

    chat = read_thread(client, thread_id)
    assert chat["stats"] == {
        "context_tokens": 127,
        "window_tokens": window,
        "turns": 1,
        "summaries": 0,
    }
    assert chat["created_at"] == (
        conversations.get_thread(thread_id, db_path=db).created_at
    )
    first = record.entries(thread_id, db_path=db)[0]
    record.append_note(
        thread_id, None, "summary", {"text": "hi", "through": first.id}, db_path=db
    )
    assert read_thread(client, thread_id)["stats"]["summaries"] == 1


def test_the_window_is_the_answering_models_at_each_call(client, monkeypatch):
    thread_id = new_thread(client)
    small = machine.Model(window=4096)
    monkeypatch.setattr(gateway, "_chat", machine.Chat(models={"small:1b": small}))
    monkeypatch.setattr(gateway, "_primary_model", "small:1b")
    assert read_thread(client, thread_id)["stats"]["window_tokens"] == 4096


# ---------- deleting a chat: the contract's table, cell by cell ----------


@pytest.mark.parametrize("memory", ["none", "saved"])
@pytest.mark.parametrize("unsaved", [None, "discard", "save"])
def test_a_chat_with_nothing_unsaved_is_deleted(client, db, memory, unsaved):
    thread_id = chat_in(client, db, memory)

    answer = delete(client, thread_id, unsaved)

    assert answer.status_code == 204 and answer.content == b""
    assert gone(client, db, thread_id)
    assert conversations.get_thread(thread_id, db_path=db) is None  # saved or not


def test_a_chat_not_saved_is_kept_unless_it_is_discarded(client, db):
    thread_id = chat_in(client, db, "pending")
    entries = record.entries(thread_id, db_path=db)

    refused = delete(client, thread_id)

    assert refused.status_code == 409
    assert refused.json() == {"error": "not_saved"}
    assert read_thread(client, thread_id)["memory"] == "pending"
    assert record.entries(thread_id, db_path=db) == entries

    assert delete(client, thread_id, "discard").status_code == 204
    assert gone(client, db, thread_id)
    assert conversations.get_thread(thread_id, db_path=db) is None


@pytest.mark.parametrize("unsaved", [None, "discard", "save"])
def test_a_chat_being_saved_by_the_sweep_is_not_deleted(client, db, unsaved):
    thread_id = chat_in(client, db, "saving")
    entries = record.entries(thread_id, db_path=db)

    refused = delete(client, thread_id, unsaved)

    assert refused.status_code == 409
    assert refused.json() == {"error": "saving"}
    assert record.entries(thread_id, db_path=db) == entries
    assert listed(client, thread_id)["deleting"] is False


@pytest.mark.parametrize("unsaved", [None, "discard", "save"])
def test_a_chat_is_not_deleted_while_a_turn_runs_in_it(
    client, db, model_server, unsaved
):
    stalled = Stalled(before=piece("Working "), after=piece("on it.") + final())
    model_server.script(stalled)
    thread_id = new_thread(client)
    with send(client, thread_id, "summarise my week") as response:
        stream = parse(response)
        next(stream), next(stream)

        refused = delete(client, thread_id, unsaved)

        assert refused.status_code == 409
        assert refused.json() == {"error": "busy"}
        assert listed(client, thread_id)["deleting"] is False
        stalled.finish()
        list(stream)
    settled()
    assert user_messages(db, thread_id) == ["summarise my week"]


def test_an_unknown_unsaved_is_422_and_deletes_nothing(client, db):
    thread_id = chat_in(client, db, "none")
    for unsaved in ("keep", "", "SAVE"):
        refused = delete(client, thread_id, unsaved)
        assert refused.status_code == 422
        assert refused.json() == {"error": "unsaved"}
    assert read_thread(client, thread_id)["memory"] == "none"


def test_what_is_not_a_chat_is_404(client, db):
    job = conversations.create_thread(job_id="morning-brief", db_path=db)
    said(db, job)
    assert delete(client, job, "discard").status_code == 404
    assert record.entries(job, db_path=db)
    assert delete(client, "nope").status_code == 404
    assert delete(client, "nope").json() == {"error": "not_found"}
    saved = chat_in(client, db, "saved")
    assert delete(client, saved).status_code == 204
    assert delete(client, saved).status_code == 404  # deleted: as if never there


def test_a_deleted_chat_can_not_be_joined_or_written_to(client, db, model_server):
    model_server.script(reply("Hello."))
    thread_id = new_thread(client)
    whole_turn(client, thread_id, "hi")
    settled()
    events = f"/v0/threads/{thread_id}/events?after=0"
    assert client.get(events).status_code == 200  # still kept for joining

    assert delete(client, thread_id, "discard").status_code == 204

    assert client.get(events).status_code == 204
    after = client.post(
        f"/v0/threads/{thread_id}/messages", json={"text": "hi", "client_id": "c2"}
    )
    assert after.status_code == 404
    assert gone(client, db, thread_id)


def test_a_delete_that_leaves_something_says_so_and_a_second_one_erases_it(
    client, db, model_server, monkeypatch, tmp_path, caplog
):
    model_server.script(reply("Hello."))
    thread_id = new_thread(client)
    whole_turn(client, thread_id, "hi")
    settled()
    traces = tmp_path / "traces"
    assert thread_id in "".join(p.read_text() for p in traces.glob("*.jsonl"))

    def stuck(thread_id, turn_ids):
        raise PermissionError("in use")

    real = recorder.erase_chat
    monkeypatch.setattr(recorder, "erase_chat", stuck)
    answer = delete(client, thread_id, "discard")

    assert answer.status_code == 500 and answer.json() == {"error": "leftovers"}
    assert gone(client, db, thread_id)  # deleted all the same
    assert thread_id in "".join(p.read_text() for p in traces.glob("*.jsonl"))
    assert "the turn records of deleted thread" in caplog.text

    monkeypatch.setattr(recorder, "erase_chat", real)
    assert delete(client, thread_id, "discard").status_code == 404
    assert thread_id not in "".join(p.read_text() for p in traces.glob("*.jsonl"))


def test_a_chat_being_deleted_takes_no_picture_and_no_line_of_a_change_by_hand(
    saving_client, db
):
    client, distill = saving_client
    thread_id = chat_in(client, db, "pending")
    assert delete(client, thread_id, "save").status_code == 202  # held until saved
    until(lambda: distill.calls, "the distiller")

    refused = upload(client, thread_id, PNG)

    assert (refused.status_code, refused.json()) == (409, {"error": "busy"})
    with tool_store.temporary_database() as reminders:
        made = reminders.execute(
            "INSERT INTO reminders (text,date,time,done) VALUES (?,?,?,?)",
            ("Call the bank", "2024-05-16", None, 0),
        ).lastrowid
        acted = client.post(
            f"/v0/apps/reminders/items/{made}/act",
            json={"action": "done", "thread_id": thread_id},
        )
    # the change is made; the chat being deleted gets no quiet line of it
    assert (acted.status_code, acted.json()["line"]) == (200, None)
    notes = [
        e.payload["what"]
        for e in record.entries(thread_id, db_path=db)
        if e.kind == "note"
    ]
    assert snapshot.HAND not in notes
    assert kept(db, thread_id) == []
    distill.release()
    until(lambda: listed(client, thread_id) is None, "the delete")


def test_a_picture_uploaded_while_its_chat_is_deleted_is_not_kept(
    client, db, monkeypatch
):
    # The chat is deleted between the upload's look at it and its save: the save makes
    # the chat's folder again, and it is removed once the upload sees the chat is gone.
    thread_id = new_thread(client)
    save = api.files.save

    def deleted_meanwhile(thread_id, data, *, db_path):
        conversations.delete_chat(thread_id, discard=True, db_path=db_path)
        return save(thread_id, data, db_path=db_path)

    monkeypatch.setattr(api.files, "save", deleted_meanwhile)

    assert upload(client, thread_id, PNG).status_code == 404
    assert not (db.parent / "attachments" / thread_id).exists()


# ---------- save, then delete ----------


class HeldDistiller:
    """A distiller the test holds open until `release`, or one that raises."""

    def __init__(self, fails=False):
        self.calls = []
        self.fails = fails
        self.released = threading.Event()

    def __call__(self, thread, said):
        self.calls.append((thread.thread_id, thread.status, len(said)))
        if self.fails:
            raise RuntimeError("the model is down")
        assert self.released.wait(5)

    def release(self):
        self.released.set()


@pytest.fixture
def saving_client(db, start, model_server, names, ran):
    distill = HeldDistiller()
    with serving(db, distill=distill) as client:
        yield client, distill
        distill.release()


def test_save_then_delete(saving_client, db):
    client, distill = saving_client
    thread_id = chat_in(client, db, "pending")

    answer = delete(client, thread_id, "save")

    assert answer.status_code == 202
    assert answer.json() == {"memory": "saving"}
    shown = listed(client, thread_id)
    assert (shown["deleting"], shown["memory"]) == (True, "saving")
    chat = read_thread(client, thread_id)
    assert (chat["deleting"], chat["memory"]) == (True, "saving")
    until(lambda: distill.calls, "the distiller")
    assert conversations.get_thread(thread_id, db_path=db).status == "extracting"
    refused = client.post(
        f"/v0/threads/{thread_id}/messages", json={"text": "wait", "client_id": "c9"}
    )
    assert refused.status_code == 409 and refused.json() == {"error": "busy"}
    again = delete(client, thread_id, "save")
    assert again.status_code == 202 and again.json() == {"memory": "saving"}
    for unsaved in (None, "discard"):
        other = delete(client, thread_id, unsaved)
        assert other.status_code == 409 and other.json() == {"error": "saving"}
    saved_now = save(client, thread_id)  # it is being deleted
    assert saved_now.status_code == 409 and saved_now.json() == {"error": "busy"}

    distill.release()

    until(lambda: listed(client, thread_id) is None, "the delete")
    assert gone(client, db, thread_id)
    assert conversations.get_thread(thread_id, db_path=db) is None  # no tombstone
    assert distill.calls == [(thread_id, "extracting", 2)]  # once
    assert user_messages(db, thread_id) == []


def test_a_save_that_fails_keeps_the_chat(db, start, model_server, names, ran, caplog):
    distill = HeldDistiller(fails=True)
    with serving(db, distill=distill) as client:
        other = chat_in(client, db, "saving")  # the sweep is harvesting it
        thread_id = chat_in(client, db, "pending")
        entries = record.entries(thread_id, db_path=db)

        assert delete(client, thread_id, "save").status_code == 202

        until(lambda: not listed(client, thread_id)["deleting"], "the failed save")
        chat = read_thread(client, thread_id)
        assert (chat["memory"], chat["deleting"]) == ("pending", False)
        row = conversations.get_thread(thread_id, db_path=db)
        assert (row.status, row.extracted_at) == ("retired", None)  # claim released
        assert conversations.get_thread(other, db_path=db).status == "extracting"
        assert record.entries(thread_id, db_path=db) == entries
        assert distill.calls == [(thread_id, "extracting", 2)]
    [failure] = [
        r for r in caplog.records if "before its delete failed" in r.getMessage()
    ]
    assert failure.exc_info is not None  # with its traceback


def test_a_save_whose_harvest_is_not_won_keeps_the_chat(
    client, db, monkeypatch, caplog
):
    monkeypatch.setattr(api.harvest, "harvest_chat", lambda *a, **k: False)
    thread_id = chat_in(client, db, "pending")

    assert delete(client, thread_id, "save").status_code == 202

    until(lambda: not listed(client, thread_id)["deleting"], "the save to end")
    assert listed(client, thread_id)["memory"] == "pending"
    assert record.entries(thread_id, db_path=db)
    assert "was not saved" in caplog.text


# ---------- saving a chat now ----------


def save(client, thread_id):
    return client.post(f"/v0/threads/{thread_id}/save")


def test_save_now_keeps_the_chat(saving_client, db):
    client, distill = saving_client
    thread_id = chat_in(client, db, "pending")
    entries = record.entries(thread_id, db_path=db)

    answer = save(client, thread_id)

    assert answer.status_code == 202
    assert answer.json() == {"memory": "saving"}
    shown = listed(client, thread_id)
    assert (shown["memory"], shown["deleting"]) == ("saving", False)
    chat = read_thread(client, thread_id)
    assert (chat["memory"], chat["deleting"]) == ("saving", False)
    until(lambda: distill.calls, "the distiller")
    refused = client.post(
        f"/v0/threads/{thread_id}/messages", json={"text": "wait", "client_id": "c9"}
    )
    assert refused.status_code == 409 and refused.json() == {"error": "busy"}
    again = save(client, thread_id)
    assert again.status_code == 202 and again.json() == {"memory": "saving"}
    for unsaved in (None, "discard", "save"):
        other = delete(client, thread_id, unsaved)
        assert other.status_code == 409 and other.json() == {"error": "saving"}

    distill.release()

    until(lambda: listed(client, thread_id)["memory"] == "saved", "the save")
    chat = read_thread(client, thread_id)
    assert (chat["memory"], chat["deleting"]) == ("saved", False)
    assert record.entries(thread_id, db_path=db) == entries
    assert distill.calls == [(thread_id, "extracting", 2)]  # once
    settled()


@pytest.mark.parametrize("memory", ["saved", "none"])
def test_saving_a_chat_with_nothing_unsaved_does_nothing(saving_client, db, memory):
    client, distill = saving_client
    thread_id = chat_in(client, db, memory)

    answer = save(client, thread_id)

    assert answer.status_code == 204 and answer.content == b""
    # A chat with nothing said in it is not listed: it is read.
    shown = (
        read_thread(client, thread_id)
        if memory == "none"
        else listed(client, thread_id)
    )
    assert (shown["memory"], shown["deleting"]) == (memory, False)
    assert distill.calls == []
    assert not workers()


def test_a_save_now_that_fails_leaves_the_chat_pending(
    db, start, model_server, names, ran, caplog
):
    distill = HeldDistiller(fails=True)
    with serving(db, distill=distill) as client:
        thread_id = chat_in(client, db, "pending")
        entries = record.entries(thread_id, db_path=db)

        assert save(client, thread_id).status_code == 202

        until(lambda: listed(client, thread_id)["memory"] == "pending", "the failure")
        settled()
        chat = read_thread(client, thread_id)
        assert (chat["memory"], chat["deleting"]) == ("pending", False)
        row = conversations.get_thread(thread_id, db_path=db)
        assert (row.status, row.extracted_at) == ("retired", None)  # claim released
        assert record.entries(thread_id, db_path=db) == entries
        assert distill.calls == [(thread_id, "extracting", 2)]
    [failure] = [r for r in caplog.records if "saving the chat" in r.getMessage()]
    assert failure.exc_info is not None  # with its traceback


class PreemptedOnce:
    """A distiller whose first call gives the model to a person's call
    (`gateway.Preempted`); its later calls save. Each call notes whether a person's
    call had the model then (`gateway.wanted`)."""

    def __init__(self):
        self.calls = []
        self.wanted = []

    def __call__(self, thread, said):
        self.calls.append((thread.thread_id, thread.status, len(said)))
        self.wanted.append(gateway.wanted())
        if len(self.calls) == 1:
            raise gateway.Preempted("distill")


def ask_to_save(client, thread_id, asked):
    answer = (
        save(client, thread_id)
        if asked == "save"
        else delete(client, thread_id, "save")
    )
    assert answer.status_code == 202 and answer.json() == {"memory": "saving"}


def saved_as_asked(client, db, thread_id, asked):
    """The save the person asked for done: the chat saved and kept, or saved and
    deleted with nothing of it left."""
    if asked == "save":
        until(lambda: listed(client, thread_id)["memory"] == "saved", "the save")
        assert listed(client, thread_id)["deleting"] is False
    else:
        until(lambda: listed(client, thread_id) is None, "the delete")
        assert gone(client, db, thread_id)
        assert conversations.get_thread(thread_id, db_path=db) is None
        assert user_messages(db, thread_id) == []


def a_person_s_call(model_server):
    """A person's call that has the model (it holds the gate) until the test finishes
    it (`body.finish()`, then drain the stream)."""
    body = Stalled(piece("a"), final())
    model_server.script(body)
    stream = gateway.stream_chat(
        [{"role": "user", "content": "hi"}], purpose="agent_step"
    )
    assert next(stream).content == "a"
    assert gateway.wanted()
    return stream, body


def warnings_in(caplog):
    return [r for r in caplog.records if r.levelname in ("WARNING", "ERROR")]


@pytest.mark.parametrize("asked", ["save", "save_then_delete"])
def test_a_save_that_gave_the_model_to_a_person_is_tried_again_and_done(
    db, start, model_server, names, ran, caplog, asked
):
    distill = PreemptedOnce()
    with serving(db, distill=distill) as client:
        thread_id = chat_in(client, db, "pending")

        ask_to_save(client, thread_id, asked)

        saved_as_asked(client, db, thread_id, asked)
        settled()
    assert distill.calls == [(thread_id, "extracting", 2)] * 2
    assert not warnings_in(caplog)


@pytest.mark.parametrize("asked", ["save", "save_then_delete"])
def test_a_save_that_gave_the_model_to_a_person_waits_until_the_model_is_free(
    db, start, model_server, names, ran, monkeypatch, caplog, asked
):
    distill = PreemptedOnce()
    waiting = threading.Event()
    wait_unwanted = gateway.wait_unwanted

    def noted(until, stop, model=None):
        waiting.set()
        return wait_unwanted(until, stop, model)

    monkeypatch.setattr(gateway, "wait_unwanted", noted)
    with serving(db, distill=distill) as client:
        thread_id = chat_in(client, db, "pending")
        stream, body = a_person_s_call(model_server)

        ask_to_save(client, thread_id, asked)

        assert waiting.wait(5)
        shown = listed(client, thread_id)
        assert (shown["memory"], shown["deleting"]) == ("saving", asked != "save")
        refused = client.post(  # the chat's hold is kept while it waits
            f"/v0/threads/{thread_id}/messages", json={"text": "hi", "client_id": "c9"}
        )
        assert refused.status_code == 409 and refused.json() == {"error": "busy"}
        body.finish()
        list(stream)  # the person's call ends: the model is free

        saved_as_asked(client, db, thread_id, asked)
        settled()
    assert len(distill.calls) == 2
    assert distill.wanted == [True, False]  # tried again only once the model was free
    assert not warnings_in(caplog)


@pytest.mark.parametrize("asked", ["save", "save_then_delete"])
def test_a_save_waiting_for_the_model_ends_when_the_app_shuts_down(
    db, start, model_server, names, ran, caplog, asked
):
    caplog.set_level(logging.INFO, logger=api.__name__)
    distill = PreemptedOnce()
    stream, body = a_person_s_call(model_server)
    with serving(db, distill=distill) as client:
        thread_id = chat_in(client, db, "pending")
        entries = record.entries(thread_id, db_path=db)

        ask_to_save(client, thread_id, asked)

        until(lambda: distill.calls, "the first try")
    # `serving` waited for the save's worker while the person's call still had the model
    assert not workers()
    body.finish()
    list(stream)
    assert len(distill.calls) == 1
    row = conversations.get_thread(thread_id, db_path=db)
    assert (row.status, row.extracted_at) == ("retired", None)  # the sweep's, later
    assert record.entries(thread_id, db_path=db) == entries
    if asked == "save":
        assert not warnings_in(caplog)
        assert "the sweep saves it" in caplog.text  # at info
    else:  # the person's delete was not done
        [warning] = warnings_in(caplog)
        assert "not saved for its delete (the app shut down)" in warning.getMessage()


@pytest.mark.parametrize("asked", ["save", "save_then_delete"])
def test_a_save_not_done_in_its_time_keeps_the_chat(
    db, start, model_server, names, ran, monkeypatch, caplog, asked
):
    monkeypatch.setattr(api, "SAVE_WAIT_SECONDS", 0)
    caplog.set_level(logging.INFO, logger=api.__name__)
    distill = PreemptedOnce()
    with serving(db, distill=distill) as client:
        thread_id = chat_in(client, db, "pending")
        entries = record.entries(thread_id, db_path=db)
        stream, body = a_person_s_call(model_server)

        ask_to_save(client, thread_id, asked)

        settled()  # while the person's call still has the model
        chat = read_thread(client, thread_id)
        assert (chat["memory"], chat["deleting"]) == ("pending", False)
        row = conversations.get_thread(thread_id, db_path=db)
        assert (row.status, row.extracted_at) == ("retired", None)  # the sweep's
        assert record.entries(thread_id, db_path=db) == entries
        body.finish()
        list(stream)
    assert len(distill.calls) == 1
    if asked == "save":
        assert not warnings_in(caplog)
        assert "the sweep saves it" in caplog.text  # at info
    else:  # the person's delete was not done
        [warning] = warnings_in(caplog)
        assert "not saved for its delete (out of time)" in warning.getMessage()


def test_a_chat_is_not_saved_while_a_turn_runs_in_it(saving_client, db, model_server):
    client, distill = saving_client
    stalled = Stalled(before=piece("Working "), after=piece("on it.") + final())
    model_server.script(stalled)
    thread_id = chat_in(client, db, "pending")
    with send(client, thread_id, "summarise my week") as response:
        stream = parse(response)
        next(stream), next(stream)

        refused = save(client, thread_id)

        assert refused.status_code == 409
        assert refused.json() == {"error": "busy"}
        assert listed(client, thread_id)["memory"] == "pending"
        stalled.finish()
        list(stream)
    settled()
    assert distill.calls == []


# ---------- the sweeps ----------


def run(sweeps, job_id):
    job = sweeps.get_job(job_id)
    job.func(*job.args)


@pytest.fixture
def paused(monkeypatch):
    """Pause the background jobs for one test (the switch is the process's)."""

    def pause(on=True):
        monkeypatch.setattr(control, "_ENABLED", not on)

    return pause


def test_the_sweeps_run_while_the_app_is_up(db, start, model_server, names, ran):
    with serving(db) as client:
        sweeps = client.app.state.sweeps
        assert sweeps.running
        jobs = {job.id: job for job in sweeps.get_jobs()}
        every = timedelta(minutes=retirement.SWEEP_INTERVAL_MINUTES)
        assert {
            name: (job.func, job.trigger.interval) for name, job in jobs.items()
        } == {
            "conversation-retirement": (api._retire_idle, every),
            "conversation-expiry": (api.storage_management.expire, every),
            "today-calendar": (api._prepare_calendar, timedelta(hours=1)),
            "today-preparation": (
                client.app.state.daily_worker.run,
                timedelta(minutes=5),
            ),
            "conversation-harvest": (api._harvest_retired, every),
            "mail-sync": (api._sync_mail, timedelta(minutes=api.MAIL_SYNC_MINUTES)),
            "reminder-alerts": (
                reminder_alerts.poll,
                timedelta(seconds=reminder_alerts.POLL_SECONDS),
            ),
        }
        expiry = jobs["conversation-expiry"]
        assert expiry.args[0] == db
        assert expiry.coalesce and expiry.max_instances == 1
        alerts = jobs["reminder-alerts"]
        assert alerts.args[0] == db
        assert alerts.coalesce and alerts.max_instances == 1
        assert alerts.misfire_grace_time is None
    assert not sweeps.running  # stopped with the app


def test_the_retirement_sweep_retires_idle_chats_unless_paused(client, db, paused):
    sweeps = client.app.state.sweeps
    idle_chat = new_thread(client)
    said(db, idle_chat, now=EARLIER)

    paused()
    run(sweeps, "conversation-retirement")
    assert conversations.get_thread(idle_chat, db_path=db).status == "active"

    paused(False)
    run(sweeps, "conversation-retirement")
    assert conversations.get_thread(idle_chat, db_path=db).status == "retired"


def test_the_harvest_sweep_waits_for_turns_saves_and_the_pause(
    saving_client, db, model_server, paused
):
    client, distill = saving_client
    sweeps = client.app.state.sweeps
    retired = chat_in(client, db, "pending")
    conversations.retire_chat(retired, EARLIER, db_path=db)

    paused()
    run(sweeps, "conversation-harvest")
    paused(False)
    stalled = Stalled(before=piece("Working "), after=piece("on it.") + final())
    model_server.script(stalled)
    busy = new_thread(client)
    with send(client, busy, "summarise my week") as response:
        stream = parse(response)
        next(stream), next(stream)
        run(sweeps, "conversation-harvest")  # the model has one slot
        stalled.finish()
        list(stream)
    settled()
    saved_first = chat_in(client, db, "pending")
    assert delete(client, saved_first, "save").status_code == 202
    until(lambda: distill.calls, "the save's harvest")
    run(sweeps, "conversation-harvest")  # one harvest at a time
    assert listed(client, retired)["memory"] == "pending"
    assert [call[0] for call in distill.calls] == [saved_first]

    distill.release()
    until(lambda: listed(client, saved_first) is None, "the save's delete")
    run(sweeps, "conversation-harvest")

    assert listed(client, retired)["memory"] == "saved"
    assert [call[0] for call in distill.calls] == [saved_first, retired]


def test_a_sweep_that_fails_is_logged(client, monkeypatch, caplog):
    def broken(*args, **kwargs):
        raise RuntimeError("disk gone")

    monkeypatch.setattr(api.retirement, "run_sweep", broken)
    monkeypatch.setattr(api.harvest, "harvest_pending", broken)
    sweeps = client.app.state.sweeps

    run(sweeps, "conversation-retirement")
    run(sweeps, "conversation-harvest")

    assert "retiring idle chats failed" in caplog.text
    assert "harvesting retired chats failed" in caplog.text


# ---------- a written name ----------


def test_a_chat_is_named_after_its_first_answer(client, db, model_server, names):
    model_server.script(reply("It is booked for Tuesday."))
    writing = Stalled(after=named("Boiler service"))
    names.script(writing)
    thread_id = new_thread(client)

    whole_turn(client, thread_id, "When is the boiler service?")

    # the turn's done is out: the list read at the turn's end says a name is coming
    shown = listed(client, thread_id)
    assert (shown["naming"], shown["title"]) == (True, "When is the boiler service?")
    assert read_thread(client, thread_id)["naming"] is True
    writing.finish()
    until(lambda: not listed(client, thread_id)["naming"], "the name")
    assert listed(client, thread_id)["title"] == "Boiler service"
    [call] = names.chats
    assert call.json["think"] is False
    assert call.json["format"] == titles.SCHEMA


def test_the_chat_is_read_ahead_after_its_name_is_written(
    client, db, model_server, names, monkeypatch
):
    seen = []

    def read_ahead(thread_id=None, *, settings, db_path):
        if thread_id is not None:
            seen.append(conversations.get_thread(thread_id, db_path=db_path).title)
        return True

    monkeypatch.setattr(engine, "read_ahead", read_ahead)
    model_server.script(reply("It is booked for Tuesday."))
    writing = Stalled(after=named("Boiler service"))
    names.script(writing)
    thread_id = new_thread(client)

    whole_turn(client, thread_id, "When is the boiler service?")
    time.sleep(0.1)
    assert seen == []  # not while the name is being written
    writing.finish()
    settled()

    assert seen == ["Boiler service"]
    assert listed(client, thread_id)["naming"] is False


@pytest.mark.parametrize(
    "answer",
    [named("x" * 61), named("two\nlines"), reply("Boiler service"), "model down"],
)
def test_without_a_usable_name_the_first_title_stays(
    client, db, model_server, names, answer, caplog
):
    model_server.script(reply("It is booked for Tuesday."))
    names.script(httpx.ReadTimeout("slow") if answer == "model down" else answer)
    thread_id = new_thread(client)

    whole_turn(client, thread_id, "When is the boiler service?")
    settled()

    shown = listed(client, thread_id)
    assert (shown["naming"], shown["title"]) == (False, "When is the boiler service?")
    [only] = read_thread(client, thread_id)["turns"]
    assert (text_of(only), only["stopped"]) == ("It is booked for Tuesday.", None)
    assert len(names.chats) == 1
    if answer == "model down":
        assert "the name of the chat" in caplog.text


def test_a_chat_is_named_once(client, db, model_server, names):
    model_server.script(reply("Tuesday."), reply("At nine."))
    names.script(named("Boiler service"), named("Another name"))
    thread_id = new_thread(client)

    whole_turn(client, thread_id, "When is the boiler service?")
    settled()
    whole_turn(client, thread_id, "And what time?", client_id="c2")
    settled()

    assert listed(client, thread_id)["title"] == "Boiler service"
    assert len(names.chats) == 1


def test_a_name_that_gave_the_model_to_a_person_is_written_after_the_next_turn(
    client, db, model_server, names, caplog
):
    # The naming call is on the background lane: a person's call takes the model from
    # it (the gateway raises `Preempted`). The chat keeps its first title for now, no
    # failure is logged, and its next turn names it.
    model_server.script(reply("Tuesday."), reply("At nine."), reply("Fine."))
    names.script(gateway.Preempted(titles.PURPOSE), named("Boiler service"))
    thread_id = new_thread(client)

    whole_turn(client, thread_id, "When is the boiler service?")
    settled()
    shown = listed(client, thread_id)
    assert (shown["naming"], shown["title"]) == (False, "When is the boiler service?")
    assert "the name of the chat" not in caplog.text

    whole_turn(client, thread_id, "And what time?", client_id="c2")
    settled()
    assert listed(client, thread_id)["title"] == "Boiler service"

    whole_turn(client, thread_id, "Thanks", client_id="c3")
    settled()
    assert len(names.chats) == 2  # named once it was, then never again


def test_a_turn_with_no_text_does_not_name_the_chat(client, db, model_server, names):
    model_server.script(httpx.ReadTimeout("slow"), reply("Tuesday."))
    names.script(named("Boiler service"))
    thread_id = new_thread(client)

    failed = whole_turn(client, thread_id, "When is the boiler service?")

    assert failed[-1]["data"] == {"stopped": "model_error"}
    assert listed(client, thread_id)["naming"] is False
    settled()
    assert names.chats == []

    whole_turn(client, thread_id, "When is the boiler service?", client_id="c2")
    settled()  # its first reply with text: named now
    assert listed(client, thread_id)["title"] == "Boiler service"


# ---------- voice ----------

RATE = 24_000  # the faked speech-out engine's sample rate
SAMPLES = 240  # the faked engine's samples per piece: 10 ms
# A Mac with voice installed, as its machine file says.
VOICED = Machine(
    voice=Voice(
        speaking_model="speaks",
        voice="nina",
        style="warm",
        listening_model="listens",
    )
)
# What the faked speech-out engine offers to speak in (`tts.choices`).
CHOICES = {
    "voices": [{"name": "nina", "label": "Nina"}, {"name": "omar", "label": "Omar"}],
    "styles": ["warm", "calm"],
    "paces": ["slow", "fast"],
}


# What the faked engines load: stand-ins for the models.
LISTENER, SPEAKER = object(), object()


@pytest.fixture
def engines(monkeypatch):
    """The speech engines, faked: no model loads. Loading them (`voice.load`) warms up
    each installed one on the MLX thread, which notes it (`warmed`: "stt", "tts") and
    puts a stand-in model in place; a load waits while `loading` is clear, and raises
    when `fail` is set. A drop clears MLX's cache (`cleared`). Speech-in hears `heard`;
    speech-out offers `CHOICES`, speaks each sentence as `pieces` pieces of `SAMPLES`
    samples (of 7, then 8, ...) and notes the sentence as its synthesis starts
    (`synthesized`, with the voice it is spoken in in `configs`) and as its stream is
    closed (`closed`). Each run's speaker notes what it is told (`speakers`). The
    engines start unloaded and are unloaded after the test."""
    state = SimpleNamespace(
        listen=True,
        speak=True,
        warmed=[],
        loading=threading.Event(),
        fail=False,
        cleared=0,
        clips=[],
        heard="Remind me Thursday at four.",
        pieces=1,
        synthesized=[],
        configs=[],
        closed=[],
        speakers=[],
    )
    state.loading.set()

    def warmer(name, module, attribute, model):
        def warm():
            assert state.loading.wait(5)
            if state.fail:
                raise RuntimeError(f"the {name} model is not there")
            state.warmed.append(name)
            setattr(module, attribute, model)

        return warm

    def clear_cache():
        state.cleared += 1

    mlx = ModuleType("mlx")
    mlx.core = SimpleNamespace(clear_cache=clear_cache)
    monkeypatch.setitem(sys.modules, "mlx", mlx)
    monkeypatch.setitem(sys.modules, "mlx.core", mlx.core)
    monkeypatch.setattr(voice.lifecycle, "_state", voice.lifecycle.UNLOADED)
    monkeypatch.setattr(voice.lifecycle, "_wanted", False)
    monkeypatch.setattr(voice.lifecycle, "_holds", set())
    monkeypatch.setattr(voice.stt, "_model", None)
    monkeypatch.setattr(voice.tts, "_tts", None)
    monkeypatch.setattr(
        voice.stt, "_warm_blocking", warmer("stt", voice.stt, "_model", LISTENER)
    )
    monkeypatch.setattr(
        voice.tts, "_warm_blocking", warmer("tts", voice.tts, "_tts", SPEAKER)
    )

    def recognize(clip, sample_rate=16000):
        state.clips.append(clip)
        return state.heard

    def synthesize(sentence, config, tail_s):
        state.synthesized.append(sentence)
        state.configs.append(config)
        try:
            for value in range(7, 7 + state.pieces):
                yield RATE, np.full(SAMPLES, value, dtype="<i2")
        finally:
            state.closed.append(sentence)

    class Heard(speech._TimedSpeaker):
        def __init__(self, *, config, **silence):
            super().__init__(config=config, **silence)
            self.config = config
            self.silence = silence
            self.heard = []
            state.speakers.append(self)

        def feed(self, text):
            self.heard.append(("feed", text))
            super().feed(text)

        def flush(self):
            self.heard.append(("flush",))
            super().flush()

        def end(self):
            self.heard.append(("end",))
            super().end()

        def cancel(self):
            self.heard.append(("cancel",))
            super().cancel()

    monkeypatch.setattr(voice, "stt_available", lambda: state.listen)
    monkeypatch.setattr(voice, "tts_available", lambda: state.speak)
    monkeypatch.setattr(voice.stt, "available", lambda: state.listen)
    monkeypatch.setattr(voice, "recognize", recognize)
    monkeypatch.setattr(voice.tts, "available", lambda: True)
    monkeypatch.setattr(voice.tts, "choices", lambda: CHOICES)
    monkeypatch.setattr(voice.tts, "_stream_one", synthesize)
    monkeypatch.setattr(speech, "_TimedSpeaker", Heard)
    yield state
    state.loading.set()
    voice.unload()
    voice.runtime.run(lambda: None)  # what was queued on the MLX thread has run


def switched_on(db, *switches):
    """The settings file beside `db`, with each of `switches` ("voice_on",
    "pictures_on") on, as a person left them."""
    path = db.parent / api.SETTINGS_FILE
    saved = (
        json.loads(path.read_text())
        if path.exists()
        else {"model": gateway.default_model()}
    )
    path.write_text(json.dumps({**saved, **dict.fromkeys(switches, True)}))


def voice_state(client):
    return client.get("/v0/features").json()["voice"]["state"]


@pytest.fixture
def voiced(db, start, model_server, names, ran, engines):
    """The app on a Mac with voice installed and switched on, its engines loaded."""
    switched_on(db, "voice_on")
    with serving(db, machine=VOICED) as client:
        until(lambda: voice_state(client) == "ready", "the engines to load")
        yield client


@pytest.fixture
def voice_off(db, start, model_server, names, ran, engines):
    """The app on a Mac with voice installed, never switched on."""
    with serving(db, machine=VOICED) as client:
        yield client


def say(client, thread_id, text, client_id="c1"):
    """Send `text` as a spoken message."""
    return client.stream(
        "POST",
        f"/v0/threads/{thread_id}/messages",
        json={"text": text, "client_id": client_id, "speak": True},
    )


def whole_spoken_turn(client, thread_id, text, client_id="c1"):
    with say(client, thread_id, text, client_id) as response:
        assert response.status_code == 200
        return list(parse(response))


def speech_of(client, thread_id, client_id="c1"):
    return client.stream(
        "GET", f"/v0/threads/{thread_id}/speech", params={"client_id": client_id}
    )


def heard_from(messages):
    """What a run's speaker is told, from the messages its stream published."""
    told = {
        "delta": lambda m: ("feed", m["data"]["text"]),
        "tool_call": lambda m: ("flush",),
    }
    heard = [told[m["event"]](m) for m in messages if m["event"] in told]
    return [*heard, ("end",)]


def test_voice_is_off_unless_the_app_is_made_with_it(
    db, start, model_server, names, ran, monkeypatch
):
    def untouched(*args, **kwargs):
        raise AssertionError("voice was reached while it is off")

    for name in (
        "use",
        "stt_available",
        "tts_available",
        "load",
        "unload",
        "state",
        "held",
        "hold",
        "release",
        "recognize",
    ):
        monkeypatch.setattr(voice, name, untouched)
    monkeypatch.setattr(voice.tts, "choices", untouched)
    monkeypatch.setattr(runs, "Speech", untouched)
    model_server.script(reply("Four."))
    switched_on(db, "voice_on")  # switched on on another Mac: nothing to switch on here

    with serving(db) as client:
        assert client.get("/v0/voice").json() == {
            "listen": False,
            "speak": False,
            "state": "off",
            "sample_rate": None,
            "voices": [],
            "styles": [],
            "paces": [],
        }
        refused = client.post(
            "/v0/voice/transcribe",
            content=b"RIFF....WAVE",
            headers={"content-type": "audio/wav"},
        )
        assert refused.status_code == 503
        assert refused.json() == {"error": "unavailable"}
        thread_id = new_thread(client)
        # the speak flag is taken and ignored: the turn is a typed one's
        messages = whole_spoken_turn(client, thread_id, "2+2?")
        assert [m["event"] for m in messages] == ["turn", "delta", "done"]
        with speech_of(client, thread_id) as heard:
            assert heard.status_code == 404


def test_voice_speaks_and_listens_with_the_machine_files_models_and_voice(
    db, start, model_server, names, ran, engines, monkeypatch
):
    monkeypatch.setattr(voice.tts, "_model", None)
    monkeypatch.setattr(voice.tts, "_warm_in", voice.tts.DEFAULT_TTS)
    monkeypatch.setattr(voice.stt, "_model_id", None)
    omar = Machine(
        voice=Voice(
            speaking_model="another/speaker",
            voice="omar",
            style="calm",
            listening_model="another/listener",
        )
    )

    with serving(db, machine=omar) as client:
        assert client.get("/v0/settings").json() == {
            "spoken_replies": "spoken",
            "voice": "omar",
            "voice_style": "calm",
            "voice_pace": None,
        }

    assert voice.tts._model == "another/speaker"
    assert voice.tts._warm_in == voice.TTSConfig(voice="omar", style="calm")
    assert voice.stt._model_id == "another/listener"


def test_voice_on_warms_the_engines_and_says_what_it_can(
    db, start, model_server, names, ran, engines
):
    switched_on(db, "voice_on")
    with serving(db, machine=VOICED) as client:
        until(lambda: voice_state(client) == "ready", "the engines to load")
        assert engines.warmed == ["stt", "tts"]
        assert client.get("/v0/voice").json() == {
            "listen": True,
            "speak": True,
            "state": "ready",
            "sample_rate": 24000,
            **CHOICES,
        }

    engines.speak = False
    model_server.script(reply("Four."))
    with serving(db, machine=VOICED) as client:
        until(lambda: voice_state(client) == "ready", "the engines to load")
        assert client.get("/v0/voice").json() == {
            "listen": True,
            "speak": False,
            "state": "ready",
            "sample_rate": None,
            "voices": [],
            "styles": [],
            "paces": [],
        }
        thread_id = new_thread(client)
        whole_spoken_turn(client, thread_id, "2+2?")
        with speech_of(client, thread_id) as heard:
            assert heard.status_code == 404
    assert engines.speakers == []


def test_a_clip_is_transcribed_and_its_time_is_given(voiced, engines):
    clip = b"RIFF" + bytes(1000)

    got = voiced.post(
        "/v0/voice/transcribe", content=clip, headers={"content-type": "audio/wav"}
    )

    assert got.status_code == 200
    body = got.json()
    assert body["text"] == "Remind me Thursday at four."
    assert isinstance(body["ms"], int) and body["ms"] >= 0
    assert engines.clips == [clip]


def test_a_clip_over_ten_megabytes_is_413(voiced, engines):
    biggest = bytes(api.MAX_CLIP_BYTES)
    assert api.MAX_CLIP_BYTES == 10 * 1024 * 1024
    assert voiced.post("/v0/voice/transcribe", content=biggest).status_code == 200

    refused = voiced.post("/v0/voice/transcribe", content=biggest + b"\0")

    assert refused.status_code == 413
    assert engines.clips == [biggest]  # the one over the limit never reached it


def test_a_spoken_runs_speaker_hears_what_its_stream_publishes(
    voiced, model_server, engines
):
    model_server.script(
        piece("Let me check.")
        + final(tool_calls=[tool_call("list_events", {"date": "2024-05-16"})]),
        reply(pieces=["You have ", "a dentist appointment."]),
    )
    thread_id = new_thread(voiced)

    messages = whole_spoken_turn(voiced, thread_id, "what's on thursday?")

    [speaker] = engines.speakers
    assert speaker.silence == {"lead_silence_s": 0, "tail_silence_s": 0}
    assert speaker.heard == heard_from(messages)
    # the lead-in is released at the look-up, then the answer, then the end
    flushed = speaker.heard.index(("flush",))
    assert ("feed", "Let me check.") in speaker.heard[:flushed]
    assert speaker.heard[flushed + 1 :] == [
        ("feed", engine.SHOWN_SEPARATOR),
        ("feed", "You have "),
        ("feed", "a dentist appointment."),
        ("end",),
    ]


def test_a_spoken_turn_cut_off_does_not_speak_its_closing_sentence(
    voiced, model_server, engines
):
    model_server.script(reply("Four, and then", done_reason="length"))
    thread_id = new_thread(voiced)

    whole_spoken_turn(voiced, thread_id, "2+2?")

    [speaker] = engines.speakers
    assert speaker.heard == [("feed", "Four, and then"), ("end",)]


def test_a_spoken_turn_that_fails_still_ends_its_speech(voiced, model_server, engines):
    model_server.script(httpx.ReadTimeout("slow"))
    thread_id = new_thread(voiced)

    messages = whole_spoken_turn(voiced, thread_id, "2+2?")

    assert messages[-1]["data"] == {"stopped": "model_error"}
    [speaker] = engines.speakers
    assert speaker.heard[-1] == ("end",)
    with speech_of(voiced, thread_id) as heard:
        assert [m["event"] for m in parse(heard)] == ["end"]


def test_a_spoken_turn_whose_loop_raises_still_ends_its_speech(
    voiced, engines, monkeypatch
):
    def raising(*args, **kwargs):
        yield Event("delta", "One here. Two")
        raise RuntimeError("the loop broke")

    monkeypatch.setattr(engine, "run_turn", raising)
    thread_id = new_thread(voiced)

    messages = whole_spoken_turn(voiced, thread_id, "count")

    assert messages[-1]["data"] == {"stopped": "model_error"}
    [speaker] = engines.speakers
    assert speaker.heard == [("feed", "One here. Two"), ("end",)]
    with speech_of(voiced, thread_id) as heard:
        assert [m["data"].get("text") for m in parse(heard)] == [
            "One here.",
            "Two",
            None,  # end
        ]


def ends_on_its_early_line(*args, **kwargs):
    """A turn after a step that only changed the screen, whose held reply was dropped:
    code's line handed out early, then as the text the turn ends on."""
    yield Event("early", "Closed Mail.")
    yield Event("delta", "Closed Mail.")
    yield Event("done", "Closed Mail.")


def test_the_early_line_is_its_own_message_of_the_stream(client, monkeypatch):
    monkeypatch.setattr(engine, "run_turn", ends_on_its_early_line)
    thread_id = new_thread(client)

    messages = whole_turn(client, thread_id, "close mail")

    assert [(m["event"], m["data"]) for m in messages[1:]] == [
        ("early", {"text": "Closed Mail."}),
        ("delta", {"text": "Closed Mail."}),
        ("done", {"stopped": None}),
    ]


def test_a_spoken_turn_says_its_early_line_once_when_the_turn_ends_on_it(
    voiced, engines, monkeypatch
):
    monkeypatch.setattr(engine, "run_turn", ends_on_its_early_line)
    thread_id = new_thread(voiced)

    whole_spoken_turn(voiced, thread_id, "close mail")

    # said as it came, and not again in the text the turn ends on
    [speaker] = engines.speakers
    assert speaker.heard == [("feed", "Closed Mail."), ("flush",), ("end",)]


def test_a_spoken_turns_early_line_is_spoken_before_its_held_reply_is_decided(
    voiced, engines, monkeypatch
):
    decided = threading.Event()

    def held(*args, **kwargs):
        yield Event("early", "Closed Mail.")
        assert decided.wait(5)  # the model asked once more has not answered yet
        yield Event("delta", "Closed Mail.")
        yield Event("done", "Closed Mail.")

    monkeypatch.setattr(engine, "run_turn", held)
    thread_id = new_thread(voiced)

    with say(voiced, thread_id, "close mail") as response:
        stream = parse(response)
        assert [next(stream)["event"] for _ in range(2)] == ["turn", "early"]
        with speech_of(voiced, thread_id) as heard:
            spoken = parse(heard)
            first = next(spoken)
            assert first["event"] == "audio"
            assert first["data"]["text"] == "Closed Mail."
            assert first["data"]["event_id"] == 2  # the early line's message
            decided.set()
            assert list(stream)[-1]["data"] == {"stopped": None}
            assert [m["event"] for m in spoken] == ["end"]

    assert engines.synthesized == ["Closed Mail."]  # said once


def spoken_speech(*heard):
    """A spoken run's speech told the messages `heard` ((event, data, id)), then its
    ``done``: the audio of each item's first piece, as (text, event id or None)."""
    spoken = speech.Speech(time.monotonic(), voice.tts.DEFAULT_TTS)
    for event, data, message_id in heard:
        spoken.hear(event, data, message_id)
    spoken.hear("done", {"stopped": None}, len(heard) + 1)

    async def read():
        return [audio async for audio in spoken.read()]

    return [(a["text"], a.get("event_id")) for a in asyncio.run(read()) if a["text"]]


def test_the_first_piece_of_a_turns_words_carries_their_message_id(engines):
    assert spoken_speech(("delta", {"text": "One here. Two here."}, 2)) == [
        ("One here.", 2),
        ("Two here.", None),
    ]


def test_words_shown_in_place_of_the_early_line_are_spoken_after_it(engines):
    assert spoken_speech(
        ("early", {"text": "Closed Mail."}, 4),
        ("delta", {"text": engine.SHOWN_SEPARATOR}, 5),
        ("delta", {"text": "Mail is closed. Want the Clock?"}, 6),
    ) == [("Closed Mail.", 4), ("Mail is closed.", 6), ("Want the Clock?", None)]


def test_a_chains_lines_are_spoken_in_order_one_after_another(engines, monkeypatch):
    made = []

    def stream(sentence, config, tail_s):
        made.append(("begins", sentence))
        try:
            yield RATE, np.full(SAMPLES, 7, dtype="<i2")
        finally:
            made.append(("ends", sentence))

    monkeypatch.setattr(voice.tts, "_stream_one", stream)

    spoken = spoken_speech(
        ("early", {"text": "Opened Mail."}, 4),
        ("tool_call", {"name": "screen", "label": "Opening the Clock…"}, 5),
        ("early", {"text": "Opened the Clock."}, 8),
        ("delta", {"text": "Opened the Clock."}, 9),
    )

    assert spoken == [("Opened Mail.", 4), ("Opened the Clock.", 8)]
    assert made == [
        ("begins", "Opened Mail."),
        ("ends", "Opened Mail."),
        ("begins", "Opened the Clock."),
        ("ends", "Opened the Clock."),
    ]


def test_a_spoken_question_speaks_what_was_written_and_its_answer_is_silent(
    voiced, model_server, engines, ran
):
    model_server.script(
        piece("I'll set that reminder.")
        + final(tool_calls=[tool_call("add_reminder", REMINDER)])
    )
    thread_id = new_thread(voiced)
    messages = whole_spoken_turn(voiced, thread_id, "remind me to buy milk")
    assert messages[-1]["data"] == {"stopped": "needs_decision"}
    [asked] = engines.speakers
    assert asked.heard == [("feed", "I'll set that reminder."), ("end",)]
    idle(voiced, thread_id)

    answered(voiced, thread_id, messages[-2]["data"]["request_id"], "yes")

    assert engines.speakers == [asked]  # the answer's run is not spoken
    assert asked.heard[-1] == ("cancel",)  # and it cut the speech before it


def test_stop_cancels_a_spoken_turns_speech(voiced, model_server, engines):
    stalled = Stalled(before=piece("Rain until noon, "))
    model_server.script(stalled)
    thread_id = new_thread(voiced)

    with say(voiced, thread_id, "the forecast?") as response:
        stream = parse(response)
        next(stream), next(stream)
        assert voiced.post(f"/v0/threads/{thread_id}/stop").json() == {"stopped": True}
        rest = list(stream)

    assert rest[-1]["data"] == {"stopped": "cancelled"}
    [speaker] = engines.speakers
    assert speaker.heard[0] == ("feed", "Rain until noon, ")
    assert ("end",) not in speaker.heard
    assert speaker.heard[-1] == ("cancel",)


def test_stop_after_the_turn_ended_still_cancels_its_speech(
    voiced, model_server, engines
):
    model_server.script(reply("One here. Two here."))
    thread_id = new_thread(voiced)
    whole_spoken_turn(voiced, thread_id, "count")
    [speaker] = engines.speakers
    assert speaker.heard[-1] == ("end",)

    # the turn is over: nothing to stop, but its speech is cut
    assert voiced.post(f"/v0/threads/{thread_id}/stop").json() == {"stopped": False}

    assert speaker.heard[-1] == ("cancel",)
    with speech_of(voiced, thread_id) as heard:
        assert [m["event"] for m in parse(heard)] == ["end"]
    assert engines.synthesized == []


def test_the_next_message_cancels_the_speech_before_it(voiced, model_server, engines):
    model_server.script(reply("One here. Two here."), reply("Three."))
    thread_id = new_thread(voiced)
    whole_spoken_turn(voiced, thread_id, "count")
    [speaker] = engines.speakers

    whole_turn(voiced, thread_id, "and then?", client_id="c2")  # typed: not spoken

    assert speaker.heard[-1] == ("cancel",)
    assert engines.speakers == [speaker]


def test_a_spoken_message_keeps_the_tool_menu_record_and_prompt_prefix(
    voiced, model_server, engines, monkeypatch, db
):
    calls = []
    run_turn = engine.run_turn

    def spy(*args, **kwargs):
        calls.append((args, kwargs))
        return run_turn(*args, **kwargs)

    monkeypatch.setattr(engine, "run_turn", spy)
    model_server.script(reply("Four."), reply("Four."))
    typed, spoken = new_thread(voiced), new_thread(voiced)

    whole_turn(voiced, typed, "2+2?")
    whole_spoken_turn(voiced, spoken, "2+2?")

    [(typed_args, typed_kwargs), (spoken_args, spoken_kwargs)] = calls
    assert typed_args == (typed, "2+2?")
    assert spoken_args == (spoken, "2+2?")
    hint = voice.speech_instruction()
    assert callable(spoken_kwargs.pop("before_summary"))
    assert typed_kwargs.pop("before_summary") is None
    assert spoken_kwargs == {
        **typed_kwargs,
        "settings": replace(typed_kwargs["settings"], reply_hint=hint),
    }
    assert spoken_kwargs["surface"] == "web"
    typed_request, spoken_request = model_server.chats
    messages = typed_request.json["messages"]
    last = {**messages[-1], "content": f"2+2?\n\n{hint}"}
    assert spoken_request.json == {
        **typed_request.json,
        "messages": [*messages[:-1], last],
    }
    assert recorded(spoken, db) == recorded(typed, db)
    assert len(engines.speakers) == 1


def test_voice_input_is_independent_of_playback_and_only_applies_to_this_turn(
    voiced, model_server, engines
):
    model_server.script(reply("Blue."), reply("Red."), reply("Green."))
    thread = new_thread(voiced)
    for client, microphone, playback in [
        ("a", True, False),
        ("b", False, True),
        ("c", True, True),
    ]:
        response = voiced.post(
            f"/v0/threads/{thread}/messages",
            json={
                "text": "A color?",
                "client_id": client,
                "voice_input": microphone,
                "speak": playback,
            },
        )
        assert response.status_code == 200
        model_input = model_server.chats[-1].json["messages"]
        hint = voice.speech_instruction()
        assert all(hint not in m["content"] for m in model_input[:-1])
        assert model_input[-1]["content"] == "A color?" + (
            "\n\n" + hint if microphone else ""
        )
    turns = read_thread(voiced, thread)["turns"]
    assert [turn["voice_input"] for turn in turns] == [True, False, True]
    assert [turn["user"] for turn in turns] == ["A color?"] * 3
    assert len(engines.speakers) == 2


def recorded(thread_id, db):
    """The chat's record, its notes by what they say (their entry numbers are the
    database's, so they differ from chat to chat)."""
    return [
        (e.kind, e.payload["what"] if e.kind == "note" else e.payload)
        for e in record.entries(thread_id, db_path=db)
    ]


def test_the_speech_of_a_spoken_run_is_its_sentences_then_end(
    voiced, model_server, engines
):
    model_server.script(reply(pieces=["One here. ", "Two here."]))
    thread_id = new_thread(voiced)
    whole_spoken_turn(voiced, thread_id, "count")
    assert engines.synthesized == []  # nothing is spoken until it is read

    with speech_of(voiced, thread_id) as heard:
        assert heard.status_code == 200
        assert heard.headers["content-type"].startswith("text/event-stream")
        messages = list(parse(heard))

    assert [m["event"] for m in messages] == ["audio", "audio", "end"]
    first, second, end = messages
    assert [first["data"]["seq"], second["data"]["seq"]] == [1, 2]
    assert [first["data"]["text"], second["data"]["text"]] == ["One here.", "Two here."]
    for audio in (first["data"], second["data"]):
        assert audio["sample_rate"] == RATE
        samples = np.frombuffer(base64.b64decode(audio["pcm"]), dtype="<i2")
        assert samples.tolist() == [7] * SAMPLES  # no silence added
        assert audio["audio_ms"] == 10
        assert isinstance(audio["synth_ms"], int) and audio["synth_ms"] >= 0
        assert audio["since_start_ms"] >= audio["synth_ms"]
    assert end["data"] == {}
    assert engines.synthesized == ["One here.", "Two here."]


def test_the_speech_of_a_sentence_is_its_pieces_in_order(voiced, model_server, engines):
    engines.pieces = 3
    model_server.script(reply("One here. Two here."))
    thread_id = new_thread(voiced)
    whole_spoken_turn(voiced, thread_id, "count")

    with speech_of(voiced, thread_id) as heard:
        messages = list(parse(heard))

    assert [m["event"] for m in messages] == ["audio"] * 6 + ["end"]
    audio = [m["data"] for m in messages[:-1]]
    assert [a["seq"] for a in audio] == [1, 2, 3, 4, 5, 6]
    # the sentence rides its first piece
    assert [a["text"] for a in audio] == ["One here.", "", "", "Two here.", "", ""]
    values = [
        np.frombuffer(base64.b64decode(a["pcm"]), dtype="<i2").tolist() for a in audio
    ]
    assert values == [[v] * SAMPLES for v in (7, 8, 9, 7, 8, 9)]
    assert all(a["audio_ms"] == 10 for a in audio)
    assert engines.closed == ["One here.", "Two here."]


def test_each_piece_says_the_time_it_took_to_make(engines, monkeypatch):
    clock = SimpleNamespace(now=100.0)
    monkeypatch.setattr(speech, "time", SimpleNamespace(monotonic=lambda: clock.now))
    costs = {"One here.": [0.2, 0.3], "Two here.": [0.4, 0.1]}

    def stream(sentence, config, tail_s):
        for cost in costs[sentence]:
            clock.now += cost
            yield RATE, np.full(SAMPLES, 7, dtype="<i2")

    take = voice.Speaker._take

    def waited(self):
        taken = take(self)
        clock.now += 5  # the sentence was waited for: not part of its making
        return taken

    monkeypatch.setattr(voice.tts, "_stream_one", stream)
    monkeypatch.setattr(voice.Speaker, "_take", waited)
    spoken = speech.Speech(clock.now, voice.tts.DEFAULT_TTS)
    spoken.hear("delta", {"text": "One here. Two here."}, 2)
    spoken.hear("done", {"stopped": None}, 3)

    async def read():
        return [audio async for audio in spoken.read()]

    audio = asyncio.run(read())

    # a sentence's first piece from the sentence leaving the queue, a later one from
    # the piece before it being ready
    assert [a["synth_ms"] for a in audio] == [200, 300, 400, 100]
    assert [a["since_start_ms"] for a in audio] == [5200, 5500, 10900, 11000]


@pytest.mark.parametrize("how", ["stopped", "reader_left"])
def test_speech_cut_between_pieces_stops_the_sentences_synthesis(
    engines, monkeypatch, how
):
    made = []

    def stream(sentence, config, tail_s):
        engines.synthesized.append(sentence)
        try:
            for value in (1, 2, 3):
                made.append(value)
                yield RATE, np.full(SAMPLES, value, dtype="<i2")
        finally:
            engines.closed.append(sentence)

    monkeypatch.setattr(voice.tts, "_stream_one", stream)
    spoken = speech.Speech(time.monotonic(), voice.tts.DEFAULT_TTS)
    spoken.hear("delta", {"text": "One here. Two here."}, 2)
    spoken.hear("done", {"stopped": None}, 3)

    async def read():
        got = []
        reading = spoken.read()
        async for audio in reading:
            got.append(audio)
            if how == "stopped":
                spoken.cancel()  # a stop lands between two pieces
            else:
                await reading.aclose()
        return got

    got = asyncio.run(read())

    assert [a["text"] for a in got] == ["One here."]
    assert made == [1]  # nothing more was made
    assert engines.closed == ["One here."]
    assert engines.synthesized == ["One here."]
    assert engines.speakers[0].heard[-1] == ("cancel",)


def test_speech_is_404_unless_that_run_was_spoken(voiced, model_server, engines):
    model_server.script(reply("Four."), reply("Five."))
    typed, spoken = new_thread(voiced), new_thread(voiced)
    whole_turn(voiced, typed, "2+2?")
    whole_spoken_turn(voiced, spoken, "2+3?")

    for thread_id, client_id in [
        (typed, "c1"),  # a typed message's run
        (spoken, "someone-else"),  # not that message's run
        (new_thread(voiced), "c1"),  # no run
        ("nope", "c1"),
    ]:
        with speech_of(voiced, thread_id, client_id) as heard:
            assert heard.status_code == 404


def test_a_second_reader_of_a_runs_speech_is_409(voiced, model_server, engines):
    model_server.script(reply("One here. Two here."))
    thread_id = new_thread(voiced)
    whole_spoken_turn(voiced, thread_id, "count")

    with speech_of(voiced, thread_id) as first:
        assert first.status_code == 200
        with speech_of(voiced, thread_id) as second:
            assert second.status_code == 409
            second.read()
            assert second.json() == {"error": "taken"}
        assert [m["event"] for m in parse(first)] == ["audio", "audio", "end"]


def test_a_reader_that_goes_away_stops_the_synthesis(voiced, model_server, engines):
    stalled = Stalled(
        before=piece("One here. Two here. Three here. "),
        after=piece("Four here. Five here.") + final(),
    )
    model_server.script(stalled)
    thread_id = new_thread(voiced)

    with say(voiced, thread_id, "count to five") as response:
        stream = parse(response)
        next(stream), next(stream)  # turn, then the first delta
        with speech_of(voiced, thread_id) as heard:
            assert next(parse(heard))["data"]["text"] == "One here."
        # the reader has gone: its speech is cancelled, and the turn goes on
        [speaker] = engines.speakers
        until(lambda: ("cancel",) in speaker.heard, "the speech to be cancelled")
        stalled.finish()
        assert list(stream)[-1]["data"] == {"stopped": None}

    # at most the sentence in flight was finished
    assert engines.synthesized in (["One here."], ["One here.", "Two here."])


def test_disconnect_while_sending_a_chunk_immediately_releases_the_reader(engines):
    spoken = speech.Speech(time.monotonic(), voice.tts.DEFAULT_TTS)
    spoken.claim()
    spoken.hear("delta", {"text": "One here. Two here. Three here. "}, 1)
    response = api._speech_stream(spoken)

    async def disconnect():
        async def send(message):
            if message["type"] == "http.response.body":
                raise asyncio.CancelledError

        async def receive():
            raise AssertionError("ASGI 2.4 observes disconnect on send")

        with pytest.raises(asyncio.CancelledError):
            await response(
                {"type": "http", "asgi": {"spec_version": "2.4"}}, receive, send
            )
        # Keep the response alive. Cleanup cannot depend on garbage collection.
        assert engines.speakers[0].heard[-1] == ("cancel",)
        assert spoken._read_end is not None
        assert engines.synthesized == ["One here."]

    asyncio.run(disconnect())


def test_a_reader_that_goes_away_while_waiting_leaves_no_thread_waiting(engines):
    spoken = speech.Speech(time.monotonic(), voice.tts.DEFAULT_TTS)

    async def leave():
        loop = asyncio.get_running_loop()
        loop.set_default_executor(ThreadPoolExecutor(1))  # one worker: the pull's
        pull = asyncio.ensure_future(anext(spoken.read()))
        await asyncio.sleep(0.1)  # the pull waits for text on the worker
        assert not pull.done()
        pull.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await pull
        try:  # the worker is free again: the pull returned
            await asyncio.wait_for(loop.run_in_executor(None, lambda: None), 2)
        finally:
            spoken.cancel()  # a pull still waiting would otherwise hang the test

    asyncio.run(leave())
    assert engines.speakers[0].heard[0] == ("cancel",)
    assert engines.synthesized == []


def test_a_spoken_turns_timings_are_appended_beside_the_database(voiced, db):
    stopwatch = db.parent / "voice-timings.jsonl"
    first = {
        "held_ms": 1250.5,
        "stt_ms": 180,
        "first_sentence_chars": 24,
        "first_piece_ms": 480,
        "gaps": 2,
    }
    second = {"release_to_first_sound_ms": 1600}
    third = {
        "warm": True,
        "preroll_ms": 300,
        "noise_suppression": False,
        "gaps": 1,
        "waits": 2,
        "longest_gap_ms": 120.5,
        "first_gap_piece": 3,
    }

    for timings in (first, second, third):
        posted = voiced.post("/v0/voice/timings", json=timings)
        assert posted.status_code == 204

    lines = [json.loads(line) for line in stopwatch.read_text().splitlines()]
    assert [{k: v for k, v in line.items() if k != "at"} for line in lines] == [
        first,
        second,
        third,
    ]
    assert all(datetime.fromisoformat(line["at"]) for line in lines)


@pytest.mark.parametrize(
    "timings",
    [
        {"held_ms": 900, "text": "Remind me Thursday at four."},  # no words, ever
        {"held_ms": "long"},
        {"waits": 1, "gap_ms": 40},  # a field it does not know
    ],
)
def test_timings_take_only_the_stopwatchs_numbers(voiced, db, timings):
    assert voiced.post("/v0/voice/timings", json=timings).status_code == 422
    assert not (db.parent / "voice-timings.jsonl").exists()


# ---------- Settings: the model that answers ----------

SPARK = gateway.default_model()
QWEN = "qwen3.5:9b-q4"
GEMMA = "gemma3:12b"
# The model server's catalogue, as `/api/tags` and `/api/show` describe each model:
# size in bytes, parameters, capabilities.
CATALOGUE = {
    SPARK: (3_500_000_000, "4.4B", ["completion", "tools", "thinking"]),
    QWEN: (6_600_000_000, "9.7B", ["completion", "tools", "thinking"]),
    GEMMA: (8_100_000_000, "12.2B", ["completion", "vision"]),
    "nomic-embed-text:latest": (274_000_000, "137M", ["embedding"]),
}


@pytest.fixture
def catalogue(model_server, monkeypatch):
    """The model server with `CATALOGUE` installed. A load of a model in the returned
    dict waits until the test sets that model's event. The primary model and the
    models this process loaded are put back after the test."""
    monkeypatch.setattr(gateway, "_primary_model", SPARK)
    monkeypatch.setattr(gateway, "_loaded", set())
    held: dict[str, threading.Event] = {}

    def route(request):
        path = request.url.path
        body = json.loads(request.content) if request.content else {}
        if path == "/api/tags":
            listed = [
                {"name": name, "size": size, "details": {"parameter_size": params}}
                for name, (size, params, _) in CATALOGUE.items()
            ]
            return httpx.Response(200, json={"models": listed})
        if path == "/api/show":
            _, params, capabilities = CATALOGUE[body["model"]]
            return httpx.Response(
                200,
                json={
                    "capabilities": capabilities,
                    "details": {"parameter_size": params},
                },
            )
        loading = path == "/api/chat" and not body["messages"]
        if loading and body.get("keep_alive") != 0 and body["model"] in held:
            assert held[body["model"]].wait(5)
        return model_server.handle(request)

    gateway.use_transport(httpx.MockTransport(route))
    return held  # the `model_server` fixture puts the offline transport back


@pytest.fixture
def chooser(db, start, catalogue, ran):
    """The app, with the start-up warm-up over."""
    with serving(db) as client:
        until(lambda: status_of(client) == "ready", "the start-up warm-up")
        yield client


def status_of(client):
    return client.get("/v0/status").json()["model"]


def choose(client, model):
    return client.put("/v0/models/current", json={"model": model})


def loads_and_unloads(model_server):
    return [
        (r.purpose, r.json["model"])
        for r in model_server.requests
        if r.purpose in ("warm", "release")
    ]


def test_the_models_are_those_that_write_text_marked_by_whether_they_use_tools(
    chooser,
):
    listed = chooser.get("/v0/models")
    assert listed.status_code == 200
    assert listed.json() == {
        "current": SPARK,
        "models": [
            {
                "name": SPARK,
                "label": "Spark",
                "size_bytes": 3_500_000_000,
                "parameters": "4.4B",
                "tools": True,
                "takes": [],
            },
            {
                "name": QWEN,
                "label": "Qwen 3.5",
                "size_bytes": 6_600_000_000,
                "parameters": "9.7B",
                "tools": True,
                "takes": [],
            },
            {
                "name": GEMMA,
                "label": "Gemma 3",
                "size_bytes": 8_100_000_000,
                "parameters": "12.2B",
                "tools": False,
                "takes": ["image"],
            },
        ],
    }


def test_a_name_listed_twice_is_one_model(model_server):
    # Ollama 0.40.0 lists a name twice when it has the model on both its engines.
    def route(request):
        if request.url.path == "/api/tags":
            twice = [{"name": QWEN, "size": 1}, {"name": QWEN, "size": 2}]
            return httpx.Response(200, json={"models": twice})
        capabilities = {"capabilities": ["completion", "tools"], "details": {}}
        return httpx.Response(200, json=capabilities)

    gateway.use_transport(httpx.MockTransport(route))
    described = gateway.describe_models(purpose="list_models")
    assert described == [
        {
            "name": QWEN,
            "label": "Qwen 3.5",
            "size_bytes": 1,
            "parameters": None,
            "tools": True,
            "takes": [],
        }
    ]


def test_without_the_model_server_the_models_are_unreachable(db, start, monkeypatch):
    monkeypatch.setattr(gateway, "_primary_model", SPARK)
    with serving(db) as client:  # no model server
        listed = client.get("/v0/models")
        assert listed.status_code == 503 and listed.json() == {"error": "unreachable"}
        refused = choose(client, QWEN)
        assert refused.status_code == 503 and refused.json() == {"error": "unreachable"}
    assert gateway.primary_model() == SPARK


@pytest.mark.parametrize(
    ("model", "code", "error"),
    [
        ("llama9:70b", 404, "unknown"),
        ("nomic-embed-text:latest", 404, "unknown"),  # writes no text: not offered
        (GEMMA, 422, "no_tools"),
    ],
)
def test_a_model_not_offered_or_without_tools_is_refused(
    chooser, db, model_server, model, code, error
):
    refused = choose(chooser, model)
    assert refused.status_code == code and refused.json() == {"error": error}
    assert gateway.primary_model() == SPARK
    assert not (db.parent / api.SETTINGS_FILE).exists()
    assert status_of(chooser) == "ready"
    assert loads_and_unloads(model_server) == [("warm", SPARK)]  # the start-up's


def test_no_switch_while_a_turn_runs(chooser, db, model_server):
    stalled = Stalled(before=piece("Working "), after=piece("on it.") + final())
    model_server.script(stalled)
    thread_id = new_thread(chooser)
    with send(chooser, thread_id, "summarise my week") as response:
        stream = parse(response)
        next(stream), next(stream)  # turn, then the first delta
        refused = choose(chooser, QWEN)
        stalled.finish()
        list(stream)
    assert refused.status_code == 409 and refused.json() == {"error": "busy"}
    assert gateway.primary_model() == SPARK
    assert not (db.parent / api.SETTINGS_FILE).exists()
    assert {c.json["model"] for c in model_server.chats} == {SPARK}


def test_no_switch_while_a_chat_is_held_for_its_save(
    db, start, catalogue, ran, model_server
):
    distill = HeldDistiller()
    with serving(db, distill=distill) as client:
        until(lambda: status_of(client) == "ready", "the start-up warm-up")
        thread_id = chat_in(client, db, "pending")
        assert save(client, thread_id).status_code == 202
        until(lambda: distill.calls, "the distiller")
        refused = choose(client, QWEN)
        distill.release()
        until(lambda: listed(client, thread_id)["memory"] == "saved", "the save")
    assert refused.status_code == 409 and refused.json() == {"error": "busy"}
    assert gateway.primary_model() == SPARK


def test_a_switch_saves_the_choice_unloads_the_old_model_and_warms_the_new(
    chooser, db, start, catalogue, model_server
):
    catalogue[QWEN] = loaded = threading.Event()
    start.read_ahead.clear()

    switched = choose(chooser, QWEN)

    assert switched.status_code == 200 and switched.json() == {"current": QWEN}
    assert gateway.primary_model() == QWEN
    saved = json.loads((db.parent / api.SETTINGS_FILE).read_text())
    assert saved == {"model": QWEN, **DEFAULTS, **SWITCHED_OFF}
    assert status_of(chooser) == "waking"  # from the switch's answer on
    assert chooser.get("/v0/models").json()["current"] == QWEN
    loaded.set()
    until(lambda: status_of(chooser) == "ready", "the new model's warm-up")
    until(lambda: start.read_ahead, "the read-ahead after the switch")
    assert loads_and_unloads(model_server) == [
        ("warm", SPARK),  # the start-up's
        ("release", SPARK),
        ("warm", QWEN),
    ]
    unload = next(r for r in model_server.requests if r.purpose == "release")
    assert unload.json["keep_alive"] == 0
    [(thread_id, _, db_path)] = start.read_ahead
    assert (thread_id, db_path) == (None, db)


def test_a_warm_up_begun_before_a_switch_does_not_say_ready(
    db, start, catalogue, ran, model_server
):
    catalogue[SPARK] = spark_loaded = threading.Event()
    catalogue[QWEN] = qwen_loaded = threading.Event()
    with serving(db) as client:
        assert status_of(client) == "waking"  # the start-up warm-up of Spark
        assert choose(client, QWEN).status_code == 200
        until(
            lambda: ("release", SPARK) in loads_and_unloads(model_server),
            "the switch's unload",
        )
        spark_loaded.set()
        until(
            lambda: ("warm", SPARK) in loads_and_unloads(model_server),
            "the start-up's load",
        )
        time.sleep(0.1)  # the start-up warm-up's outcome would be written by now
        assert status_of(client) == "waking"
        qwen_loaded.set()
        until(lambda: status_of(client) == "ready", "the new model's warm-up")
        until(lambda: len(start.read_ahead) == 2, "the read-ahead after the switch")
    # The start-up's load of Spark ended after the switch's unload: Spark is unloaded
    # once more after Qwen's warm-up, so it is not left pinned.
    assert loads_and_unloads(model_server) == [
        ("release", SPARK),
        ("warm", SPARK),
        ("warm", QWEN),
        ("release", SPARK),
    ]
    assert gateway._loaded == {QWEN}


def test_a_failed_warm_up_after_a_switch_is_unreachable(chooser, start, monkeypatch):
    def down():
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(gateway, "warm", down)
    start.read_ahead.clear()
    assert choose(chooser, QWEN).status_code == 200
    until(lambda: start.read_ahead, "the read-ahead after the switch")
    assert status_of(chooser) == "unreachable"


def test_the_model_that_answers_already_changes_nothing(
    chooser, db, start, model_server
):
    start.read_ahead.clear()
    same = choose(chooser, SPARK)
    assert same.status_code == 200 and same.json() == {"current": SPARK}
    assert not (db.parent / api.SETTINGS_FILE).exists()
    assert status_of(chooser) == "ready"
    time.sleep(0.1)
    assert start.read_ahead == []
    assert loads_and_unloads(model_server) == [("warm", SPARK)]


def test_the_saved_choice_answers_after_a_restart(db, start, catalogue, model_server):
    with serving(db) as client:
        until(lambda: status_of(client) == "ready", "the start-up warm-up")
        assert choose(client, QWEN).status_code == 200
        until(lambda: len(start.read_ahead) == 2, "the read-ahead after the switch")
    gateway.set_primary_model(SPARK)  # a new process starts on the default
    model_server.requests.clear()

    with serving(db) as client:
        assert gateway.primary_model() == QWEN
        until(lambda: status_of(client) == "ready", "the start-up warm-up")
        assert client.get("/v0/models").json()["current"] == QWEN
    assert loads_and_unloads(model_server)[0] == ("warm", QWEN)


@pytest.mark.parametrize(
    "written", ["{not json", "[]", '{"model": 7}', '{"model": "  "}', "{}"]
)
def test_an_unreadable_settings_file_means_the_default_model(
    db, start, monkeypatch, written
):
    monkeypatch.setattr(gateway, "_primary_model", QWEN)
    (db.parent / api.SETTINGS_FILE).write_text(written)
    api.create_app(db_path=db, web_dist=db.parent / "no-dist")
    assert gateway.primary_model() == SPARK


def test_without_a_settings_file_the_model_is_the_default(db, start, monkeypatch):
    monkeypatch.setattr(gateway, "_primary_model", QWEN)
    api.create_app(db_path=db, web_dist=db.parent / "no-dist")
    assert gateway.primary_model() == SPARK


def test_tags_that_carry_capabilities_need_no_show(model_server):
    def route(request):
        assert request.url.path == "/api/tags", "no /api/show for a listed capability"
        listed = [
            {"name": SPARK, "size": 1, "capabilities": ["completion", "tools"]},
            {
                "name": "nomic-embed-text:latest",
                "size": 2,
                "capabilities": ["embedding"],
            },
            {"name": GEMMA, "size": 3, "capabilities": ["completion"]},
        ]
        listed[0]["details"] = {"parameter_size": "4.4B"}
        return httpx.Response(200, json={"models": listed})

    gateway.use_transport(httpx.MockTransport(route))
    assert gateway.describe_models(purpose="list_models") == [
        {
            "name": SPARK,
            "label": "Spark",
            "size_bytes": 1,
            "parameters": "4.4B",
            "tools": True,
            "takes": [],
        },
        {
            "name": GEMMA,
            "label": "Gemma 3",
            "size_bytes": 3,
            "parameters": None,
            "tools": False,
            "takes": [],
        },
    ]


def test_a_turn_sent_during_a_switch_waits_for_it_and_runs_on_the_new_model(
    chooser, model_server, monkeypatch
):
    changing, go_on = threading.Event(), threading.Event()
    set_model = gateway.set_primary_model

    def slow(model):
        changing.set()
        assert go_on.wait(5)
        set_model(model)

    monkeypatch.setattr(gateway, "set_primary_model", slow)
    thread_id = new_thread(chooser)
    with ThreadPoolExecutor(2) as pool:
        switched = pool.submit(choose, chooser, QWEN)
        assert changing.wait(5)  # the switch is between its check and its change
        sent = pool.submit(whole_turn, chooser, thread_id, "hi")
        time.sleep(0.2)
        assert not sent.done()  # the turn waits for the switch...
        assert model_server.chats == []
        go_on.set()
        assert switched.result(5).status_code == 200
        sent.result(5)
    assert {c.json["model"] for c in model_server.chats} == {
        QWEN
    }  # ...and runs on Qwen


# ---------- Settings: what the page applies ----------

# What Settings holds when nothing was chosen.
DEFAULTS = {
    "spoken_replies": "spoken",
    "voice": "nina",
    "voice_style": "warm",
    "voice_pace": None,
}
# The switches of the features in the settings file, when nothing was switched on.
SWITCHED_OFF = {"voice_on": False, "pictures_on": False}


def test_spoken_replies_are_kept_beside_the_model_and_survive_a_restart(
    chooser, db, start, catalogue, ran
):
    assert chooser.get("/v0/settings").json() == DEFAULTS
    changed = chooser.put("/v0/settings", json={"spoken_replies": "always"})
    assert changed.status_code == 200
    assert changed.json() == {**DEFAULTS, "spoken_replies": "always"}
    saved = json.loads((db.parent / api.SETTINGS_FILE).read_text())
    assert saved == {
        "model": SPARK,
        **DEFAULTS,
        "spoken_replies": "always",
        **SWITCHED_OFF,
    }
    assert choose(chooser, QWEN).status_code == 200
    saved = json.loads((db.parent / api.SETTINGS_FILE).read_text())
    assert saved == {
        "model": QWEN,
        **DEFAULTS,
        "spoken_replies": "always",
        **SWITCHED_OFF,
    }
    until(lambda: len(start.read_ahead) == 2, "the read-ahead after the switch")

    gateway.set_primary_model(SPARK)  # a new process starts on the default
    with serving(db) as client:
        assert client.get("/v0/settings").json() == {
            **DEFAULTS,
            "spoken_replies": "always",
        }
        assert gateway.primary_model() == QWEN


@pytest.mark.parametrize(
    "body",
    [
        {"spoken_replies": "loudly"},
        {"voice": "always"},
        {"spoken_replies": "always", "voice": "on"},
        {"spoken_replies": None},
        ["spoken_replies"],
    ],
)
def test_a_setting_or_value_it_does_not_know_is_422_and_nothing_changes(
    chooser, db, body
):
    assert chooser.put("/v0/settings", json=body).status_code == 422
    assert chooser.get("/v0/settings").json() == DEFAULTS
    assert not (db.parent / api.SETTINGS_FILE).exists()


def test_a_settings_file_with_only_the_model_still_loads(db, start, monkeypatch):
    monkeypatch.setattr(gateway, "_primary_model", SPARK)
    (db.parent / api.SETTINGS_FILE).write_text(json.dumps({"model": QWEN}))
    with serving(db) as client:
        assert gateway.primary_model() == QWEN
        assert client.get("/v0/settings").json() == DEFAULTS


# ---------- Settings: the voice ----------


def test_the_voice_is_kept_beside_the_other_settings_and_survives_a_restart(
    voice_off, db, engines
):
    # voice is installed and switched off: its engines are not loaded, but what it
    # can be is known, and the voice it would speak in can be chosen
    assert voice_state(voice_off) == "off"
    assert voice_off.get("/v0/settings").json() == DEFAULTS
    chosen = {"voice": "omar", "voice_style": "calm", "voice_pace": "slow"}
    changed = voice_off.put("/v0/settings", json=chosen)
    assert changed.status_code == 200
    assert changed.json() == {**DEFAULTS, **chosen}
    saved = json.loads((db.parent / api.SETTINGS_FILE).read_text())
    assert saved == {
        "model": gateway.primary_model(),
        **DEFAULTS,
        **chosen,
        **SWITCHED_OFF,
    }
    # back to the voice's own pace
    paced = voice_off.put("/v0/settings", json={"voice_pace": None})
    assert paced.json() == {**DEFAULTS, **chosen, "voice_pace": None}
    assert engines.warmed == []

    with serving(db, machine=VOICED) as client:
        assert client.get("/v0/settings").json() == {
            **DEFAULTS,
            **chosen,
            "voice_pace": None,
        }


@pytest.mark.parametrize(
    "body",
    [
        {"voice": "zoe"},
        {"voice": None},
        {"voice": ["omar"]},
        {"voice_style": "calm and soothing"},  # a phrasing, not one of the names
        {"voice_style": None},
        {"voice_pace": "medium"},
        {"voice_pace": 1},
        {"voice": "omar", "voice_style": "loud"},  # one bad value: nothing changes
        {"voice": "omar", "accent": "scottish"},
    ],
)
def test_a_voice_the_engine_does_not_offer_is_422_and_nothing_changes(
    voice_off, db, body
):
    refused = voice_off.put("/v0/settings", json=body)
    assert refused.status_code == 422
    assert refused.json() == {"error": "settings"}
    assert voice_off.get("/v0/settings").json() == DEFAULTS
    assert not (db.parent / api.SETTINGS_FILE).exists()


@pytest.mark.parametrize(
    "body", [{"voice": "nina"}, {"voice_style": "warm"}, {"voice_pace": None}]
)
def test_without_speech_any_voice_setting_is_422(chooser, db, body):
    assert chooser.put("/v0/settings", json=body).status_code == 422
    assert chooser.get("/v0/settings").json() == DEFAULTS
    assert not (db.parent / api.SETTINGS_FILE).exists()


@pytest.mark.parametrize(
    "written",
    [
        {"voice": "zoe", "voice_style": "loud", "voice_pace": "medium"},
        {"voice": 7, "voice_style": None, "voice_pace": ["slow"]},
    ],
)
def test_a_saved_voice_the_engine_does_not_offer_is_the_default(
    db, start, model_server, names, ran, engines, caplog, written
):
    (db.parent / api.SETTINGS_FILE).write_text(json.dumps(written))
    with caplog.at_level("WARNING", logger="assistant.api.app"):
        with serving(db, machine=VOICED) as client:
            assert client.get("/v0/settings").json() == DEFAULTS
    for key in ("voice", "voice_style", "voice_pace"):
        assert f"unknown {key}" in caplog.text


def test_a_saved_voice_is_read_back(db, start, model_server, names, ran, engines):
    chosen = {"voice": "omar", "voice_style": "calm", "voice_pace": "fast"}
    (db.parent / api.SETTINGS_FILE).write_text(json.dumps(chosen))
    with serving(db, machine=VOICED) as client:
        assert client.get("/v0/settings").json() == {**DEFAULTS, **chosen}


def test_without_speech_a_saved_voice_is_kept_as_it_was(
    db, start, model_server, names, ran
):
    chosen = {"voice": "omar", "voice_style": "calm", "voice_pace": "fast"}
    (db.parent / api.SETTINGS_FILE).write_text(json.dumps(chosen))
    with serving(db) as client:
        assert client.get("/v0/settings").json() == {**DEFAULTS, **chosen}
        changed = client.put("/v0/settings", json={"spoken_replies": "never"})
        assert changed.status_code == 200
    saved = json.loads((db.parent / api.SETTINGS_FILE).read_text())
    assert {key: saved[key] for key in chosen} == chosen


def test_a_spoken_run_speaks_in_the_voice_saved_when_it_started(
    voiced, model_server, engines
):
    chosen = {"voice": "omar", "voice_style": "calm", "voice_pace": "slow"}
    assert voiced.put("/v0/settings", json=chosen).status_code == 200
    model_server.script(reply("One here. Two here."))
    thread_id = new_thread(voiced)
    whole_spoken_turn(voiced, thread_id, "count")
    # changed after the run started: not its voice
    assert voiced.put("/v0/settings", json={"voice": "nina"}).status_code == 200

    with speech_of(voiced, thread_id) as heard:
        assert [m["event"] for m in parse(heard)] == ["audio", "audio", "end"]

    spoken_in = voice.TTSConfig(voice="omar", style="calm", pace="slow")
    [speaker] = engines.speakers
    assert speaker.config == spoken_in
    assert engines.configs == [spoken_in, spoken_in]


# ---------- a spoken answer played, and what Splash says of an ended job ----------


def test_the_page_says_a_spoken_answer_played_and_its_speech_is_over(
    voiced, model_server, engines, monkeypatch
):
    told = []
    played_ = speech.Speech.played

    def noted(self):
        told.append(self)
        played_(self)

    monkeypatch.setattr(speech.Speech, "played", noted)
    model_server.script(reply("One here."))
    thread_id = new_thread(voiced)
    whole_spoken_turn(voiced, thread_id, "count")
    with speech_of(voiced, thread_id) as heard:
        list(parse(heard))
    played = f"/v0/threads/{thread_id}/speech/played"
    assert voiced.post(played, params={"client_id": "other"}).status_code == 404
    assert told == []
    assert voiced.post(played, params={"client_id": "c1"}).status_code == 204
    [spoken] = told
    assert spoken.over()


def job_speech(client, job_id):
    return client.stream("POST", f"/v0/jobs/{job_id}/speech")


def test_what_splash_says_of_an_ended_job_is_read_aloud_once(voiced, db, engines):
    from assistant.media import jobs as media_jobs

    job, _ = media_jobs.make("chat-1", "t1", "a fox", "small", 8, db_path=db)
    with job_speech(voiced, job.id) as heard:
        assert heard.status_code == 404  # it has not ended: nothing is said yet
    media_jobs._take(job.id, db)
    media_jobs._fail(job.id, media_jobs.NO_MEMORY, 1.0, db)
    line = (
        "I couldn't draw that picture: there was not enough memory to make the picture."
    )

    with job_speech(voiced, job.id) as heard:
        assert heard.status_code == 200
        messages = list(parse(heard))
    assert {m["event"] for m in messages[:-1]} == {"audio"}
    assert messages[-1]["event"] == "end"
    # released as the speaker releases any answer: its opening clause, then the rest
    assert " ".join(engines.synthesized) == line

    with job_speech(voiced, job.id) as again:
        again.read()
        assert again.status_code == 409 and again.json() == {"error": "spoken"}
    assert voiced.post("/v0/jobs/nothing/speech").status_code == 404


def test_what_splash_says_of_a_job_is_not_read_over_a_running_turn(
    voiced, db, model_server, engines
):
    from assistant.media import jobs as media_jobs

    thread_id = new_thread(voiced)
    job, _ = media_jobs.make(thread_id, "t1", "a fox", "small", 8, db_path=db)
    media_jobs._take(job.id, db)
    media_jobs._fail(job.id, media_jobs.FAILED, 1.0, db)
    stalled = Stalled(before=piece("Working "), after=piece("on it.") + final())
    model_server.script(stalled)
    with send(voiced, thread_id, "count") as response:
        stream = parse(response)
        next(stream), next(stream)  # turn, then the first delta
        with job_speech(voiced, job.id) as heard:
            heard.read()
            assert heard.status_code == 409 and heard.json() == {"error": "busy"}
        stalled.finish()
        list(stream)
    assert engines.synthesized == []


# ---------- the voice's preview ----------


def preview_of(client):
    return client.stream("POST", "/v0/voice/preview")


def test_the_preview_speaks_its_line_in_the_saved_voice(voiced, engines):
    chosen = {"voice": "omar", "voice_style": "calm", "voice_pace": "fast"}
    assert voiced.put("/v0/settings", json=chosen).status_code == 200

    with preview_of(voiced) as heard:
        assert heard.status_code == 200
        assert heard.headers["content-type"].startswith("text/event-stream")
        messages = list(parse(heard))

    assert [m["event"] for m in messages] == ["audio", "audio", "end"]
    audio = [m["data"] for m in messages[:-1]]
    assert [a["seq"] for a in audio] == [1, 2]
    assert [a["text"] for a in audio] == [
        "Hi, I'm Splash.",
        "This is how I sound, and this is how fast I talk.",
    ]
    for piece_ in audio:
        assert piece_["sample_rate"] == RATE
        samples = np.frombuffer(base64.b64decode(piece_["pcm"]), dtype="<i2")
        assert samples.tolist() == [7] * SAMPLES
        assert piece_["audio_ms"] == 10
        assert piece_["since_start_ms"] >= piece_["synth_ms"] >= 0
    assert messages[-1]["data"] == {}
    spoken_in = voice.TTSConfig(voice="omar", style="calm", pace="fast")
    assert engines.configs == [spoken_in, spoken_in]


def test_the_preview_is_404_when_the_app_can_not_speak(
    db, start, model_server, names, ran, engines
):
    with serving(db) as client, preview_of(client) as heard:
        assert heard.status_code == 404
    engines.speak = False
    switched_on(db, "voice_on")
    with serving(db, machine=VOICED) as client, preview_of(client) as heard:
        assert heard.status_code == 404
    assert engines.speakers == []


def test_a_second_preview_cancels_the_first(voiced, engines, monkeypatch):
    go_on = threading.Event()

    def stream(sentence, config, tail_s):
        engines.synthesized.append(sentence)
        yield RATE, np.full(SAMPLES, 1, dtype="<i2")
        assert go_on.wait(5)  # the first preview's second piece waits here
        yield RATE, np.full(SAMPLES, 2, dtype="<i2")

    monkeypatch.setattr(voice.tts, "_stream_one", stream)

    with preview_of(voiced) as first:
        heard_first = parse(first)
        assert next(heard_first)["data"]["text"] == "Hi, I'm Splash."
        with preview_of(voiced) as second:
            assert engines.speakers[0].heard[-1] == ("cancel",)
            go_on.set()
            assert [m["event"] for m in heard_first] == ["end"]
            assert [m["data"]["text"] for m in parse(second) if m["data"]] == [
                "Hi, I'm Splash.",
                "",
                "This is how I sound, and this is how fast I talk.",
                "",
            ]


def test_a_preview_does_not_touch_a_runs_speech(voiced, model_server, engines):
    model_server.script(reply("One here. Two here."))
    thread_id = new_thread(voiced)
    whole_spoken_turn(voiced, thread_id, "count")

    with preview_of(voiced) as heard:
        assert [m["event"] for m in parse(heard)] == ["audio", "audio", "end"]
    with speech_of(voiced, thread_id) as heard:
        texts = [m["data"]["text"] for m in parse(heard) if m["event"] == "audio"]

    assert texts == ["One here.", "Two here."]
    run_speaker = engines.speakers[0]
    assert ("feed", api.PREVIEW_LINE) not in run_speaker.heard


# ---------- voice switched on and off ----------


def features_of(client):
    return client.get("/v0/features").json()


def switch(client, name, on):
    return client.put(f"/v0/features/{name}", json={"on": on})


def transcribed(client):
    return client.post(
        "/v0/voice/transcribe",
        content=b"RIFF" + bytes(100),
        headers={"content-type": "audio/wav"},
    )


def saved_switches(db):
    saved = json.loads((db.parent / api.SETTINGS_FILE).read_text())
    return {key: saved.get(key) for key in SWITCHED_OFF}


def test_personal_desktop_offers_voice_for_onboarding_and_respects_switch_off(
    db, start, model_server, names, ran, engines, door_of_its_own, monkeypatch, tmp_path
):
    monkeypatch.setattr(connection_settings, "CONNECTIONS_PATH", tmp_path / "none.json")
    with serving(db, desktop=True, machine=VOICED) as client:
        assert features_of(client)["voice"]["on"] is True
        assert not client.get("/v0/profile").json()["onboarded"]
        assert not switch(client, "voice", False).json()["voice"]["on"]
    with serving(db, desktop=True, machine=VOICED) as client:
        assert not features_of(client)["voice"]["on"]


def test_installed_voice_with_no_saved_switch_is_off(voice_off, model_server, engines):
    assert features_of(voice_off) == {
        "voice": {"installed": True, "on": False, "state": "off"},
        "pictures": {"installed": False, "on": False},
    }
    assert engines.warmed == []  # nothing loaded at the start
    assert voice_off.get("/v0/voice").json() == {
        "listen": False,
        "speak": False,
        "state": "off",
        "sample_rate": 24000,
        **CHOICES,  # what it can be is known while it is off
    }
    refused = transcribed(voice_off)
    assert refused.status_code == 409 and refused.json() == {"error": "voice_off"}
    with preview_of(voice_off) as heard:
        assert heard.status_code == 409
        assert json.loads(heard.read()) == {"error": "voice_off"}
    model_server.script(reply("Four."))
    thread_id = new_thread(voice_off)
    whole_spoken_turn(voice_off, thread_id, "2+2?")  # not read aloud
    with speech_of(voice_off, thread_id) as heard:
        assert heard.status_code == 404
    assert engines.speakers == [] and engines.clips == []


def test_switching_voice_on_loads_the_engines_in_the_background(voice_off, db, engines):
    engines.loading.clear()

    switched = switch(voice_off, "voice", True)

    assert switched.status_code == 200
    assert switched.json()["voice"] == {
        "installed": True,
        "on": True,
        "state": "loading",
    }
    assert saved_switches(db) == {"voice_on": True, "pictures_on": False}
    assert voice_off.get("/v0/voice").json()["listen"] is False  # not loaded yet
    engines.loading.set()
    until(lambda: voice_state(voice_off) == "ready", "the engines to load")
    assert engines.warmed == ["stt", "tts"]
    assert voice_off.get("/v0/voice").json()["listen"] is True
    assert transcribed(voice_off).status_code == 200
    again = switch(voice_off, "voice", True)  # on already: nothing happens
    assert again.status_code == 200 and again.json()["voice"]["state"] == "ready"
    voice.runtime.run(lambda: None)
    assert engines.warmed == ["stt", "tts"]


def test_switching_voice_off_stops_its_speech_and_unloads_the_engines(
    voiced, db, model_server, engines
):
    model_server.script(reply("One here. Two here."))
    thread_id = new_thread(voiced)
    whole_spoken_turn(voiced, thread_id, "count")  # its speech is not read yet
    [speaker] = engines.speakers

    switched = switch(voiced, "voice", False)

    assert switched.status_code == 200
    assert switched.json()["voice"] == {"installed": True, "on": False, "state": "off"}
    assert speaker.heard[-1] == ("cancel",)
    with speech_of(voiced, thread_id) as heard:
        assert [m["event"] for m in parse(heard)] == ["end"]  # nothing more is said
    voice.runtime.run(lambda: None)
    assert voice.stt._model is None and voice.tts._tts is None
    assert engines.cleared == 1
    assert saved_switches(db) == SWITCHED_OFF
    assert voice.state() == "unloaded"
    assert transcribed(voiced).status_code == 409


def test_a_load_that_ends_after_voice_is_switched_off_leaves_nothing_loaded(
    voice_off, engines
):
    engines.loading.clear()
    assert switch(voice_off, "voice", True).json()["voice"]["state"] == "loading"

    assert switch(voice_off, "voice", False).json()["voice"]["state"] == "off"
    engines.loading.set()
    voice.runtime.run(lambda: None)

    assert engines.warmed == ["stt", "tts"]  # it loaded, then was let go
    assert voice.state() == "unloaded"
    assert voice.stt._model is None and voice.tts._tts is None


def test_while_the_engines_load_a_clip_and_a_preview_are_409_and_load_nothing(
    voice_off, engines, monkeypatch
):
    def loads():
        raise AssertionError("an engine was loaded by a use")

    monkeypatch.setattr(voice.stt, "_load", loads)
    monkeypatch.setattr(voice.tts, "_load", loads)
    engines.loading.clear()
    switch(voice_off, "voice", True)

    refused = transcribed(voice_off)
    assert refused.status_code == 409 and refused.json() == {"error": "voice_off"}
    with preview_of(voice_off) as heard:
        assert heard.status_code == 409
    assert engines.clips == [] and engines.speakers == []


def test_a_clip_whose_engine_was_unloaded_meanwhile_is_409(voiced, monkeypatch):
    def unloaded(clip, sample_rate=16000):
        raise voice.NotLoaded("the speech-in model is not loaded")

    monkeypatch.setattr(voice, "recognize", unloaded)

    refused = transcribed(voiced)

    assert refused.status_code == 409 and refused.json() == {"error": "voice_off"}


def test_a_failed_load_says_so(voice_off, engines):
    engines.fail = True

    switch(voice_off, "voice", True)

    until(lambda: voice_state(voice_off) == "failed", "the load to fail")
    assert voice_off.get("/v0/voice").json()["speak"] is False


def test_a_hold_puts_voice_away_without_changing_the_switch(voiced, db, engines):
    assert voice.hold("video") is True

    assert features_of(voiced)["voice"] == {
        "installed": True,
        "on": True,
        "state": "away",
    }
    assert voiced.get("/v0/voice").json()["listen"] is False
    assert transcribed(voiced).status_code == 409
    voice.runtime.run(lambda: None)
    assert voice.stt._model is None and voice.tts._tts is None
    assert saved_switches(db)["voice_on"] is True
    # switched off and on again while held: saved, nothing loads
    assert switch(voiced, "voice", False).json()["voice"]["state"] == "off"
    assert switch(voiced, "voice", True).json()["voice"]["state"] == "away"
    assert saved_switches(db)["voice_on"] is True
    voice.runtime.run(lambda: None)
    assert engines.warmed == ["stt", "tts"]

    voice.release("video")

    until(lambda: voice_state(voiced) == "ready", "the engines to load again")
    assert engines.warmed == ["stt", "tts"] * 2
    assert saved_switches(db)["voice_on"] is True


def test_a_release_after_voice_was_switched_off_loads_nothing(voiced, db, engines):
    voice.hold("video")
    switch(voiced, "voice", False)

    voice.release("video")
    voice.runtime.run(lambda: None)

    assert features_of(voiced)["voice"]["state"] == "off"
    assert voice.state() == "unloaded"
    assert engines.warmed == ["stt", "tts"]
    assert saved_switches(db)["voice_on"] is False


def test_no_feature_switch_while_a_turn_runs(voice_off, db, model_server, engines):
    stalled = Stalled(before=piece("Working "), after=piece("on it.") + final())
    model_server.script(stalled)
    thread_id = new_thread(voice_off)
    with send(voice_off, thread_id, "summarise my week") as response:
        stream = parse(response)
        next(stream), next(stream)  # turn, then the first delta
        refused = switch(voice_off, "voice", True)
        stalled.finish()
        list(stream)
    assert refused.status_code == 409 and refused.json() == {"error": "busy"}
    assert not (db.parent / api.SETTINGS_FILE).exists()
    assert features_of(voice_off)["voice"]["on"] is False
    assert engines.warmed == []


def test_a_feature_this_mac_does_not_install_can_not_be_switched_on(client, db):
    for name in ("voice", "pictures"):
        refused = switch(client, name, True)
        assert refused.status_code == 422
        assert refused.json() == {"error": "not_installed"}
        off = switch(client, name, False)  # off: answered, nothing changes
        assert off.status_code == 200
        assert off.json() == {
            "voice": {"installed": False, "on": False, "state": "off"},
            "pictures": {"installed": False, "on": False},
        }
    assert not (db.parent / api.SETTINGS_FILE).exists()


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"on": 1},
        {"on": "yes"},
        {"on": None},
        {"on": True, "now": True},
        {"enabled": True},
        [True],
        True,
    ],
)
def test_a_switch_that_is_not_on_true_or_false_is_422(voice_off, db, body):
    refused = voice_off.put("/v0/features/voice", json=body)

    assert refused.status_code == 422 and refused.json() == {"error": "features"}
    assert not (db.parent / api.SETTINGS_FILE).exists()


def test_a_switch_that_is_not_json_is_422_and_an_unknown_feature_404(voice_off):
    refused = voice_off.put("/v0/features/voice", content=b"on")
    assert refused.status_code == 422 and refused.json() == {"error": "features"}
    assert switch(voice_off, "video", True).status_code == 404


@pytest.mark.parametrize("key", ["voice_on", "pictures_on"])
def test_the_switches_are_not_settings(voice_off, db, key):
    refused = voice_off.put("/v0/settings", json={key: True})

    assert refused.status_code == 422
    assert voice_off.get("/v0/settings").json() == DEFAULTS
    assert not (db.parent / api.SETTINGS_FILE).exists()


def test_the_switch_survives_a_restart(db, start, model_server, names, ran, engines):
    with serving(db, machine=VOICED) as client:
        switch(client, "voice", True)
        until(lambda: voice_state(client) == "ready", "the engines to load")
    voice.unload()  # a new process starts with nothing loaded

    with serving(db, machine=VOICED) as client:
        until(lambda: voice_state(client) == "ready", "the engines to load")
        assert features_of(client)["voice"]["on"] is True
        switch(client, "voice", False)

    with serving(db, machine=VOICED) as client:
        assert features_of(client)["voice"] == {
            "installed": True,
            "on": False,
            "state": "off",
        }
    assert engines.warmed == ["stt", "tts"] * 2


@pytest.mark.parametrize("value", ["yes", 1, None, ["on"]])
def test_a_saved_switch_that_is_not_true_or_false_is_off(
    db, start, model_server, names, ran, engines, caplog, value
):
    (db.parent / api.SETTINGS_FILE).write_text(
        json.dumps({"model": gateway.default_model(), "voice_on": value})
    )
    with caplog.at_level("WARNING", logger="assistant.api.app"):
        with serving(db, machine=VOICED) as client:
            assert features_of(client)["voice"]["on"] is False
    assert "voice_on is not true or false" in caplog.text
    assert engines.warmed == []


def test_a_saved_voice_survives_a_start_with_voice_off(
    db, start, model_server, names, ran, engines
):
    chosen = {"voice": "omar", "voice_style": "calm", "voice_pace": "fast"}
    (db.parent / api.SETTINGS_FILE).write_text(json.dumps(chosen))
    with serving(db, machine=VOICED) as client:
        assert features_of(client)["voice"]["on"] is False
        assert client.get("/v0/settings").json() == {**DEFAULTS, **chosen}
        assert client.put("/v0/settings", json={"voice": "nina"}).status_code == 200
        switch(client, "voice", True)
        until(lambda: voice_state(client) == "ready", "the engines to load")
        assert client.get("/v0/settings").json() == {
            **DEFAULTS,
            **chosen,
            "voice": "nina",
        }


def test_about_says_where_the_data_is_kept(client, db):
    assert client.get("/v0/about").json() == {"data_folder": str(db.parent.resolve())}


# ---------- Settings: connections ----------

SECRETS = ("CLIENT-ID-1234", "CLIENT-SECRET-5678", "ACCESS-9012", "REFRESH-3456")
# A client the person types in Settings, each value with the spaces a paste brings.
TYPED = ("TYPED-ID-7777", "TYPED-SECRET-8888")
TYPED_CLIENT = signin.registered(*TYPED)
KEPT_CLIENT = keychain.OAuthClientInformationFull(
    client_id=SECRETS[0],
    client_secret=SECRETS[1],
    token_endpoint_auth_method="client_secret_post",
)
TOKENS = keychain.OAuthToken(
    access_token=SECRETS[2],
    token_type="Bearer",
    refresh_token=SECRETS[3],
    scope="mail.read",
)
_GMAIL = "https://www.googleapis.com/auth/gmail."
READONLY, SEND = f"{_GMAIL}readonly", f"{_GMAIL}send"


def remote(service, scopes=("mail.read",)):
    """A server that signs in, as a connections file defines it."""
    return {
        "url": "http://127.0.0.1:9/mcp",
        "sign_in": {"scopes": list(scopes)},
        "definition": {"service": service, "entries": []},
    }


@pytest.fixture
def signing(monkeypatch):
    """The sign-in from the app and the sign-out, faked: no browser, no service, no
    real Keychain. A sign-in (`signin.Round`) waits for `go_on` or its cancel, then
    keeps `granted` (when `outcome` is ok) and returns `outcome`; a sign-out forgets
    the server's tokens and keeps its client, as the real one does when the app asks
    it to (`keep_client`, in `logouts`). Each server the door was asked to take
    up is in `taken_up`, with what was to run between its two connections in
    `between`."""
    seen = SimpleNamespace(
        logins=[],
        logouts=[],
        reopened=[],
        taken_up=[],
        between={},
        go_on=threading.Event(),
        outcome=signin.Outcome(True, "signed in"),
        granted=TOKENS,
    )

    class Round:
        def __init__(self, server, client):
            self.server, self.client = server, client
            self.changed = False
            self.cancelled = False
            self._stop = threading.Event()
            seen.logins.append((server.name, client.client_id, client.client_secret))

        def run(self):
            while not (seen.go_on.is_set() or self._stop.is_set()):
                time.sleep(0.01)
            if self.cancelled:
                return signin.Outcome(False, "cancelled", finished=False)
            if seen.outcome.ok:
                keychain.write(
                    self.server.name, keychain.SignIn(self.client, seen.granted)
                )
                self.changed = True
            return seen.outcome

        def reopen(self):
            seen.reopened.append(self.server.name)
            return True

        def cancel(self):
            self.cancelled = True
            self._stop.set()

    def logout(server, *, keep_client):
        seen.logouts.append(server.name)
        assert keep_client is True
        kept = keychain.read(server.name)
        if kept is not None:
            keychain.write(server.name, keychain.SignIn(kept.client))
        return signin.Outcome(True, f"{server.name} is signed out.")

    monkeypatch.setattr(signin, "Round", Round)
    monkeypatch.setattr(signin, "logout", logout)

    def reconnect(name, then=None):
        seen.between[name] = then
        seen.taken_up.append(name)

    monkeypatch.setattr(mcp, "reconnect", reconnect)
    return seen


@pytest.fixture
def connector(
    db, start, ran, model_server, memory_keychain, signing, tmp_path, monkeypatch
):
    """The app with five servers defined in this copy (`gmail` signed in with all it
    asks for, `calendar` with a client kept and no sign-in, `drive` with nothing kept,
    `notes` a local server, `photos` signed in with less than it asks for), and one
    more item in the Keychain for a server defined nowhere here. The door is not
    opened: nothing is connected to. Every answer's text is kept (`client.bodies`), and
    none may hold a secret or a scope's name."""
    path = tmp_path / "connections.json"
    servers = {
        "gmail": remote("Gmail"),
        "calendar": remote("Google Calendar"),
        "drive": remote("Google Drive"),
        "notes": {"command": "x", "definition": {"service": "Notes", "entries": []}},
        "photos": remote("Photos", ("mail.read", "photos.write")),
    }
    path.write_text(json.dumps({"servers": servers}))
    keychain.write("gmail", keychain.SignIn(KEPT_CLIENT, TOKENS))
    keychain.write("calendar", keychain.SignIn(KEPT_CLIENT))
    keychain.write("photos", keychain.SignIn(KEPT_CLIENT, TOKENS))
    keychain.write("stranger", keychain.SignIn(KEPT_CLIENT, TOKENS))
    monkeypatch.setattr(connection_settings, "CONNECTIONS_PATH", path)
    monkeypatch.setattr(api, "_open_door", lambda **kwargs: None)
    bodies: list[str] = []
    with serving(db) as client:
        client.bodies = bodies
        client.path = path
        yield client
        signing.go_on.set()
        for thread in threading.enumerate():
            if thread.name.startswith("signin-"):
                thread.join(5)
    assert bodies
    for body in bodies:
        for secret in [*SECRETS, *TYPED, "photos.write", _GMAIL]:
            assert secret not in body, "a secret or a scope reached the page"


def connections_of(client):
    got = client.get("/v0/connections")
    client.bodies.append(got.text)
    return {c["name"]: c for c in got.json()["connections"]}


def post(client, path, body=None):
    done = client.post(path, json=body)
    client.bodies.append(done.text)
    return done


def typed(client_id=TYPED[0], client_secret=TYPED[1]):
    """The body of a sign-in that gives a client, as the page sends it."""
    return {"client_id": f"  {client_id}\n", "client_secret": f" {client_secret} "}


def ask_gmail_for(client, scopes):
    """The connections file of `client`, its Gmail asking for `scopes`."""
    servers = json.loads(client.path.read_text())["servers"]
    servers["gmail"] = remote("Gmail", scopes)
    client.path.write_text(json.dumps({"servers": servers}))


def test_each_connection_of_this_copy_and_its_state(connector, monkeypatch):
    assert connections_of(connector) == {
        "gmail": {"name": "gmail", "service": "Gmail", "state": "connected"},
        "calendar": {
            "name": "calendar",
            "service": "Google Calendar",
            "state": "signed_out",
        },
        "drive": {"name": "drive", "service": "Google Drive", "state": "needs_setup"},
        "notes": {"name": "notes", "service": "Notes", "state": "connected"},
        "photos": {
            "name": "photos",
            "service": "Photos",
            "state": "connected",
            "lacks": "use everything it's set up for",
            "allow": "more access",
        },
    }

    def locked(name):
        raise keychain.KeychainProblem("the Keychain is locked")

    monkeypatch.setattr(keychain, "read", locked)
    assert connections_of(connector)["gmail"] == {
        "name": "gmail",
        "service": "Gmail",
        "state": "problem",
        "detail": "The sign-in can't be read: the Keychain is locked.",
    }


@pytest.mark.parametrize(
    ("granted", "lacks", "allow"),
    [
        ((READONLY,), "send email", "sending"),
        ((SEND,), "read mail", "reading mail"),
        ((), "send email or read mail", "more access"),
        ((READONLY, SEND), None, None),
        # gmail.modify permits sending and reading: nothing is lacking
        ((f"{_GMAIL}modify",), None, None),
    ],
)
def test_a_gmail_sign_in_says_what_it_can_not_do_yet_in_words(
    connector, granted, lacks, allow
):
    ask_gmail_for(connector, (READONLY, SEND))
    tokens = TOKENS.model_copy(update={"scope": " ".join(granted) or None})
    keychain.write("gmail", keychain.SignIn(KEPT_CLIENT, tokens))
    gmail = connections_of(connector)["gmail"]
    assert gmail["state"] == "connected"
    assert gmail.get("lacks") == lacks
    assert gmail.get("allow") == allow


def test_a_scope_gmail_has_no_words_for_is_more_access(connector):
    ask_gmail_for(connector, (READONLY, SEND, "https://example.org/other"))
    tokens = TOKENS.model_copy(update={"scope": f"{READONLY} {SEND}"})
    keychain.write("gmail", keychain.SignIn(KEPT_CLIENT, tokens))
    gmail = connections_of(connector)["gmail"]
    assert (gmail["lacks"], gmail["allow"]) == (
        "use everything it's set up for",
        "more access",
    )


def test_a_sign_in_uses_the_kept_client_and_reads_signing_in_until_it_ends(
    connector, signing
):
    started = post(connector, "/v0/connections/calendar/signin")
    assert started.status_code == 202
    assert started.json() == {
        "name": "calendar",
        "service": "Google Calendar",
        "state": "signing_in",
        "wait_seconds": round(signin.CALLBACK_SECONDS),
    }
    assert connections_of(connector)["calendar"]["state"] == "signing_in"
    again = post(connector, "/v0/connections/calendar/signin")
    assert again.status_code == 409 and again.json() == {"error": "signing_in"}
    refused = post(connector, "/v0/connections/calendar/signout")
    assert refused.status_code == 409 and refused.json() == {"error": "signing_in"}

    signing.go_on.set()
    until(
        lambda: connections_of(connector)["calendar"]["state"] == "connected",
        "the sign-in",
    )
    assert signing.logins == [("calendar", SECRETS[0], SECRETS[1])]
    until(lambda: signing.taken_up == ["calendar"], "the door to take it up")
    assert signing.between["calendar"] is None  # no copy of the calendar is kept


def test_widening_a_sign_in_keeps_the_earlier_one_until_the_new_one_is_granted(
    connector, signing
):
    ask_gmail_for(connector, (READONLY, SEND))
    narrow = TOKENS.model_copy(update={"scope": READONLY})
    keychain.write("gmail", keychain.SignIn(KEPT_CLIENT, narrow))
    assert connections_of(connector)["gmail"]["allow"] == "sending"

    started = post(connector, "/v0/connections/gmail/signin")
    assert started.status_code == 202
    assert started.json()["state"] == "signing_in"
    assert keychain.read("gmail").tokens == narrow  # nothing signed out first
    assert signing.logouts == []

    signing.granted = TOKENS.model_copy(update={"scope": f"{READONLY} {SEND}"})
    signing.go_on.set()
    until(
        lambda: (
            connections_of(connector)["gmail"]
            == {"name": "gmail", "service": "Gmail", "state": "connected"}
        ),
        "the wider sign-in",
    )
    until(lambda: signing.taken_up == ["gmail"], "the door to take it up")
    # the copy is erased once more once the connection of the earlier sign-in is let
    # go of: what was read through it meanwhile was kept under the new sign-in
    assert signing.between["gmail"] is mail_copy.erase


def test_a_widening_that_does_not_go_through_keeps_the_earlier_sign_in(
    connector, signing
):
    ask_gmail_for(connector, (READONLY, SEND))
    narrow = TOKENS.model_copy(update={"scope": READONLY})
    keychain.write("gmail", keychain.SignIn(KEPT_CLIENT, narrow))
    signing.outcome = signin.Outcome(
        False, "gmail is not signed in: the sign-in was declined in the browser."
    )
    signing.go_on.set()
    assert post(connector, "/v0/connections/gmail/signin").status_code == 202
    until(
        lambda: connections_of(connector)["gmail"]["state"] == "connected",
        "the failed sign-in",
    )
    assert connections_of(connector)["gmail"] == {
        "name": "gmail",
        "service": "Gmail",
        "state": "connected",
        "lacks": "send email",
        "allow": "sending",
        "note": "The sign-in didn't go through, so the earlier one is kept.",
    }
    assert keychain.read("gmail").tokens == narrow
    assert signing.taken_up == []


def test_a_failed_sign_in_is_a_problem_in_its_own_words(connector, signing):
    signing.outcome = signin.Outcome(
        False, "calendar is not signed in: the sign-in was declined in the browser."
    )
    signing.go_on.set()
    assert post(connector, "/v0/connections/calendar/signin").status_code == 202
    until(
        lambda: connections_of(connector)["calendar"]["state"] == "problem",
        "the failed sign-in",
    )
    assert connections_of(connector)["calendar"]["detail"] == (
        "calendar is not signed in: the sign-in was declined in the browser."
    )


@pytest.mark.parametrize("name", ["calendar", "gmail"])
def test_a_sign_in_the_browser_did_not_finish_goes_back_and_says_so(
    connector, signing, name
):
    before = connections_of(connector)[name]
    signing.outcome = signin.Outcome(
        False, "not signed in: the browser did not come back", finished=False
    )
    signing.go_on.set()
    assert post(connector, f"/v0/connections/{name}/signin").status_code == 202
    until(
        lambda: connections_of(connector)[name]["state"] == before["state"],
        "the sign-in to end",
    )
    assert connections_of(connector)[name] == {
        **before,
        "note": "The sign-in wasn't finished.",
    }
    # the next sign-in starts without it
    signing.go_on.clear()
    started = post(connector, f"/v0/connections/{name}/signin").json()
    assert started["state"] == "signing_in" and "note" not in started


@pytest.mark.parametrize("name", ["calendar", "gmail"])
def test_a_cancelled_sign_in_gives_back_the_state_before_and_writes_nothing(
    connector, signing, memory_keychain, name
):
    before = connections_of(connector)[name]
    items = dict(memory_keychain.items)
    assert post(connector, f"/v0/connections/{name}/signin").status_code == 202
    cancelled = post(connector, f"/v0/connections/{name}/signin/cancel")
    assert cancelled.status_code == 200
    assert cancelled.json() == before
    signing.go_on.set()  # the browser comes back after the cancel
    for thread in threading.enumerate():
        if thread.name.startswith("signin-"):
            thread.join(5)
    assert connections_of(connector)[name] == before
    assert memory_keychain.items == items
    assert signing.taken_up == []
    # a new sign-in can start at once
    assert post(connector, f"/v0/connections/{name}/signin").status_code == 202


def test_the_sign_in_page_can_be_opened_again_while_it_waits(connector, signing):
    nothing = post(connector, "/v0/connections/calendar/signin/again")
    assert nothing.status_code == 409 and nothing.json() == {"error": "not_signing_in"}
    none = post(connector, "/v0/connections/calendar/signin/cancel")
    assert none.status_code == 409 and none.json() == {"error": "not_signing_in"}

    assert post(connector, "/v0/connections/calendar/signin").status_code == 202
    again = post(connector, "/v0/connections/calendar/signin/again")
    assert again.status_code == 200 and again.json()["state"] == "signing_in"
    assert signing.reopened == ["calendar"]
    for name, code, error in [
        ("notes", 422, "no_sign_in"),
        ("stranger", 404, "not_found"),
    ]:
        for action in ("again", "cancel"):
            refused = post(connector, f"/v0/connections/{name}/signin/{action}")
            assert refused.status_code == code and refused.json() == {"error": error}


@pytest.mark.parametrize(
    ("name", "code", "error"),
    [
        ("drive", 400, "client"),  # no client kept, and none given
        ("notes", 422, "no_sign_in"),
        ("stranger", 404, "not_found"),  # in the Keychain, defined nowhere here
        ("nobody", 404, "not_found"),
    ],
)
def test_a_sign_in_only_for_a_server_of_this_copy_with_a_kept_client(
    connector, signing, name, code, error
):
    refused = post(connector, f"/v0/connections/{name}/signin")
    assert refused.status_code == code and refused.json() == {"error": error}
    if name != "drive":
        out = post(connector, f"/v0/connections/{name}/signout")
        assert out.status_code == code and out.json() == {"error": error}
    assert signing.logins == [] and signing.logouts == []
    assert "stranger" not in connections_of(connector)


def test_a_sign_in_or_out_waits_while_a_turn_runs(connector, signing, monkeypatch):
    monkeypatch.setattr(runs.Runs, "when_idle", lambda self, work: False)
    for action in ("signin", "signout"):
        refused = post(connector, f"/v0/connections/gmail/{action}")
        assert refused.status_code == 409 and refused.json() == {"error": "busy"}
    assert signing.logins == [] and signing.logouts == []


def test_a_new_sign_in_is_taken_up_once_no_turn_runs(connector, signing, monkeypatch):
    idle = threading.Event()
    real = runs.Runs.when_idle
    monkeypatch.setattr(api, "TAKE_UP_SECONDS", 0.02)
    monkeypatch.setattr(
        runs.Runs,
        "when_idle",
        lambda self, work: real(self, work) if idle.is_set() else False,
    )
    idle.set()
    assert post(connector, "/v0/connections/calendar/signin").status_code == 202
    idle.clear()  # a turn starts while the browser is open
    signing.go_on.set()
    until(
        lambda: connections_of(connector)["calendar"]["state"] == "connected",
        "the sign-in",
    )
    time.sleep(0.1)
    assert signing.taken_up == []  # not under the turn
    idle.set()
    until(lambda: signing.taken_up == ["calendar"], "the door to take it up")


def test_after_a_sign_out_the_sign_in_is_from_the_page_again(
    connector, signing, memory_keychain
):
    out = post(connector, "/v0/connections/gmail/signout")
    assert out.status_code == 200
    # the client is kept: the next sign-in is from the page, not in Terminal
    assert out.json() == {"name": "gmail", "service": "Gmail", "state": "signed_out"}
    assert signing.logouts == ["gmail"]
    assert signing.taken_up == ["gmail"]
    assert keychain.read("gmail") == keychain.SignIn(KEPT_CLIENT)
    assert connections_of(connector)["gmail"]["state"] == "signed_out"

    started = post(connector, "/v0/connections/gmail/signin")
    assert started.status_code == 202 and started.json()["state"] == "signing_in"
    signing.go_on.set()
    until(
        lambda: connections_of(connector)["gmail"]["state"] == "connected",
        "the sign-in",
    )
    assert signing.logins == [
        ("gmail", KEPT_CLIENT.client_id, KEPT_CLIENT.client_secret)
    ]
    assert keychain.read("gmail") == keychain.SignIn(KEPT_CLIENT, TOKENS)
    until(lambda: signing.taken_up == ["gmail", "gmail"], "the door to take it up")


def test_a_first_sign_in_keeps_the_client_given_and_signs_in_with_it(
    connector, signing, memory_keychain, caplog
):
    caplog.set_level(logging.DEBUG)
    started = post(connector, "/v0/connections/drive/signin", typed())
    assert started.status_code == 202
    assert started.json() == {
        "name": "drive",
        "service": "Google Drive",
        "state": "signing_in",
        "wait_seconds": round(signin.CALLBACK_SECONDS),
    }
    # kept before the browser opens, trimmed, as `connections login` keeps it
    assert keychain.read("drive") == keychain.SignIn(TYPED_CLIENT)
    assert signing.logins == [("drive", *TYPED)]

    signing.go_on.set()
    until(
        lambda: connections_of(connector)["drive"]["state"] == "connected",
        "the sign-in",
    )
    assert keychain.read("drive") == keychain.SignIn(TYPED_CLIENT, TOKENS)
    until(lambda: signing.taken_up == ["drive"], "the door to take it up")
    for secret in TYPED:
        assert secret not in caplog.text


@pytest.mark.parametrize(
    "body",
    [
        {"client_id": TYPED[0]},
        {"client_secret": TYPED[1]},
        {"client_id": "  ", "client_secret": TYPED[1]},
        {"client_id": TYPED[0], "client_secret": "\n"},
        {"client_id": TYPED[0], "client_secret": 8888},
        {"client_id": TYPED[0], "client_secret": None},
        {"client_id": TYPED[0], "client_secret": TYPED[1], "scope": "all"},
        {},
        [TYPED[0], TYPED[1]],
        "not json",
    ],
)
def test_a_client_given_is_both_values_not_blank_else_nothing_is_kept(
    connector, signing, memory_keychain, body
):
    items = dict(memory_keychain.items)
    if body == "not json":
        refused = connector.post(
            "/v0/connections/drive/signin", content=f"{TYPED[0]} {TYPED[1]}"
        )
        connector.bodies.append(refused.text)
    else:
        refused = post(connector, "/v0/connections/drive/signin", body)
    assert refused.status_code == 400 and refused.json() == {"error": "client"}
    assert memory_keychain.items == items
    assert signing.logins == []
    assert connections_of(connector)["drive"]["state"] == "needs_setup"


def test_a_client_is_given_only_while_no_sign_in_is_kept(
    connector, signing, memory_keychain
):
    items = dict(memory_keychain.items)
    refused = post(connector, "/v0/connections/gmail/signin", typed())
    assert refused.status_code == 409 and refused.json() == {"error": "signed_in"}
    assert memory_keychain.items == items
    assert signing.logins == []
    for name, code, error in [
        ("notes", 422, "no_sign_in"),
        ("nobody", 404, "not_found"),
    ]:
        refused = post(connector, f"/v0/connections/{name}/signin", typed())
        assert refused.status_code == code and refused.json() == {"error": error}
    assert memory_keychain.items == items


def test_a_client_that_can_not_be_kept_starts_no_sign_in(
    connector, signing, monkeypatch
):
    def locked(name, sign_in):
        raise keychain.KeychainProblem("the Keychain is locked")

    monkeypatch.setattr(keychain, "write", locked)
    refused = post(connector, "/v0/connections/drive/signin", typed())
    assert refused.status_code == 409 and refused.json() == {"error": "keychain"}
    assert signing.logins == []
    assert connections_of(connector)["drive"]["state"] == "needs_setup"


def test_a_cancelled_first_sign_in_keeps_the_client_and_is_signed_out(
    connector, signing
):
    assert post(connector, "/v0/connections/drive/signin", typed()).status_code == 202
    cancelled = post(connector, "/v0/connections/drive/signin/cancel")
    assert cancelled.status_code == 200
    assert cancelled.json() == {
        "name": "drive",
        "service": "Google Drive",
        "state": "signed_out",
    }
    assert keychain.read("drive") == keychain.SignIn(TYPED_CLIENT)
    assert signing.taken_up == []
    # the next sign-in uses it: nothing is typed again
    signing.go_on.clear()
    assert post(connector, "/v0/connections/drive/signin").status_code == 202
    assert signing.logins == [("drive", *TYPED), ("drive", *TYPED)]


def test_an_unfinished_first_sign_in_keeps_the_client_and_says_so(connector, signing):
    signing.outcome = signin.Outcome(
        False, "drive is not signed in: the browser did not come back", finished=False
    )
    signing.go_on.set()
    assert post(connector, "/v0/connections/drive/signin", typed()).status_code == 202
    until(
        lambda: connections_of(connector)["drive"]["state"] == "signed_out",
        "the sign-in to end",
    )
    assert connections_of(connector)["drive"] == {
        "name": "drive",
        "service": "Google Drive",
        "state": "signed_out",
        "note": "The sign-in wasn't finished.",
    }
    assert keychain.read("drive") == keychain.SignIn(TYPED_CLIENT)


def test_a_wrong_client_is_replaced_from_the_page(connector, signing):
    signing.outcome = signin.Outcome(
        False, "drive is not signed in: the service did not give a token."
    )
    signing.go_on.set()
    assert post(connector, "/v0/connections/drive/signin", typed()).status_code == 202
    until(
        lambda: connections_of(connector)["drive"]["state"] == "problem",
        "the failed sign-in",
    )
    # the client is kept, so the page can sign in with it or give another
    assert connections_of(connector)["drive"] == {
        "name": "drive",
        "service": "Google Drive",
        "state": "problem",
        "detail": "drive is not signed in: the service did not give a token.",
        "client_kept": True,
    }

    signing.outcome = signin.Outcome(True, "signed in")
    other = typed("OTHER-ID-1111", "OTHER-SECRET-2222")
    started = post(connector, "/v0/connections/drive/signin", other)
    assert started.status_code == 202
    until(
        lambda: connections_of(connector)["drive"]["state"] == "connected",
        "the sign-in",
    )
    kept = signin.registered("OTHER-ID-1111", "OTHER-SECRET-2222")
    assert keychain.read("drive") == keychain.SignIn(kept, TOKENS)
    assert signing.logins[-1] == ("drive", "OTHER-ID-1111", "OTHER-SECRET-2222")


def test_a_client_is_given_again_on_a_signed_out_connection(connector, signing):
    started = post(connector, "/v0/connections/calendar/signin", typed())
    assert started.status_code == 202
    assert keychain.read("calendar") == keychain.SignIn(TYPED_CLIENT)
    assert signing.logins == [("calendar", *TYPED)]


def test_a_problem_that_is_not_a_failed_sign_in_keeps_no_client_to_replace(
    connector, monkeypatch
):
    def locked(name):
        raise keychain.KeychainProblem("the Keychain is locked")

    monkeypatch.setattr(keychain, "read", locked)
    assert "client_kept" not in connections_of(connector)["gmail"]


def test_personal_desktop_starts_without_sample_mail_or_accounts(
    db, start, model_server, door_of_its_own, monkeypatch, tmp_path
):
    monkeypatch.setattr(connection_settings, "CONNECTIONS_PATH", tmp_path / "none.json")
    with serving(db, desktop=True) as client:
        until(lambda: start.read_ahead, "personal desktop read-ahead")
        assert start.read_ahead[0][1].personal
        start.read_ahead.clear()
        assert client.post("/v0/prepare").status_code == 204
        until(lambda: start.read_ahead, "personal chat read-ahead")
        assert start.read_ahead[0][1].personal
        assert client.get("/v0/connections").json() == {"connections": []}
        assert mcp.status() == []
        assert mail_copy.door() is None
        assert registry.get("find_emails") is None
        assert registry.get("draft_email") is not None
        refused = client.get("/v0/apps/mail/items", params={"tab": "all"})
        assert refused.status_code == 409
        assert refused.json() == {"error": "not_connected"}
        assert client.get("/v0/apps/mail/items?tab=drafts").status_code == 200


def test_mail_says_it_is_not_connected_and_its_drafts_are_still_read(
    client, monkeypatch
):
    monkeypatch.setattr(mail_copy, "door", lambda: None)
    refused = client.get("/v0/apps/mail/items", params={"tab": "all"})
    assert refused.status_code == 409
    assert refused.json() == {"error": "not_connected"}
    drafts = client.get("/v0/apps/mail/items", params={"tab": "drafts"})
    assert drafts.status_code == 200


# ---------- pictures ----------

SEES = "qwen3.5:9b-q4_K_M"  # sees pictures, uses tools
HEARS = "gemma4:e4b"  # sees and hears, uses tools
# The model server's capabilities for each model, as `/api/show` gives them.
SIGHT = {
    SPARK: ["tools", "thinking", "completion"],
    SEES: ["completion", "vision", "tools", "thinking"],
    HEARS: ["completion", "vision", "audio", "tools", "thinking"],
    "nomic-embed-text:latest": ["embedding"],
}
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 24
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 24
WEBP = b"RIFF\x1c\x00\x00\x00WEBPVP8 " + b"\x00" * 16
SVG = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'


@pytest.fixture
def sight(model_server, names, monkeypatch):
    """The model server with `SIGHT` (the returned dict: a test may change it), the
    naming calls answered apart (`names`)."""
    monkeypatch.setattr(gateway, "_primary_model", SPARK)
    capabilities = {name: list(found) for name, found in SIGHT.items()}

    def route(request):
        path = request.url.path
        if path == "/api/tags":
            listed = [{"name": name, "size": 1} for name in capabilities]
            return httpx.Response(200, json={"models": listed})
        if path == "/api/show":
            model = json.loads(request.content)["model"]
            return httpx.Response(200, json={"capabilities": capabilities[model]})
        if request.headers.get("x-assistant-purpose") == titles.PURPOSE:
            return names.handle(request)
        return model_server.handle(request)

    gateway.use_transport(httpx.MockTransport(route))
    return capabilities


@pytest.fixture
def seeing(db, start, sight, ran):
    """The app, on `sight`'s model server; Spark answers."""
    with serving(db) as client:
        yield client


def upload(client, thread_id, data, media_type="image/png"):
    headers = {} if media_type is None else {"Content-Type": media_type}
    return client.post(
        f"/v0/threads/{thread_id}/attachments", content=data, headers=headers
    )


def uploaded(client, thread_id, data=PNG, media_type="image/png"):
    answer = upload(client, thread_id, data, media_type)
    assert answer.status_code == 201
    return answer.json()["id"]


def send_pictures(client, thread_id, text, ids, client_id="c1"):
    with client.stream(
        "POST",
        f"/v0/threads/{thread_id}/messages",
        json={"text": text, "client_id": client_id, "attachments": ids},
    ) as response:
        assert response.status_code == 200
        return list(parse(response))


def kept(db, thread_id):
    folder = db.parent / "attachments" / thread_id
    return sorted(p.name for p in folder.iterdir()) if folder.exists() else []


def encoded(data):
    return base64.b64encode(data).decode()


def message_saying(chat, content):
    [found] = [m for m in chat.json["messages"] if m["content"] == content]
    return found


@pytest.mark.parametrize(
    ("data", "media_type"),
    [(PNG, "image/png"), (JPEG, "image/jpeg"), (WEBP, "image/webp")],
)
def test_a_picture_is_kept_beside_the_database_and_read_back(
    client, db, data, media_type
):
    thread_id = new_thread(client)

    answer = upload(client, thread_id, data, f"{media_type}; charset=binary")

    assert answer.status_code == 201
    saved = answer.json()
    assert saved == {
        "id": saved["id"],
        "kind": "image",
        "media_type": media_type,
        "bytes": len(data),
    }
    assert re.fullmatch("[0-9a-f]{32}", saved["id"])
    assert kept(db, thread_id) == [saved["id"]]
    got = client.get(f"/v0/threads/{thread_id}/attachments/{saved['id']}")
    assert got.status_code == 200
    assert got.content == data
    assert got.headers["content-type"] == media_type
    assert got.headers["x-content-type-options"] == "nosniff"
    assert got.headers["content-disposition"] == "inline"
    assert got.headers["cache-control"] == "no-store"  # a deleted chat's: no copy


@pytest.mark.parametrize(
    ("data", "media_type", "code"),
    [
        (PNG, "image/jpeg", 415),  # a PNG named a JPEG
        (JPEG, "image/webp", 415),
        (SVG, "image/svg+xml", 415),
        (SVG, "image/png", 415),
        (b"just some words", "text/plain", 415),
        (b"just some words", "image/png", 415),
        (PNG, None, 415),  # no type named
        (PNG + b"\x00" * api.MAX_ATTACHMENT_BYTES, "image/png", 413),
    ],
)
def test_an_upload_is_judged_by_its_own_bytes(client, db, data, media_type, code):
    thread_id = new_thread(client)
    refused = upload(client, thread_id, data, media_type)
    assert refused.status_code == code
    assert kept(db, thread_id) == []


def test_a_picture_of_the_largest_size_is_taken(client, db):
    thread_id = new_thread(client)
    data = PNG + b"\x00" * (api.MAX_ATTACHMENT_BYTES - len(PNG))
    assert upload(client, thread_id, data).status_code == 201


def test_an_upload_to_a_chat_that_is_not_there_is_404(client, db):
    assert upload(client, "nope", PNG).status_code == 404
    thread_id = new_thread(client)
    assert delete(client, thread_id).status_code == 204
    assert upload(client, thread_id, PNG).status_code == 404
    assert not (db.parent / "attachments").exists()


@pytest.mark.parametrize(
    "attachment_id",
    [
        "0" * 32,  # hex of the right length, never uploaded
        "A" * 32,
        "0" * 31,
        "..%2F..%2Fapp.db",
        "%2e%2e%2fapp.db",
        "app.db",
    ],
)
def test_a_file_that_is_not_there_is_404(client, db, monkeypatch, attachment_id):
    thread_id = new_thread(client)
    uploaded(client, thread_id)
    if not re.fullmatch("[0-9a-f]{32}", attachment_id):
        # an id an upload could not have given never reaches the disk
        def looked(*args, **kwargs):
            raise AssertionError("the disk was read")

        monkeypatch.setattr(api.files, "read", looked)
    got = client.get(f"/v0/threads/{thread_id}/attachments/{attachment_id}")
    assert got.status_code == 404


def test_a_file_is_read_back_only_from_its_own_chat(client, db):
    mine, other = new_thread(client), new_thread(client)
    picture = uploaded(client, mine)
    assert client.get(f"/v0/threads/{other}/attachments/{picture}").status_code == 404
    assert client.get(f"/v0/threads/nope/attachments/{picture}").status_code == 404


def test_a_model_that_sees_is_sent_the_pictures_on_this_turn_and_the_next(
    seeing, db, model_server
):
    gateway.set_primary_model(SEES)
    thread_id = new_thread(seeing)
    first = uploaded(seeing, thread_id, PNG)
    second = uploaded(seeing, thread_id, JPEG, "image/jpeg")
    model_server.script(reply("A cat and a dog."), reply("The cat."))

    sent = send_pictures(seeing, thread_id, "what are these?", [first, second])
    asked = whole_turn(seeing, thread_id, "which is older?", "c2")

    assert glued(sent) == "A cat and a dog." and glued(asked) == "The cat."
    this_turn, next_turn = model_server.chats
    both = [encoded(PNG), encoded(JPEG)]
    assert this_turn.json["messages"][-1] == {
        "role": "user",
        "content": "what are these?",
        "images": both,
    }
    assert message_saying(next_turn, "what are these?")["images"] == both
    assert "images" not in next_turn.json["messages"][-1]  # "which is older?"
    # the start of the request stays as it was, so the server can reuse its reading
    assert (
        next_turn.json["messages"][: len(this_turn.json["messages"])]
        == (this_turn.json["messages"])
    )


def test_a_voice_hint_keeps_the_picture_and_drops_out_of_history(seeing, model_server):
    gateway.set_primary_model(SEES)
    thread = new_thread(seeing)
    picture = uploaded(seeing, thread)
    model_server.script(reply("A dog."), reply("The ears."))
    sent = seeing.post(
        f"/v0/threads/{thread}/messages",
        json={
            "text": "What is this?",
            "client_id": "c1",
            "attachments": [picture],
            "voice_input": True,
        },
    )
    assert sent.status_code == 200
    whole_turn(seeing, thread, "How do you know?", "c2")
    first, second = model_server.chats
    user = {"role": "user", "content": "What is this?", "images": [encoded(PNG)]}
    assert first.json["messages"][-1] == {
        **user,
        "content": "What is this?\n\n" + voice.speech_instruction(),
    }
    assert message_saying(second, "What is this?") == user


def test_a_model_that_can_not_see_says_so_without_a_model_call(
    seeing, db, model_server
):
    thread_id = new_thread(seeing)
    picture = uploaded(seeing, thread_id)

    sent = send_pictures(seeing, thread_id, "", [picture])

    sentence = (
        "Spark can't see pictures. In Settings, under Model, pick one that can: "
        "Qwen 3.5, Gemma 4."
    )
    assert [m["event"] for m in sent] == ["turn", "delta", "done"]
    assert sent[1]["data"] == {"text": sentence, "ending": True}
    assert sent[2]["data"] == {"stopped": "unsupported"}
    assert model_server.chats == []
    attached = [{"id": picture, "kind": "image", "media_type": "image/png"}]
    [said] = [e for e in record.entries(thread_id, db_path=db) if e.kind == "user"]
    assert said.payload == {"text": "", "surface": "web", "attachments": attached}
    [turn] = read_thread(seeing, thread_id)["turns"]
    assert turn["stopped"] == "unsupported" and turn["ending"] == sentence
    assert (turn["user"], turn["user_attachments"]) == ("", attached)
    assert turn["parts"] == [] and turn["reply_attachments"] == []
    assert listed(seeing, thread_id)["title"] == "[picture]"
    assert engine.history(thread_id, db_path=db) == [
        {"role": "user", "content": "[picture]"},
        {"role": "assistant", "content": sentence},
    ]


def test_the_sentence_reads_back_after_the_run_is_gone(db, start, sight, ran):
    with serving(db) as first:
        thread_id = new_thread(first)
        sent = send_pictures(first, thread_id, "look", [uploaded(first, thread_id)])
    sentence = sent[1]["data"]["text"]
    assert sentence.startswith("Spark can't see pictures.")

    with serving(db) as restarted:  # a new app: no run of that turn is held
        [turn] = read_thread(restarted, thread_id)["turns"]

    assert turn["stopped"] == "unsupported" and turn["ending"] == sentence
    assert turn["parts"] == []


def test_when_no_model_sees_the_sentence_says_so(seeing, db, model_server, sight):
    for name in (SEES, HEARS):
        sight[name].remove("vision")
    thread_id = new_thread(seeing)

    sent = send_pictures(seeing, thread_id, "look", [uploaded(seeing, thread_id)])

    assert sent[1]["data"]["text"] == (
        "Spark can't see pictures. No model on this Mac can see pictures."
    )
    assert sent[-1]["data"] == {"stopped": "unsupported"}
    assert model_server.chats == []


def test_every_model_that_sees_is_named_tools_or_not(seeing, db, sight):
    sight[SEES].remove("tools")
    thread_id = new_thread(seeing)

    sent = send_pictures(seeing, thread_id, "look", [uploaded(seeing, thread_id)])

    assert sent[1]["data"]["text"] == (
        "Spark can't see pictures. In Settings, under Model, pick one that can: "
        "Qwen 3.5, Gemma 4."
    )


def test_a_picture_sent_to_a_model_that_can_not_see_is_seen_after_a_switch(
    seeing, db, model_server, start
):
    thread_id = new_thread(seeing)
    picture = uploaded(seeing, thread_id)
    send_pictures(seeing, thread_id, "what is this?", [picture])

    assert choose(seeing, SEES).status_code == 200
    until(lambda: status_of(seeing) == "ready", "the switch's warm-up")
    model_server.script(reply("A cat."))
    whole_turn(seeing, thread_id, "and now?", "c2")

    [seen] = model_server.chats
    assert seen.json["model"] == SEES
    assert message_saying(seen, "what is this?")["images"] == [encoded(PNG)]

    assert choose(seeing, SPARK).status_code == 200
    until(lambda: status_of(seeing) == "ready", "the switch back")
    model_server.script(reply("I can't see it."))
    whole_turn(seeing, thread_id, "describe it", "c3")

    blind = model_server.chats[-1]
    assert blind.json["model"] == SPARK
    assert not any("images" in m for m in blind.json["messages"])
    told = f"what is this?\n{builder.CANNOT_SEE}"
    assert message_saying(blind, told)["role"] == "user"


@pytest.mark.parametrize("bad", ["five", "unknown", "another_chats", "twice"])
def test_a_bad_list_of_pictures_is_422_and_nothing_starts(
    seeing, db, model_server, bad
):
    thread_id, other = new_thread(seeing), new_thread(seeing)
    ids = {
        "five": lambda: [uploaded(seeing, thread_id) for _ in range(5)],
        "unknown": lambda: ["0" * 32],
        "another_chats": lambda: [uploaded(seeing, other)],
        "twice": lambda: [uploaded(seeing, thread_id)] * 2,
    }[bad]()
    refused = seeing.post(
        f"/v0/threads/{thread_id}/messages",
        json={"text": "look", "client_id": "c1", "attachments": ids},
    )
    assert refused.status_code == 422
    assert refused.json() == {"error": "attachments"}
    assert user_messages(db, thread_id) == []
    assert model_server.chats == []


def test_invalid_edit_modes_never_start_a_turn(client, db, model_server):
    thread = new_thread(client)
    image = uploaded(client, thread)
    other = uploaded(client, new_thread(client))
    body = {"text": "change this", "client_id": "c1", "attachments": [image]}
    for extra in (
        {"region": [0, 0, 1, 1]},
        {"edit": True, "region": [0, 0, 1, 1.1]},
        {"edit": True, "region": [0, 0, 0, 1]},
        {"edit": True, "region": [False, 0, 1, 1]},
        {"edit": True, "attachments": [other]},
        {"edit": True, "animate": True},
        {"edit": True, "text": "  "},
        {"edit": True, "attachments": []},
        {"animate": True, "attachments": []},
        {"animate": True, "attachments": [image, uploaded(client, thread)]},
        {"animate": True, "region": [0, 0, 1, 1]},
        {"animate": True, "attachments": [other]},
        {"animate": True, "text": "x" * 4001},
    ):
        assert (
            client.post(f"/v0/threads/{thread}/messages", json=body | extra).status_code
            == 422
        )
    assert user_messages(db, thread) == []
    assert model_server.chats == []


def test_pictures_that_are_not_a_list_of_ids_are_422(client, db):
    thread_id = new_thread(client)
    for ids in ([7], "abc", {"id": "x"}):
        refused = client.post(
            f"/v0/threads/{thread_id}/messages",
            json={"text": "look", "client_id": "c1", "attachments": ids},
        )
        assert refused.status_code == 422
    assert user_messages(db, thread_id) == []


def test_four_pictures_with_no_text_make_a_message(seeing, db):
    thread_id = new_thread(seeing)
    ids = [uploaded(seeing, thread_id) for _ in range(api.MAX_ATTACHMENTS)]
    sent = send_pictures(seeing, thread_id, "  ", ids)
    assert sent[-1]["data"] == {"stopped": "unsupported"}
    [said] = [e for e in record.entries(thread_id, db_path=db) if e.kind == "user"]
    assert [a["id"] for a in said.payload["attachments"]] == ids


def test_a_chat_reads_back_the_files_of_both_sides(client, db):
    thread_id = new_thread(client)
    picture = uploaded(client, thread_id)
    attached = [{"id": picture, "kind": "image", "media_type": "image/png"}]
    turn = record.new_turn_id()
    record.append_user(thread_id, turn, "draw me a cat", surface="web", db_path=db)
    record.append_assistant(
        thread_id,
        turn,
        "Here it is.",
        stop_reason="stop",
        attachments=attached,
        db_path=db,
    )

    [read] = read_thread(client, thread_id)["turns"]

    assert read["user"] == "draw me a cat" and read["user_attachments"] == []
    assert read["parts"] == [{"type": "text", "text": "Here it is."}]
    assert read["reply_attachments"] == attached


def test_deleting_a_chat_removes_its_files_sent_or_not(seeing, db):
    thread_id = new_thread(seeing)
    sent, unsent = uploaded(seeing, thread_id), uploaded(seeing, thread_id)
    send_pictures(seeing, thread_id, "look", [sent])
    assert kept(db, thread_id) == sorted([sent, unsent])

    refused = delete(seeing, thread_id)  # something unsaved: nothing is deleted
    assert refused.status_code == 409
    assert kept(db, thread_id) == sorted([sent, unsent])

    assert delete(seeing, thread_id, "discard").status_code == 204
    assert not (db.parent / "attachments" / thread_id).exists()


def test_a_chat_deleted_after_its_save_loses_its_files(saving_client, db):
    client, distill = saving_client
    thread_id = chat_in(client, db, "pending")
    uploaded(client, thread_id)

    assert delete(client, thread_id, "save").status_code == 202
    distill.release()

    until(lambda: listed(client, thread_id) is None, "the delete")
    assert not (db.parent / "attachments" / thread_id).exists()


def paused_chat(client, db):
    thread_id = chat_in(client, db, "pending")
    conversations.retire_chat(thread_id, EARLIER, db_path=db)
    # An automatic save with no more retries left.
    assert conversations.claim_for_extraction(thread_id, db_path=db)
    conversations.extraction_failed(
        thread_id, datetime.fromisoformat(EARLIER), (), db_path=db
    )
    return thread_id


def test_paused_chat_is_still_pending_and_can_be_saved(saving_client, db):
    client, distill = saving_client
    thread_id = paused_chat(client, db)
    other = chat_in(client, db, "pending")
    for view in (listed, read_thread):
        item = view(client, thread_id)
        assert item["memory"] == "pending" and item["memory_paused"] is True
        assert "memory_paused" not in view(client, other)
    assert delete(client, thread_id).status_code == 409
    assert save(client, thread_id).status_code == 202
    try:
        until(lambda: distill.calls, "the explicit retry")
        for view in (listed, read_thread):
            item = view(client, thread_id)
            assert item["memory"] == "saving" and "memory_paused" not in item
    finally:
        distill.release()
    until(lambda: listed(client, thread_id)["memory"] == "saved", "the retry to end")
    for view in (listed, read_thread):
        assert "memory_paused" not in view(client, thread_id)


def test_paused_label_ends_on_new_input_or_discard(client, db):
    continued = paused_chat(client, db)
    discarded = paused_chat(client, db)
    said(db, continued)
    for view in (listed, read_thread):
        assert "memory_paused" not in view(client, continued)
        assert view(client, discarded)["memory_paused"] is True
    assert delete(client, discarded, "discard").status_code == 204
    assert gone(client, db, discarded)


@pytest.mark.parametrize(
    "choice,heard",
    [
        ("yes", "Reminder added: buy milk, Thursday, May 16."),
        ("no", "I didn't add that reminder."),
    ],
)
def test_a_voice_decision_has_its_own_single_spoken_receipt(
    voiced, model_server, ran, engines, choice, heard
):
    thread_id, request_id = asking(voiced, model_server, reply("Added."))
    route = f"/v0/threads/{thread_id}/decisions/{request_id}"
    body = {"answer": choice, "client_id": "approval-1"}
    with voiced.stream("POST", route, json=body) as response:
        assert response.status_code == 200
        events = list(parse(response))
    assert events[0]["event"] == "turn"
    assert events[0]["data"]["client_id"] == "approval-1"
    assert events[-1]["event"] == "done"
    with speech_of(voiced, thread_id, "approval-1") as audio:
        assert audio.status_code == 200
        parts = list(parse(audio))
    assert [m["data"]["text"] for m in parts if m["event"] == "audio"] == [heard]
    assert engines.synthesized == [heard]
    assert voiced.post(route, json=body).status_code == 409
    assert len(ran.calls) == (1 if choice == "yes" else 0)


@pytest.mark.parametrize("spoken", [True, False])
def test_approval_keeps_the_original_input_mode(
    voiced, model_server, monkeypatch, spoken
):
    seen = []
    resolve = engine.resolve_approval

    def capture(*args, **kwargs):
        seen.append(kwargs["settings"].reply_hint)
        return resolve(*args, **kwargs)

    monkeypatch.setattr(engine, "resolve_approval", capture)
    model_server.script(
        final(tool_calls=[tool_call("add_reminder", REMINDER)]), reply("Added.")
    )
    thread_id = new_thread(voiced)
    send = whole_spoken_turn if spoken else whole_turn
    messages = send(voiced, thread_id, "remind me to buy milk")
    request = messages[-2]["data"]["request_id"]
    route = f"/v0/threads/{thread_id}/decisions/{request}"
    with voiced.stream(
        "POST", route, json={"answer": "yes", "client_id": "read"}
    ) as response:
        assert list(parse(response))[-1]["event"] == "done"
    assert seen == [voice.speech_instruction() if spoken else ""]


@pytest.mark.parametrize("microphone", [True, False])
def test_approval_after_restart_uses_the_turns_input_not_the_audio_client(
    db, start, model_server, names, ran, microphone, monkeypatch
):
    model_server.script(
        final(tool_calls=[tool_call("add_reminder", REMINDER)]), reply("Added.")
    )
    with serving(db) as client:
        thread_id = new_thread(client)
        response = client.post(
            f"/v0/threads/{thread_id}/messages",
            json={
                "text": "remind me to buy milk",
                "client_id": "request",
                "voice_input": microphone,
                "speak": False,
            },
        )
        request = list(parse(response))[-2]["data"]["request_id"]

    seen = []
    resolve = engine.resolve_approval

    def capture(*args, **kwargs):
        seen.append(kwargs["settings"].reply_hint)
        return resolve(*args, **kwargs)

    monkeypatch.setattr(engine, "resolve_approval", capture)
    with serving(db) as client:
        [turn] = read_thread(client, thread_id)["turns"]
        assert turn["voice_input"] is microphone
        body = {"answer": "yes"}
        if not microphone:
            body["client_id"] = "read"
        response = client.post(
            f"/v0/threads/{thread_id}/decisions/{request}", json=body
        )
        assert list(parse(response))[-1]["event"] == "done"
        assert seen == [voice.speech_instruction() if microphone else ""]
        assert len(ran.calls) == 1


def test_vocal_gesture_cannot_bypass_first_run(db, monkeypatch):
    calls = []

    def options():
        calls.append("settings")
        return engine.Settings(first_run=True)

    def run_turn(*args, **kwargs):
        calls.append((kwargs["settings"].first_run, kwargs["voice_input"]))

    live = runs.Runs(db, speaking=lambda: True, turn_settings=options)
    monkeypatch.setattr(engine, "run_turn", run_turn)
    monkeypatch.setattr(live, "_begin", lambda run, stream: None)
    request = "Can you laugh?"
    assert runs.narration.performance(request, runs.DEFAULT_TTS)
    live.start("thread", request, "one", speak=True, voice_input=True)
    assert calls == ["settings", (True, True)]


def test_a_spoken_laugh_reaches_only_synthesis(voiced, model_server, engines):
    text = "That was a good one."
    model_server.script(reply(text))
    thread_id = new_thread(voiced)
    messages = whole_spoken_turn(
        voiced, thread_id, "Laugh and say that was a good one."
    )
    assert glued(messages) == text
    with speech_of(voiced, thread_id) as heard:
        audio = [m["data"] for m in parse(heard) if m["event"] == "audio"]
    assert engines.synthesized == ["<laugh> " + text]
    assert [piece["text"] for piece in audio] == [text]
    idle(voiced, thread_id)
    assert text_of(read_thread(voiced, thread_id)["turns"][0]) == text


def test_voice_preferences_survive_restart_and_disable_playful_preview(
    db, start, model_server, names, ran, engines
):
    switched_on(db, "voice_on")
    options = {"expressive": False, "review_voice": True}
    with serving(db, machine=VOICED) as client:
        until(lambda: voice_state(client) == "ready", "voice load")
        with client.stream("POST", "/v0/voice/preview?playful=true") as response:
            assert response.status_code == 200
            list(parse(response))
        assert engines.synthesized[0].startswith("<chuckle>")
        engines.synthesized.clear()
        assert client.put("/v0/settings", json=options).status_code == 200
        for key in options:
            assert client.put("/v0/settings", json={key: "yes"}).status_code == 422
    with serving(db, machine=VOICED) as client:
        until(lambda: voice_state(client) == "ready", "voice reload")
        saved = client.get("/v0/settings").json()
        assert {key: saved[key] for key in options} == options
        with client.stream("POST", "/v0/voice/preview?playful=true") as response:
            assert response.status_code == 200
            list(parse(response))
        assert engines.synthesized
        assert all("<" not in line for line in engines.synthesized)


@pytest.mark.parametrize("broken", ["listen", "speak"])
def test_one_failing_voice_engine_does_not_disable_the_other(
    voice_off, engines, monkeypatch, broken
):
    def fail():
        raise RuntimeError("engine unavailable")

    target = voice.stt if broken == "listen" else voice.tts
    monkeypatch.setattr(target, "_warm_blocking", fail)
    switch(voice_off, "voice", True)
    until(lambda: voice_state(voice_off) == "ready", "one voice engine to load")
    capabilities = voice_off.get("/v0/voice").json()
    assert capabilities["listen"] is (broken != "listen")
    assert capabilities["speak"] is (broken != "speak")
    assert transcribed(voice_off).status_code == (409 if broken == "listen" else 200)
    with preview_of(voice_off) as preview:
        assert preview.status_code == (409 if broken == "speak" else 200)
        preview.read()


def test_direct_gesture_uses_local_voice_and_keeps_clean_history(voiced, engines):
    thread = new_thread(voiced)
    events = whole_spoken_turn(voiced, thread, "Can you laugh for me?")
    assert glued(events) == "Ha ha!"
    with speech_of(voiced, thread) as heard:
        list(parse(heard))
    assert engines.synthesized == ["<laugh> Ha ha!"]
    idle(voiced, thread)
    assert text_of(read_thread(voiced, thread)["turns"][0]) == "Ha ha!"
