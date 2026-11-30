"""The window's old path (gui/legacy_chat.py, ASSISTANT_LOOP=legacy), pinned.

`respond` and `respond_resume` are stand-ins that record how they were called; the
record is a scratch database. Acceptance item 9.
"""

from functools import partial

import pytest

from assistant import surface
from assistant.agent import engine
from assistant.conversations import record
from assistant.conversations import store as conversations
from assistant.events import Event
from assistant.gui import legacy_chat, turn_view


@pytest.fixture
def db(tmp_path):
    return tmp_path / "app.db"


@pytest.fixture
def old_path(db, monkeypatch):
    """The old path wired to a scratch database, with stand-ins for `respond` and
    `respond_resume`, and the turn loop forbidden."""
    monkeypatch.setattr(surface, "LOOP", "legacy")
    for name in ("ensure_current_thread", "get_thread", "set_current", "start_new"):
        monkeypatch.setattr(
            conversations, name, partial(getattr(conversations, name), db_path=db)
        )
    for name in ("add_exchange", "history"):
        monkeypatch.setattr(engine, name, partial(getattr(engine, name), db_path=db))
    monkeypatch.setattr(record, "messages", partial(record.messages, db_path=db))
    monkeypatch.setattr(legacy_chat, "capture", lambda *a, **k: None)
    # no file list from the default store
    monkeypatch.setattr(turn_view, "_choices", list)

    def no_loop(*args, **kwargs):
        raise AssertionError("the old path called the turn loop")

    monkeypatch.setattr(engine, "run_turn", no_loop)
    monkeypatch.setattr(engine, "resolve_approval", no_loop)
    calls = {"respond": [], "resume": []}
    script: list = []

    def respond(text, history, **kwargs):
        calls["respond"].append({"text": text, "history": list(history), **kwargs})
        yield from script.pop(0)

    def respond_resume(state, name, args, approved, **kwargs):
        calls["resume"].append(
            {"state": state, "name": name, "args": args, "approved": approved, **kwargs}
        )
        yield from script.pop(0)

    monkeypatch.setattr(legacy_chat, "respond", respond)
    monkeypatch.setattr(legacy_chat, "respond_resume", respond_resume)
    return calls, script


def answered(text):
    return [
        Event("status", "Writing a reply…"),
        Event("route", data={"route": "local", "label": "chat", "confidence": 0.9}),
        Event("delta", text=text),
        Event("timing", data={"total_ms": 12}),
        Event("done", text=text, data={"label": "chat", "model": "m"}),
    ]


def run(handler):
    frames = list(handler)
    assert frames
    return frames


def test_a_message_calls_respond_as_today_and_is_saved_through_add_exchange(
    db, old_path
):
    calls, script = old_path
    script += [answered("Hello there."), answered("Thursday.")]

    first = run(legacy_chat.chat_fn({"text": " hi "}, [], [], {}, {}, None))
    kept = first[-1][2]  # clean_state after the turn
    second = run(
        legacy_chat.chat_fn({"text": "/claude when?"}, first[-1][1], kept, {}, {}, None)
    )

    assert calls["respond"] == [
        {"text": "hi", "history": [], "force_escalate": False, "use_memory": True},
        {
            "text": "when?",
            "history": [
                {"role": "user", "content": "hi"},
                {"role": "assistant", "content": "Hello there."},
            ],
            "force_escalate": True,
            "use_memory": True,
        },
    ]
    thread_id = conversations.current_thread_id(db_path=db)
    assert engine.history(thread_id) == [
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": "Hello there."},
        {"role": "user", "content": "when?"},
        {"role": "assistant", "content": "Thursday."},
    ]
    assert second[-1][1][-1]["content"].startswith("Thursday.")


def test_an_approval_goes_through_respond_resume_with_the_kept_state(db, old_path):
    calls, script = old_path
    pause = Event(
        "approval_request",
        "add_reminder",
        {
            "state": [{"role": "user", "content": "remind me"}],
            "args": {"text": "call Dana", "date": "2024-05-16"},
            "tainted": True,
            "resume": {"steps": 1},
        },
    )
    script += [[Event("status", "Working on it…"), pause], answered("Reminder set.")]

    asked = run(legacy_chat.chat_fn({"text": "remind me"}, [], [], {}, {}, None))
    pending = asked[-1][8]
    assert "Approval needed" in asked[-1][1][-1]["content"]
    done = run(legacy_chat.approve_click(pending))

    assert calls["resume"] == [
        {
            "state": [{"role": "user", "content": "remind me"}],
            "name": "add_reminder",
            "args": {"text": "call Dana", "date": "2024-05-16"},
            "approved": True,
            "tainted": True,
            "resume": {"steps": 1},
        }
    ]
    assert done[-1][1][-1]["content"].startswith("Reminder set.")
    assert done[-1][8] is None
    thread_id = conversations.current_thread_id(db_path=db)
    assert engine.history(thread_id) == [
        {"role": "user", "content": "remind me"},
        {"role": "assistant", "content": "Reminder set."},
    ]


def test_resume_draws_the_thread_from_the_record_and_keeps_the_models_history(
    db, old_path
):
    thread_id = conversations.create_thread(db_path=db)
    turn = record.new_turn_id()
    record.append_user(thread_id, turn, "hi", surface="gui", db_path=db)
    record.append_assistant(thread_id, turn, "Hello.", stop_reason="stop", db_path=db)

    frame = legacy_chat.resume_chat(thread_id)

    shown = [
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": "Hello."},
    ]
    assert frame[1] == shown == frame[2]
    assert conversations.current_thread_id(db_path=db) == thread_id
