"""The turn -> trace recorder. Two guarantees the audit found unguarded: the save path must
survive the fact-path retrieval event shape, and a trace failure must NEVER propagate — on the
GUI, capture runs next to the chat-history save, so a raising trace would discard the turn."""

from assistant.respond import Event
from assistant.trace import recorder


def _fact_events():
    """What a grounded fact turn emits: a route, a retrieval event whose chunks are the KEPT
    passages (consult already filtered), then the done event."""
    return [
        Event("route", data={"route": "local", "label": "fact"}),
        Event(
            "retrieval",
            data={
                "chunks": [
                    {"id": "c1", "source": "notes.md", "preview": "…", "kept": True}
                ]
            },
        ),
        Event("done", text="the answer", data={"model": "m"}),
    ]


def test_record_turn_handles_the_fact_retrieval_shape():
    rec = recorder.record_turn("q", _fact_events())
    assert rec["kept"] == ["c1"]  # a surfaced passage is recorded as kept
    assert rec["retrieved"][0]["id"] == "c1"
    assert rec["answer"] == "the answer" and rec["label"] == "fact"


def test_record_turn_defaults_kept_when_absent():
    # The regression itself: a retrieval event whose chunks omit `kept` must not KeyError — a
    # surfaced chunk counts as kept.
    events = [
        Event(
            "retrieval", data={"chunks": [{"id": "c9", "source": "s", "preview": "p"}]}
        ),
        Event("done", text="a", data={}),
    ]
    rec = recorder.record_turn("q", events)
    assert rec["kept"] == ["c9"]


def test_record_turn_folds_model_calls_and_adopts_the_turn_id():
    # The agent loop emits one model_call event per model call (the gateway's record of
    # it). They become the turn record's `model_calls`, in order, and the turn takes the id
    # those calls were labelled with — so trace, per-call log and wire tap all join.
    first = {"id": "c1", "turn_id": "turn-1", "purpose": "agent_step", "cut_off": False}
    second = {"id": "c2", "turn_id": "turn-1", "purpose": "agent_step", "cut_off": True}
    events = [
        Event("model_call", data=first),
        Event("tool_call", text="list_events", data={"args": {}}),
        Event("model_call", data=second),
        Event("done", text="a", data={"model": "m"}),
    ]
    rec = recorder.record_turn("q", events)
    assert rec["model_calls"] == [first, second]
    assert rec["turn_id"] == "turn-1"
    assert len(rec["steps"]) == 1  # the tool steps are untouched by the new event


def test_a_turn_with_no_model_call_still_gets_an_id_and_an_empty_list():
    # A direct op or an escalated turn makes no local model call.
    rec = recorder.record_turn("q", [Event("done", text="a", data={})])
    assert rec["model_calls"] == [] and len(rec["turn_id"]) == 12


def test_capture_never_propagates(monkeypatch):
    # A trace-sink failure is swallowed (logged), so the caller can still persist chat history.
    def boom(_rec):
        raise OSError("disk full")

    monkeypatch.setattr(recorder, "write_trace", boom)
    out = recorder.capture("q", [Event("done", text="a", data={})])  # must not raise
    assert isinstance(out, dict)
