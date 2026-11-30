"""What every surface shares (src/assistant/surface.py): the loop switch, starting up,
reading ahead, finishing a turn in the background, and the paid-model command.

Against the scripted model server and a scratch database; `respond` is always a
stand-in. Acceptance item 10 (and the record side of item 6).
"""

import importlib
import logging
import sqlite3
import threading
import time
from datetime import UTC, datetime

import pytest

from assistant import surface
from assistant.agent import engine
from assistant.conversations import record
from assistant.conversations import store as conversations
from assistant.events import Event


@pytest.fixture
def db(tmp_path):
    return tmp_path / "app.db"


def eventually(check, what: str, seconds: float = 5) -> None:
    """Wait for `check()` to hold; every wait in these tests has a timeout."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if check():
            return
        time.sleep(0.01)
    raise AssertionError(f"{what} did not happen within {seconds} s")


def read_aheads(model_server):
    return [r for r in model_server.requests if r.purpose == "read_ahead"]


def old_turn(db, thread_id, question, answer):
    """A turn stored the way the code before the record stored it: two rows in the old
    `conversation_messages` table (the thread's row is made by the caller)."""
    stamp = datetime.now(UTC).isoformat()
    with sqlite3.connect(db) as con:
        con.execute(
            "CREATE TABLE IF NOT EXISTS conversation_messages ("
            " id INTEGER PRIMARY KEY AUTOINCREMENT, thread_id TEXT NOT NULL,"
            " role TEXT NOT NULL, content TEXT NOT NULL, created_at TEXT NOT NULL)"
        )
        for role, content in (("user", question), ("assistant", answer)):
            con.execute(
                "INSERT INTO conversation_messages "
                "(thread_id, role, content, created_at) VALUES (?, ?, ?, ?)",
                (thread_id, role, content, stamp),
            )


# ---------- the switch ----------


def test_the_loop_is_the_engine_unless_the_setting_says_legacy():
    assert surface._loop_from(None) == "engine"
    assert surface._loop_from("") == "engine"
    assert surface._loop_from(" legacy ") == "legacy"
    assert surface._loop_from("engine") == "engine"


def test_an_unknown_loop_fails_at_import_naming_both_values(monkeypatch):
    monkeypatch.setenv("ASSISTANT_LOOP", "fast")
    try:
        with pytest.raises(ValueError, match="'engine' or 'legacy'") as failed:
            importlib.reload(surface)
        assert "fast" in str(failed.value)
    finally:
        monkeypatch.delenv("ASSISTANT_LOOP")
        importlib.reload(surface)
    assert surface.LOOP == "engine"


def test_the_settings_carry_the_thinking_value_of_now(monkeypatch):
    assert surface.thinking == "off"  # the owner's rule: on only if it stays fast
    monkeypatch.setattr(surface, "thinking", "high")
    assert surface.settings() == engine.Settings(thinking="high")


# ---------- starting ----------


def test_start_carries_old_rows_once_and_reads_ahead_once(model_server, db, caplog):
    thread_id = conversations.create_thread(db_path=db)
    old_turn(db, thread_id, "when is the dentist?", "Tuesday at nine.")
    caplog.set_level(logging.INFO, logger="assistant.surface")

    surface.start(thread_id, db_path=db)
    eventually(lambda: len(read_aheads(model_server)) == 2, "the start's two readings")
    surface.start(thread_id, db_path=db)  # a second start adds nothing to the record
    eventually(lambda: len(read_aheads(model_server)) == 4, "the second start's two")

    shown = [(m.role, m.content) for m in record.messages(thread_id, db_path=db)]
    assert shown == [
        ("user", "when is the dentist?"),
        ("assistant", "Tuesday at nine."),
    ]
    said = [r.getMessage() for r in caplog.records]
    assert sum("carried the old stored messages" in s for s in said) == 1
    assert (
        sum(f"answering with the engine loop; conversations in {db}" in s for s in said)
        == 2
    )
    # each start read ahead twice, in this order, with the thinking of now: the part
    # every request begins with (a new chat starts from there), then that thread
    common, thread = read_aheads(model_server)[:2]
    assert common.lane == thread.lane == "background"
    assert common.json["think"] is thread.json["think"] is False
    assert [m["role"] for m in common.json["messages"]] == ["system"]
    assert "Tuesday at nine." in str(thread.json["messages"])
    assert thread.json["messages"][0] == common.json["messages"][0]


def test_start_with_no_thread_reads_only_the_common_part_ahead(model_server, db):
    surface.start(db_path=db)
    eventually(lambda: read_aheads(model_server), "the read-ahead")
    time.sleep(0.2)  # nothing else follows

    [common] = read_aheads(model_server)
    assert [m["role"] for m in common.json["messages"]] == ["system"]


def test_start_on_the_old_path_reads_nothing_ahead(model_server, db, monkeypatch):
    monkeypatch.setattr(surface, "LOOP", "legacy")
    started = []
    monkeypatch.setattr(surface, "_in_background", lambda *a: started.append(a))

    surface.start(None, db_path=db)

    assert started == []
    assert read_aheads(model_server) == []


def test_start_returns_when_the_model_server_refuses_the_connection(db, monkeypatch):
    # No model_server fixture: the conftest transport refuses every connection.
    ran = threading.Event()
    outcome = []
    real = engine.read_ahead

    def watched(*args, **kwargs):
        try:
            outcome.append(real(*args, **kwargs))
        finally:
            ran.set()

    monkeypatch.setattr(engine, "read_ahead", watched)

    surface.start(None, db_path=db)

    assert ran.wait(5), "the read-ahead never ran"
    assert outcome == [False]  # failed quietly, on its own thread


# ---------- after the answer ----------


def test_finish_in_background_reads_the_stream_to_its_end():
    ended = threading.Event()

    def stream():
        yield Event("compaction", "summarised")
        ended.set()

    surface.finish_in_background(stream())

    assert ended.wait(5)


def test_finish_in_background_survives_a_stream_that_raises(caplog):
    caplog.set_level(logging.ERROR, logger="assistant.surface")

    def stream():
        yield Event("compaction", "summarised")
        raise RuntimeError("the summary broke")

    surface.finish_in_background(stream())

    eventually(
        lambda: any("after the answer" in r.getMessage() for r in caplog.records),
        "the logged failure",
    )


# ---------- the paid-model command ----------


@pytest.fixture
def paid(monkeypatch):
    """A stand-in for `respond`: records each call and answers like the escalate path."""
    calls = []

    def respond(text, history, **kwargs):
        calls.append({"text": text, "history": history, **kwargs})
        yield Event("status", "Asking Claude…")
        yield Event(
            "route",
            "route=escalate",
            {"route": "escalate", "label": "escalate", "confidence": 1.0},
        )
        yield Event("delta", text="Paid ")
        yield Event("delta", text="answer.")
        yield Event("timing", data={"generate_ms": 5, "total_ms": 6})
        yield Event(
            "done", text="Paid answer.", data={"label": "escalate", "model": "claude-x"}
        )

    monkeypatch.setattr(surface._RESP, "respond", respond)
    return calls


def seed(db, thread_id, pairs):
    for question, answer in pairs:
        turn_id = record.new_turn_id()
        record.append_user(thread_id, turn_id, question, surface="gui", db_path=db)
        record.append_assistant(
            thread_id, turn_id, answer, stop_reason="stop", db_path=db
        )


def test_the_paid_command_passes_events_on_and_records_the_exchange(db, paid):
    seed(db, "t1", [("hi", "Hello.")])

    events = list(
        surface.ask_paid_model("t1", "explain tides", surface="cli", db_path=db)
    )

    assert [e.kind for e in events] == [
        "status",
        "route",
        "delta",
        "delta",
        "timing",
        "done",
    ]
    assert paid == [
        {
            "text": "explain tides",
            "history": [
                {"role": "user", "content": "hi"},
                {"role": "assistant", "content": "Hello."},
            ],
            "force_escalate": True,
        }
    ]
    assert engine.history("t1", db_path=db)[-2:] == [
        {"role": "user", "content": "explain tides"},
        {"role": "assistant", "content": "Paid answer."},
    ]
    notes = [
        (e.payload["what"], e.payload["data"])
        for e in record.entries("t1", db_path=db)
        if e.kind == "note"
    ]
    assert notes == [("answered_by", {"model": "claude-x"})]
    assert record.entries("t1", db_path=db)[-3].payload["surface"] == "cli"


def test_the_paid_command_on_a_busy_thread_says_so_and_records_nothing(
    db, paid, monkeypatch, caplog
):
    monkeypatch.setattr(surface, "settings", lambda: engine.Settings(turn_seconds=0.2))
    held = engine._thread_lock("t1")
    assert held.acquire(timeout=1)
    try:
        events = list(
            surface.ask_paid_model("t1", "explain tides", surface="gui", db_path=db)
        )
    finally:
        held.release()

    assert [e.kind for e in events][-2:] == ["status", "done"]
    assert events[-2].text == surface.NOT_SAVED
    assert record.entries("t1", db_path=db) == []
    assert any("not recorded" in r.getMessage() for r in caplog.records)


def test_the_paid_command_records_nothing_when_its_stream_ends_without_done(
    db, monkeypatch
):
    def respond(text, history, **kwargs):
        yield Event("delta", text="Half")

    monkeypatch.setattr(surface._RESP, "respond", respond)

    events = list(
        surface.ask_paid_model("t1", "explain tides", surface="gui", db_path=db)
    )

    assert [e.kind for e in events] == ["delta"]
    assert record.entries("t1", db_path=db) == []
