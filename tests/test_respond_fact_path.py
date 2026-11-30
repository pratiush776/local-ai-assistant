"""Audit 7.4 'one small fixture': drive a grounded FACT turn through the REAL entry point
(respond) end to end, hermetically, and prove its events fold into a trace that records the
sources and a citation — the save path #1 crashed on. Scripted model + stubbed knowledge
router; no Ollama, no network. This is the regression that a green suite missed.
"""

import importlib

from assistant.agent import loop as agent_loop
from assistant.knowledge.evidence import Consultation, Evidence
from assistant.router.decide import Decision

# assistant/__init__.py re-exports the respond() function, shadowing the submodule attribute,
# so import the module object itself (its `decide`/`evidence` names are the patch targets).
respond_mod = importlib.import_module("assistant.respond")
from assistant.trace import recorder
from assistant.trace.recorder import capture, record_turn

QUERY = "what's my ER copay?"


def _fact_turn(monkeypatch, tmp_path):
    monkeypatch.setattr(
        respond_mod,
        "decide",
        lambda *a, **k: Decision(route="local", label="fact", confidence=1.0),
    )
    passage = Evidence(
        id="c1", text="Aetna ER copay is $150.", score=0.9, source="aetna.pdf"
    )
    monkeypatch.setattr(
        respond_mod.evidence,
        "consult",
        lambda *a, **k: Consultation(evidence=[passage], lean=False),
    )

    def fake_chat(messages, schemas, think=False, **_):
        yield from ()  # scripted reply streams no deltas
        return {"role": "assistant", "content": "Your ER copay is $150 [c1]."}

    monkeypatch.setattr(agent_loop, "_chat", fake_chat)
    # keep trace writes off the real data dir
    monkeypatch.setattr(recorder, "write_trace", lambda rec: tmp_path / "t.jsonl")
    monkeypatch.setattr(recorder, "write_chunks", lambda cids: None)
    return list(respond_mod.respond(QUERY, []))


def test_fact_turn_folds_into_a_trace_that_records_sources(monkeypatch, tmp_path):
    events = _fact_turn(monkeypatch, tmp_path)

    rec = record_turn(QUERY, events)
    assert rec["label"] == "fact"
    assert rec["kept"] == [
        "c1"
    ]  # the retrieved source is recorded (the #1 KeyError path)
    assert [c["id"] for c in rec["retrieved"]] == ["c1"]
    assert rec["citations"] == [
        "c1"
    ]  # answer -> source link survived the real pipeline
    assert "150" in rec["answer"]


def test_capture_folds_the_real_fact_turn_without_crashing(monkeypatch, tmp_path):
    # The exact failure #1 introduced: capture() over a real fact turn's events raised
    # KeyError('kept') and (on the GUI) discarded history. It must now fold cleanly.
    events = _fact_turn(monkeypatch, tmp_path)
    rec = capture(QUERY, events)
    assert rec["kept"] == ["c1"] and "150" in rec["answer"]
