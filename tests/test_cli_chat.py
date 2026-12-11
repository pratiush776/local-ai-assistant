"""The command-line chat (src/assistant/__init__.py) with its input scripted.

The loop runs against the scripted model server with a scratch database; tools are
stubbed; the paid model's client is a stand-in (tests/fake_claude.py).
"""

import _thread
import threading
from collections import deque
from functools import partial

import httpx
import pytest
from fake_claude import Answer, FakeClaude
from fake_model_server import Stalled, final, piece, reply, tool_call

import assistant
from assistant import surface
from assistant.agent import engine
from assistant.conversations import record
from assistant.conversations import store as conversations
from assistant.events import MODEL_BUSY_TAIL
from assistant.models import claude
from assistant.tools import registry
from assistant.tools.tool import ToolResult

REMIND = tool_call("add_reminder", {"text": "call Dana", "date": "2024-05-16"})
READ_AHEAD_REPLY = reply("Ok", done_reason="length", output_tokens=1)


@pytest.fixture
def db(tmp_path):
    return tmp_path / "app.db"


@pytest.fixture
def cli(db, monkeypatch):
    """The command-line chat on a scratch database: `typed` is what the user types
    next, `ran` what the tools ran, `traces` what was captured, `paid` the paid model's
    stand-in (an unscripted paid call fails the test)."""
    state = {
        "typed": deque(),
        "ran": [],
        "traces": [],
        "prompts": [],
        "paid": FakeClaude(),
    }
    monkeypatch.setattr(claude, "client", state["paid"])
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
        lambda text, events, thread_id: state["traces"].append((text, events)),
    )

    def typed(prompt=""):
        state["prompts"].append(prompt)
        return state["typed"].popleft()

    monkeypatch.setattr("builtins.input", typed)

    def execute(name, args):
        state["ran"].append((name, args))
        return ToolResult(f"{name} ok")

    monkeypatch.setattr(registry, "run", execute)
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
                    reply("Dana is on your list."),  # after the yes: dropped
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
    # the receipt was the confirmation: the turn showed no text
    assert engine.history(thread_id, db_path=db) == [
        {"role": "user", "content": "remind me to call Dana"},
    ]
    assert conversations.current_thread_id(db_path=db) == window_thread
    assert any("Add reminder? [y/N]" in p for p in cli["prompts"])
    out = capsys.readouterr().out
    assert "→ list_reminders" in out and "Dana is on your list." not in out
    # the question in the tool's words, as the window and the web app show it
    assert (
        "Add this reminder?\n  Reminder: call Dana\n  When: Thursday, May 16\n" in out
    )
    [(text, events)] = cli["traces"]  # one trace for the whole turn, both parts
    assert text == "remind me to call Dana"
    assert [e.kind for e in events].count("approval_request") == 1
    assert events[-1].kind == "done"
    assert events[-1].data["spoken"] == "Reminder added: call Dana, Thursday, May 16."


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
    model_server, db, cli, monkeypatch, capsys
):
    monkeypatch.setattr(claude, "MODEL", "claude-x")
    cli["paid"].script(Answer(["Tides follow ", "the moon."]))
    model_server.script(*[by_purpose([reply("Hello."), reply("Still the moon.")])] * 8)
    cli["typed"] += ["hi", "/escalate", "why tides?", "and again?", "/quit"]

    assistant.chat()

    [sent] = cli["paid"].calls
    assert sent["messages"] == [
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": "Hello."},
        {"role": "user", "content": "why tides?"},
    ]
    [thread_id] = cli_threads(db)
    assert engine.history(thread_id, db_path=db)[2:] == [
        {"role": "user", "content": "why tides?"},
        {"role": "assistant", "content": "Tides follow the moon."},
        {"role": "user", "content": "and again?"},
        {"role": "assistant", "content": "Still the moon."},
    ]
    notes = [
        e.payload for e in record.entries(thread_id, db_path=db) if e.kind == "note"
    ]
    assert {"what": "answered_by", "data": {"model": "claude-x"}} in notes
    # the local model answered the two other messages, and nothing of the paid one
    answering = [r for r in model_server.chats if r.purpose != "read_ahead"]
    assert [r.purpose for r in answering] == ["agent_step", "agent_step"]
    out = capsys.readouterr().out
    assert "next message will go to Claude" in out and "Asking Claude…" in out
    assert "Tides follow the moon." in out and "model=claude-x" in out
    texts = [text for text, _ in cli["traces"]]
    assert texts == ["hi", "why tides?", "and again?"]  # one trace per message


def test_a_paid_call_that_fails_prints_the_busy_tail_and_keeps_it(db, cli, capsys):
    cli["paid"].script(
        Answer(["Tides "], fails=httpx.ReadTimeout("dropped mid-answer"))
    )
    cli["typed"] += ["/escalate", "why tides?", "/quit"]

    assistant.chat()

    [thread_id] = cli_threads(db)
    assert engine.history(thread_id, db_path=db) == [
        {"role": "user", "content": "why tides?"},
        {"role": "assistant", "content": "Tides " + MODEL_BUSY_TAIL},
    ]
    assert MODEL_BUSY_TAIL.strip() in capsys.readouterr().out
