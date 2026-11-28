import importlib
import sqlite3
from contextlib import closing
from datetime import UTC, datetime

import pytest
from sqlite_vec import serialize_float32

from assistant.memory import (
    FactCandidate,
    StoredFact,
    WriteDecision,
    decide_write,
    memory,
)
from assistant.memory.store import _save, _shortlist, delete_memory
from assistant.router.decide import Decision

OLDER = datetime(2023, 8, 11, tzinfo=UTC)
NEWER = datetime(2023, 11, 30, tzinfo=UTC)


@pytest.mark.parametrize(
    ("action", "target_id", "observed_at", "evidence", "expected"),
    [
        ("UPDATE", 7, NEWER, None, WriteDecision(action="UPDATE", target_id=7)),
        ("UPDATE", 7, OLDER, None, WriteDecision(action="NOOP")),
        ("UPDATE", 99, NEWER, None, WriteDecision(action="NOOP")),
        ("DELETE", 7, NEWER, None, WriteDecision(action="NOOP")),
        ("ADD", 7, NEWER, None, WriteDecision(action="NOOP")),
        (
            "UPDATE",
            7,
            NEWER,
            "I moved some of my postcards.",
            WriteDecision(action="NOOP"),
        ),
    ],
)
def test_decide_write_checks_the_model_proposal(
    monkeypatch, action, target_id, observed_at, evidence, expected
):
    def propose(*args, **kwargs):
        return {
            "tool_calls": [
                {
                    "function": {
                        "name": "report_write_decision",
                        "arguments": {"action": action, "target_id": target_id},
                    }
                }
            ]
        }

    monkeypatch.setattr(memory, "chat_message", propose)
    fact = FactCandidate(
        text="The user added 25 postcards since resuming collecting.",
        evidence=evidence or "I’ve added 25 postcards since I started again.",
        status="confirmed",
    )
    row = StoredFact(id=7, essence="The user added 17 postcards.", observed_at=OLDER)

    assert decide_write(fact, [row], observed_at=observed_at, model="test") == expected


def test_store_replaces_value_and_rejects_superseded_snapshot(tmp_path):
    path = tmp_path / "assistant.db"
    old_vector = serialize_float32([1.0, 0.0])
    new_vector = serialize_float32([0.0, 1.0])
    row_id = _save(path, "Old fact", old_vector, OLDER, "old-trace", None)
    (old_row,) = _shortlist(path, old_vector)
    with closing(sqlite3.connect(path)) as db:
        (created_at,) = db.execute("SELECT created_at FROM memories").fetchone()

    assert _save(path, "New fact", new_vector, NEWER, "new-trace", old_row) == row_id
    assert _save(path, "Old fact", old_vector, OLDER, "replayed", old_row) is None
    later = datetime(2023, 12, 1, tzinfo=UTC)
    assert _save(path, "Stale proposal", old_vector, later, "raced", old_row) is None

    with closing(sqlite3.connect(path)) as db:
        assert db.execute(
            "SELECT id, essence, embedding, created_at, source_trace_id FROM memories"
        ).fetchall() == [(row_id, "New fact", new_vector, created_at, "new-trace")]
    assert delete_memory(row_id, path=path)
    assert not _shortlist(path, new_vector)


def test_fact_route_consults_then_agent_answers_from_the_seed(monkeypatch):
    # Step 4: a fact turn runs the L2-first knowledge router up front, pre-seeds the agent
    # with the result, and the agent answers in one call — the seed's source still cited.
    respond = importlib.import_module("assistant.respond")
    from assistant.agent import loop as agent_loop
    from assistant.knowledge.evidence import Consultation, Evidence

    monkeypatch.setattr(
        respond, "decide", lambda *_: Decision(route="local", label="fact")
    )
    seed = Consultation(
        evidence=[
            Evidence(
                id="memory:5", text="The user hates cats.", score=0.9, source="memory"
            )
        ],
        lean=False,
    )
    monkeypatch.setattr(respond.evidence, "consult", lambda q: seed)

    def fake_chat(messages, tool_schemas):
        # the router's passages reached the model's first call (no wasted round-trip)
        assert "The user hates cats." in messages[-1]["content"]
        return {
            "role": "assistant",
            "content": "Your saved memory says you hate cats.",
            "tool_calls": None,
        }

    monkeypatch.setattr(agent_loop, "_chat", fake_chat)

    events = list(respond.respond("Do I like cats?", [], use_memory=True))

    done = events[-1]
    assert done.data["label"] == "fact"
    assert done.text == "Your saved memory says you hate cats."
    # the consult is reported as a retrieval event, not a flat per-turn memory_recall
    assert any(ev.kind == "retrieval" for ev in events)
    # the seeded source is cited even though the model never re-searched
    cite = next(ev for ev in events if ev.kind == "citations")
    assert cite.data["ids"] == ["memory:5"]


def test_preseed_lean_result_instructs_a_deeper_dig(monkeypatch):
    # A lean consult becomes an explicit instruction to offer deep_search, not a guess.
    respond = importlib.import_module("assistant.respond")
    from assistant.knowledge.evidence import Consultation

    lean = respond._preseed(Consultation(evidence=[], lean=True))
    assert "deep_search" in lean
    rich = respond._preseed(
        Consultation(
            evidence=[], lean=False
        )  # evidence empty but not lean -> same guard
    )
    assert "deep_search" in rich


def test_blend_query_flavors_with_recent_topic_but_not_the_first_message():
    # Step 5 D1: a first message searches memory bare; a follow-up carries the thread topic.
    respond = importlib.import_module("assistant.respond")

    assert (
        respond._blend_query("what about the second one?", [])
        == "what about the second one?"
    )

    history = [
        {"role": "user", "content": "tell me about my Hawaii trip"},
        {"role": "assistant", "content": "You went to Maui for a week in June."},
    ]
    blended = respond._blend_query("what about the second one?", history)
    assert "what about the second one?" in blended  # the question is preserved
    assert "Hawaii" in blended or "Maui" in blended  # flavored by the recent topic
    assert (
        len(blended)
        <= respond.CONTEXT_BLEND_CHARS + len("what about the second one?") + 1
    )
