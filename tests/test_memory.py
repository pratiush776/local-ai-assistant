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

OLDER = datetime(2023, 8, 11, tzinfo=UTC)
NEWER = datetime(2023, 11, 30, tzinfo=UTC)


@pytest.mark.parametrize(
    ("action", "target_id", "observed_at", "evidence", "expected"),
    [
        ("UPDATE", 7, NEWER, None, WriteDecision(action="UPDATE", target_id=7)),
        ("UPDATE", 7, OLDER, None, WriteDecision(action="NOOP")),
        ("UPDATE", 99, NEWER, None, WriteDecision(action="NOOP")),
        ("DELETE", 7, NEWER, None, WriteDecision(action="NOOP")),
        ("ADD", None, NEWER, None, WriteDecision(action="ADD")),
        # an ADD is kept when the model also names a target, and the target is dropped
        ("ADD", 7, NEWER, None, WriteDecision(action="ADD")),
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
    # The model's facts decide HOW the proposal comes back; here we hand decide_write the
    # parsed proposal and check the date/scope guards it applies on top.
    def propose(*args, **kwargs):
        return WriteDecision(action=action, target_id=target_id)

    monkeypatch.setattr(memory, "structured_output", propose)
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
