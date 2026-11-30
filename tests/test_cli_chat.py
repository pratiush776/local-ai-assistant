"""The command-line chat (src/assistant/__init__.py) with its input scripted, on the
turn loop and on the old path. Acceptance item 11.

The loop runs against the scripted model server with a scratch database; tools are
stubbed; `respond` is a stand-in.
"""

import _thread
import importlib
import threading
from collections import deque
from functools import partial

import pytest
from fake_model_server import Stalled, final, piece, reply, tool_call

import assistant
from assistant import surface
from assistant.agent import engine, loop
from assistant.conversations import record
from assistant.conversations import store as conversations
from assistant.events import Event

respond_module = importlib.import_module("assistant.respond")

REMIND = tool_call("add_reminder", {"text": "call Dana", "date": "2024-05-16"})
READ_AHEAD_REPLY = reply("Ok", done_reason="length", output_tokens=1)


@pytest.fixture
def db(tmp_path):
    return tmp_path / "app.db"


@pytest.fixture
def cli(db, monkeypatch):
    """The command-line chat on the loop, on a scratch database: `typed` is what the
    user types next, `ran` what the tools ran, `traces` what was captured."""
    state = {"typed": deque(), "ran": [], "traces": [], "prompts": []}
    monkeypatch.setattr(surface, "LOOP", "engine")
    monkeypatch.setattr(assistant.gateway, "keep_loaded", lambda: None)
    for name in ("create_thread", "start_new", "set_current", "ensure_current_thread"):
        # every store call the chat could make lands in this test's database, so one
        # that should not be made (moving the window's current thread) is seen
        monkeypatch.setattr(
            conversations, name, partial(getattr(conversations, name), db_path=db)
        )
    for name in ("run_turn", "resolve_approval"):
        monkeypatch.setattr(engine, name, partial(getattr(engine, name), db_path=db))
    monkeypatch.setattr(surface, "start", partial(surface.start, db_path=db))
    monkeypatch.setattr(
        surface, "ask_paid_model", partial(surface.ask_paid_model, db_path=db)
    )
    monkeypatch.setattr(
        assistant,
        "capture",
        lambda text, events: state["traces"].append((text, events)),
    )

    def typed(prompt=""):
        state["prompts"].append(prompt)
        return state["typed"].popleft()

    monkeypatch.setattr("builtins.input", typed)

    def execute(name, args):
        state["ran"].append((name, args))
        return f"{name} ok"

    monkeypatch.setattr(loop, "_execute", execute)

    def no_paid_call(*args, **kwargs):
        raise AssertionError("respond was called")

    monkeypatch.setattr(respond_module, "respond", no_paid_call)
    started = []

    def tracked(target, *args):
        thread = threading.Thread(target=target, args=args, daemon=True)
        thread.start()
        started.append(thread)

    monkeypatch.setattr(surface, "_in_background", tracked)
    yield state
    for thread in started:  # nothing of this test reaches the next one's model server
        thread.join(5)


def by_purpose(answers):
    """The turn's calls answered from `answers`; a read-ahead with its one token."""
    answers = deque(answers)

    def answer(seen):
        return READ_AHEAD_REPLY if seen.purpose == "read_ahead" else answers.popleft()

    return answer


def cli_threads(db):
    return [
        t.thread_id
        for t in conversations.list_threads(db_path=db)
        if any(
            e.kind == "user" and e.payload["surface"] == "cli"
            for e in record.entries(t.thread_id, db_path=db)
        )
    ]


def test_a_turn_with_a_tool_and_an_approved_write_then_quit(
    model_server, db, cli, capsys
):
    window_thread = conversations.start_new(db_path=db)
    model_server.script(
        *[
            by_purpose(
                [
                    final(tool_calls=[tool_call("list_reminders", {})]),
                    final(tool_calls=[REMIND]),
                    reply("Done: reminder set."),
                ]
            )
        ]
        * 6
    )
    cli["typed"] += ["remind me to call Dana", "y", "/quit"]

    assistant.chat()

    assert cli["ran"] == [
        ("list_reminders", {}),
        ("add_reminder", {"text": "call Dana", "date": "2024-05-16"}),
    ]
    [thread_id] = cli_threads(db)
    assert engine.history(thread_id, db_path=db) == [
        {"role": "user", "content": "remind me to call Dana"},
        {"role": "assistant", "content": "Done: reminder set."},
    ]
    assert conversations.current_thread_id(db_path=db) == window_thread
    assert any("approve add_reminder" in p for p in cli["prompts"])
    out = capsys.readouterr().out
    assert "→ list_reminders" in out and "Done: reminder set." in out
    [(text, events)] = cli["traces"]  # one trace for the whole turn, both parts
    assert text == "remind me to call Dana"
    assert [e.kind for e in events].count("approval_request") == 1
    assert events[-1].kind == "done"


def test_ctrl_c_mid_answer_records_the_turn_as_stopped_and_the_prompt_returns(
    model_server, db, cli, capsys
):
    stalled = Stalled(before=piece("The forecast is "))
    model_server.script(*[by_purpose([stalled, reply("Hello again.")])] * 6)

    def press_ctrl_c():
        if stalled.stalled.wait(5):
            _thread.interrupt_main()  # what Ctrl-C does: KeyboardInterrupt in the main thread

    presser = threading.Thread(target=press_ctrl_c, daemon=True)
    cli["typed"] += ["forecast?", "hello", "/quit"]
    presser.start()

    assistant.chat()

    presser.join(5)
    assert stalled.closed.wait(5)
    [thread_id] = cli_threads(db)
    assert engine.history(thread_id, db_path=db) == [
        {"role": "user", "content": "forecast?"},
        {"role": "assistant", "content": "The forecast is "},
        {"role": "user", "content": "hello"},
        {"role": "assistant", "content": "Hello again."},
    ]
    stops = [
        e.payload["data"].get("stopped")
        for e in record.entries(thread_id, db_path=db)
        if e.kind == "note" and e.payload["what"] == "cleared"
    ]
    assert stops == ["cancelled", None]
    assert "· stopped" in capsys.readouterr().out
    assert cli["prompts"].count("\nyou › ") == 3  # the prompt came back after Ctrl-C


def test_escalate_sends_the_next_message_through_the_paid_command(
    model_server, db, cli, monkeypatch
):
    asked = []

    def respond(text, history, **kwargs):
        asked.append((text, kwargs))
        yield Event("delta", text="Tides follow the moon.")
        yield Event("timing", data={"total_ms": 3})
        yield Event("done", text="Tides follow the moon.", data={"model": "claude-x"})

    monkeypatch.setattr(respond_module, "respond", respond)
    cli["typed"] += ["/escalate", "why tides?", "/quit"]

    assistant.chat()

    assert asked == [("why tides?", {"force_escalate": True})]
    [thread_id] = cli_threads(db)
    notes = [
        e.payload for e in record.entries(thread_id, db_path=db) if e.kind == "note"
    ]
    assert notes == [{"what": "answered_by", "data": {"model": "claude-x"}}]
    assert model_server.chats == [] or all(
        r.purpose == "read_ahead" for r in model_server.chats
    )


def test_the_old_path_calls_respond_as_today(db, cli, monkeypatch):
    monkeypatch.setattr(surface, "LOOP", "legacy")
    calls = []

    def respond(text, history, **kwargs):
        calls.append((text, list(history), kwargs))
        yield Event("delta", text="Hello.")
        yield Event("timing", data={"total_ms": 3})
        yield Event("done", text="Hello.", data={"model": "m"})

    monkeypatch.setattr(assistant, "respond", respond)

    def no_loop(*args, **kwargs):
        raise AssertionError("the old path called the turn loop")

    monkeypatch.setattr(engine, "run_turn", no_loop)
    cli["typed"] += ["hi", "/escalate", "and you?", "/quit"]

    assistant.chat()

    assert calls == [
        ("hi", [], {"force_escalate": False, "use_memory": True}),
        (
            "and you?",
            [
                {"role": "user", "content": "hi"},
                {"role": "assistant", "content": "Hello."},
            ],
            {"force_escalate": True, "use_memory": True},
        ),
    ]
    assert conversations.list_threads(db_path=db) == []
