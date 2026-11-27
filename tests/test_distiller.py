"""Step 3.2 — the deliberate distiller + memory-aware consolidation.

Hermetic: a fake model (no Ollama) and a fake embedder for the store. Proves the
distiller grounds every takeaway in a thread quote (dropping anything it can't quote),
reconciles takeaways into memory, and files a reference write-up as a conversation
document; and that `consolidate` adds / updates / no-ops by the model's decision.
"""

from datetime import UTC, datetime
from types import SimpleNamespace

import numpy as np
import pytest

from assistant.conversations import distiller
from assistant.conversations.store import Message, Thread
from assistant.memory import store as memory
from assistant.memory.memory import WriteDecision

OBSERVED = datetime(2026, 11, 27, tzinfo=UTC)
NEWER = datetime(2026, 12, 1, tzinfo=UTC)
DIM = 768


@pytest.fixture
def db(tmp_path, monkeypatch):
    vec = np.ones(DIM, dtype="float32")
    monkeypatch.setattr(
        memory, "embed", lambda texts, prefix: np.array([vec for _ in texts])
    )
    return tmp_path / "app.db"


# ---------- consolidate (memory-aware reconciliation) ----------


def test_consolidate_adds_then_noops_then_updates(db, monkeypatch):
    added = memory.consolidate(
        "The user owns a Civic",
        observed_at=OBSERVED,
        source_trace_id="t",
        model="m",
        path=db,
    )
    assert added == "ADD" and len(memory.list_memories(path=db)) == 1

    # the model declines a near-duplicate -> nothing new stored
    monkeypatch.setattr(
        memory, "decide_write", lambda *a, **k: WriteDecision(action="NOOP")
    )
    assert (
        memory.consolidate(
            "The user has a Honda",
            observed_at=OBSERVED,
            source_trace_id="t",
            model="m",
            path=db,
        )
        == "NOOP"
    )
    assert len(memory.list_memories(path=db)) == 1

    # the model updates the existing row in place (a sharper version)
    existing = memory.list_memories(path=db)[0]
    monkeypatch.setattr(
        memory,
        "decide_write",
        lambda *a, **k: WriteDecision(action="UPDATE", target_id=existing.id),
    )
    assert (
        memory.consolidate(
            "The user owns a 2019 Civic",
            observed_at=NEWER,
            source_trace_id="t2",
            model="m",
            path=db,
        )
        == "UPDATE"
    )
    rows = memory.list_memories(path=db)
    assert len(rows) == 1 and rows[0].essence == "The user owns a 2019 Civic"


# ---------- the distiller ----------


def _thread():
    return Thread(
        thread_id="th1",
        title="civic p0420",
        status="compacted",
        pinned=False,
        resume_summary="recap",
        extracted_at=None,
        created_at="c",
        last_message_at="l",
        compacted_at="c",
    )


def _messages():
    return [
        Message(1, "th1", "user", "my civic threw a P0420 code", "t"),
        Message(2, "th1", "assistant", "that points to the catalytic converter", "t"),
    ]


def test_distiller_grounds_takeaways_and_files_a_reference(monkeypatch):
    report = {
        "takeaways": [
            # grounded: the quote appears verbatim in the transcript
            {
                "essence": "The user's Civic threw a P0420 code",
                "evidence": "my civic threw a P0420 code",
            },
            # ungrounded: this quote is NOT in the transcript -> must be dropped
            {
                "essence": "The user's alternator is broken",
                "evidence": "the alternator is dead",
            },
        ],
        "reference": {
            "title": "Civic P0420 diagnosis",
            "markdown": "# Civic P0420 diagnosis\n## Problem\nP0420.\n## Conclusion\nConverter.",
        },
    }
    monkeypatch.setattr(
        distiller,
        "chat_message",
        lambda messages, model, **kw: {
            "tool_calls": [
                {"function": {"name": "report_distillation", "arguments": report}}
            ]
        },
    )

    consolidated = []
    monkeypatch.setattr(
        distiller.memory,
        "consolidate",
        lambda essence, **kw: consolidated.append(essence) or "ADD",
    )
    ingested = {}
    monkeypatch.setattr(
        distiller,
        "ingest_text",
        lambda text, **kw: (
            ingested.update(text=text, **kw) or SimpleNamespace(doc_id="doc1")
        ),
    )

    out = distiller.distill_thread(_thread(), _messages(), model="m")

    # only the grounded takeaway was written; the unquotable one was dropped
    assert consolidated == ["The user's Civic threw a P0420 code"]
    # the reference was filed as a conversation document superseding this thread's prior
    assert ingested["origin"] == "conversation" and ingested["origin_ref"] == "th1"
    assert ingested["detect"] is False
    assert ingested["text"].startswith("# Civic P0420 diagnosis")
    assert out["reference"] == "doc1" and out["takeaways"] == 1


def test_distillation_tolerates_a_stringified_nested_field():
    # a local model sometimes serialises `reference` as a JSON string, not an object
    d = distiller.Distillation.model_validate(
        {
            "takeaways": '[{"essence": "a fact", "evidence": "a quote"}]',
            "reference": '{"title": "T", "markdown": "# T\\n## S\\nbody"}',
        }
    )
    assert d.takeaways[0].essence == "a fact"
    assert d.reference.title == "T"
    # and an explicit null string collapses to None
    assert (
        distiller.Distillation.model_validate({"reference": "null"}).reference is None
    )


def test_distiller_writes_nothing_for_chitchat(monkeypatch):
    monkeypatch.setattr(
        distiller,
        "chat_message",
        lambda messages, model, **kw: {
            "tool_calls": [
                {
                    "function": {
                        "name": "report_distillation",
                        "arguments": {"takeaways": [], "reference": None},
                    }
                }
            ]
        },
    )
    calls = []
    monkeypatch.setattr(
        distiller.memory, "consolidate", lambda *a, **k: calls.append(1)
    )
    monkeypatch.setattr(distiller, "ingest_text", lambda *a, **k: calls.append(1))
    out = distiller.distill_thread(_thread(), _messages(), model="m")
    assert calls == [] and out == {"takeaways": 0, "reference": None}
