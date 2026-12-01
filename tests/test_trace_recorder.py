"""The turn -> trace recorder. The record has the turn loop's shape: the answer, every
tool step in full, every model call's record, the totals `done` carries and the model
that answered. And a trace failure must NEVER propagate — on the GUI, capture runs next
to the chat-history save, so a raising trace would discard the turn."""

import json

from assistant.events import Event
from assistant.trace import recorder

REMOVED = {"route", "label", "retrieved", "kept", "not_found", "memory_recall"}
SPARK = "maternion/spark-x2.6:4b"


def _loop_turn() -> list[Event]:
    """What one turn of the turn loop emits: a look-up, two model calls, the citations
    and `done` with the turn's totals (which name no model)."""
    first = {"id": "c1", "turn_id": "turn-1", "model": SPARK, "purpose": "agent_step"}
    second = {"id": "c2", "turn_id": "turn-1", "model": SPARK, "purpose": "agent_step"}
    return [
        Event("model_call", data=first),
        Event("tool_call", text="search_knowledge", data={"args": {"query": "copay"}}),
        Event(
            "tool_result",
            text="search_knowledge",
            data={"result": "Your copay is $20 [memory:7]", "ms": 12},
        ),
        Event("delta", text="Your copay is $20."),
        Event("model_call", data=second),
        Event("citations", text="Sources: memory:7", data={"ids": ["memory:7"]}),
        Event(
            "done",
            text="Your copay is $20.",
            data={
                "steps": 2,
                "model_ms": 900,
                "tools_ms": 12,
                "input_tokens": 2700,
                "output_tokens": 27,
                "stop_reason": "stop",
                "cut_off": False,
            },
        ),
    ]


def _without_id_and_time(rec: dict) -> dict:
    return {k: v for k, v in rec.items() if k not in ("turn_id", "ts")}


def test_a_turn_of_the_loop_folds_into_one_record():
    events = _loop_turn()
    rec = recorder.record_turn("what is my copay?", events)

    assert rec["query"] == "what is my copay?"
    assert rec["answer"] == "Your copay is $20."
    assert rec["steps"] == [
        {"type": "call", "tool": "search_knowledge", "args": {"query": "copay"}},
        {
            "type": "result",
            "tool": "search_knowledge",
            "result": "Your copay is $20 [memory:7]",
        },
    ]
    assert rec["model_calls"] == [events[0].data, events[4].data]
    assert rec["turn_id"] == "turn-1"  # the id its model calls were labelled with
    assert rec["citations"] == ["memory:7"]
    assert rec["timings_ms"] == {"model_ms": 900, "tools_ms": 12}
    assert rec["tokens"] == {
        "steps": 2,
        "input_tokens": 2700,
        "output_tokens": 27,
        "stop_reason": "stop",
        "cut_off": False,
    }
    assert rec["model"] == SPARK  # `done` names none: the one its calls name
    assert not REMOVED & set(rec)


def test_the_model_is_the_last_one_the_calls_name():
    events = [
        Event("model_call", data={"id": "c1", "model": "first:1b"}),
        Event("model_call", data={"id": "c2", "model": "second:2b"}),
        Event("model_call", data={"id": "c3"}),
        Event("done", text="a", data={"steps": 3}),
    ]
    assert recorder.record_turn("q", events)["model"] == "second:2b"


def test_a_paid_model_turn_names_the_model_done_names():
    events = [
        Event("status", "Asking Claude…"),
        Event("delta", "Tides follow the moon."),
        Event(
            "done",
            text="Tides follow the moon.",
            data={
                "model": "claude-haiku-5-5",
                "input_tokens": 40,
                "output_tokens": 7,
                "total_ms": 812,
            },
        ),
    ]
    rec = recorder.record_turn("explain tides", events)

    assert rec["model"] == "claude-haiku-5-5"
    assert rec["answer"] == "Tides follow the moon."
    assert rec["model_calls"] == [] and rec["steps"] == []
    assert rec["timings_ms"] == {"total_ms": 812}
    assert rec["tokens"] == {"input_tokens": 40, "output_tokens": 7}
    assert len(rec["turn_id"]) == 12  # no model call to take an id from


def test_an_event_kind_the_recorder_does_not_know_changes_nothing():
    events = _loop_turn()
    unknown = [
        Event("route", data={"route": "local", "label": "fact"}),  # the retired kinds
        Event("timing", data={"route_ms": 3, "total_ms": 9}),
        Event("retrieval", data={"chunks": [{"id": "c9"}]}),
        Event("memory_recall", data={"facts": ["x"]}),
        Event("something_new", text="?", data={"model": "other:1b"}),
    ]
    plain = recorder.record_turn("q", events)
    noisy = recorder.record_turn(
        "q", unknown[:2] + events[:3] + unknown[2:] + events[3:]
    )

    assert _without_id_and_time(noisy) == _without_id_and_time(plain)
    assert noisy["turn_id"] == plain["turn_id"] == "turn-1"


def test_a_turn_with_no_model_call_still_gets_an_id_and_an_empty_list():
    rec = recorder.record_turn("q", [Event("done", text="a", data={})])
    assert rec["model_calls"] == [] and len(rec["turn_id"]) == 12
    assert rec["model"] is None


def test_capture_writes_one_line_and_nothing_else(monkeypatch, tmp_path):
    monkeypatch.setattr(recorder, "TRACE_DIR", tmp_path / "traces")

    rec = recorder.capture("what is my copay?", _loop_turn())

    [written] = list((tmp_path / "traces").iterdir())
    assert written.name.endswith(".jsonl") and len(written.name) == len(
        "2024-05-15.jsonl"
    )
    [line] = written.read_text().splitlines()
    assert json.loads(line) == rec
    assert recorder.find_turn("turn-1") == rec


def test_capture_never_propagates(monkeypatch):
    # A trace-sink failure is swallowed (logged), so the caller can still persist chat history.
    def boom(_rec):
        raise OSError("disk full")

    monkeypatch.setattr(recorder, "write_trace", boom)
    out = recorder.capture("q", [Event("done", text="a", data={})])  # must not raise
    assert isinstance(out, dict)


def test_capture_never_propagates_a_fold_failure():
    # Even events the recorder cannot read (a citations event without its ids).
    out = recorder.capture("q", [Event("citations", data={})])
    assert out == {}
