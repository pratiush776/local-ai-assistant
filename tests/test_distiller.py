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


def test_consolidate_adds_then_noops_then_keeps_previous_on_supersede(db, monkeypatch):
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

    # a newer value supersedes the same property: the new value is stored AND the old one
    # is kept as a dated previous value (history retention) — not overwritten in place.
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
        == "ADD"
    )
    rows = {r.essence: r for r in memory.list_memories(path=db)}
    assert set(rows) == {"The user owns a Civic", "The user owns a 2019 Civic"}
    # distinct observed dates let a reader tell the current value from the previous one
    assert (
        rows["The user owns a 2019 Civic"].observed_at
        > rows["The user owns a Civic"].observed_at
    )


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


def test_distiller_reports_via_constrained_json_for_spark(monkeypatch):
    # Spark's reasoning doesn't converge on a long transcript and its tool-call emission is
    # unreliable, so it reports STRUCTURE as constrained JSON (format schema, thinking off)
    # rather than a tool call — the reliable, verbatim-grounded path verified in calibration.
    captured = {}

    def fake_chat(messages, model, **kw):
        captured.update(kw)
        # Spark returns the schema-constrained object as message content, not a tool call.
        return {
            "content": '{"takeaways": [{"essence": "went to Hawaii", '
            '"evidence": "we flew to Hawaii"}], "reference": null}'
        }

    monkeypatch.setattr(distiller, "chat_message", fake_chat)
    monkeypatch.setattr(distiller.memory, "consolidate", lambda essence, **kw: "ADD")

    thread = Thread(
        thread_id="th1",
        title="t",
        status="compacted",
        pinned=False,
        resume_summary=None,
        extracted_at=None,
        created_at="2023-05-01T09:00:00+00:00",
        last_message_at="2023-05-23T14:30:00+00:00",
        compacted_at="c",
    )
    msgs = [Message(1, "th1", "user", "we flew to Hawaii", "t")]
    out = distiller.distill_thread(thread, msgs, model="maternion/spark-x2.6:4b")

    assert captured.get("format_schema") == distiller.DISTILL_SCHEMA  # constrained JSON
    assert (
        captured.get("think") is False
    )  # Spark's reasoning is off (it never converges)
    assert "tools" not in captured  # not the tool-call path
    assert out["takeaways"] == 1  # the grounded takeaway was written


def test_distiller_stamps_takeaways_with_the_conversation_date(monkeypatch):
    # The takeaway's observed_at is WHEN THE CONVERSATION HAPPENED, not when the distiller
    # runs — so the reader can place the fact in time and tell current from previous values.
    thread = Thread(
        thread_id="th1",
        title="t",
        status="compacted",
        pinned=False,
        resume_summary=None,
        extracted_at=None,
        created_at="2023-05-01T09:00:00+00:00",
        last_message_at="2023-05-23T14:30:00+00:00",
        compacted_at="2023-05-23T14:35:00+00:00",
    )
    report = {
        "takeaways": [
            {
                "essence": "The user uses Trader Joe's shampoo",
                "evidence": "I use Trader Joe's shampoo",
            }
        ],
        "reference": None,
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
    seen = {}
    monkeypatch.setattr(
        distiller.memory,
        "consolidate",
        lambda essence, **kw: seen.update(observed_at=kw["observed_at"]) or "ADD",
    )
    msgs = [Message(1, "th1", "user", "I use Trader Joe's shampoo", "t")]
    distiller.distill_thread(thread, msgs, model="m")
    assert seen["observed_at"] == datetime(2023, 5, 23, 14, 30, tzinfo=UTC)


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


def test_distillation_tolerates_a_raw_markdown_reference():
    # the local model sometimes returns `reference` as the raw Markdown body itself (not a
    # {markdown: ...} object). That body isn't JSON — it must be taken as the markdown,
    # not crash the whole distillation and lose the takeaways with it.
    d = distiller.Distillation.model_validate(
        {
            "takeaways": [
                {"essence": "went to Hawaii", "evidence": "we flew to Hawaii"}
            ],
            "reference": "# Hawaii Big Island Trip\n## Places\nVolcanoes NP, Anuenue Ice Cream",
        }
    )
    assert d.takeaways[0].essence == "went to Hawaii"  # takeaways survive
    assert d.reference is not None
    assert d.reference.markdown.startswith("# Hawaii Big Island Trip")
    assert d.reference.title == ""  # worker derives the title from the markdown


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
