"""Cross-Space research stays pinned to explicitly permitted demo memories."""

import sqlite3
from contextlib import closing
from datetime import datetime, timedelta

import pytest
import test_morning_api as api

from assistant.knowledge_view import Knowledge
from assistant.memory import store as memory
from assistant.spaces import store as spaces
from assistant.today import decision_notes as notes

demo = api.demo
NOW = datetime(2026, 12, 16, 8, 48)
NEXT = NOW + timedelta(days=1)


def record(key, space, text, when=NOW, *, approved=True):
    return {
        "id": key,
        "space": space,
        "text": text,
        "available": when.isoformat(),
        "approved": approved,
    }


ROWS = [
    record("b", "Studio", "Wednesday studio"),
    record("a", "Journal", "Wednesday journal"),
    record("c", "Studio", "Thursday studio", NEXT),
    record("p", "Journal", "Only in Knowledge", approved=False),
]


@pytest.fixture
def seeded(demo, monkeypatch):
    monkeypatch.setattr(memory, "embed", lambda *_a, **_kw: pytest.fail("embedding"))
    notes.seed(demo, ROWS)
    notes.sync(demo, NOW)
    return demo


def visible(path, at=NEXT):
    with closing(sqlite3.connect(path)) as db:
        db.execute("PRAGMA query_only=ON")
        return [n["id"] for n in notes.read(db, at)]


def binding(key):
    return api.execute("SELECT space_id,memory_id FROM decision_notes WHERE id=?", key)[
        0
    ]


def test_real_knowledge_and_scope_across_reset(seeded):
    view = Knowledge(seeded)
    studio = "space-" + str(binding("b")[0])
    assert visible(seeded) == ["a", "b"]
    assert len(memory.list_memories(path=seeded)) == 3
    assert "Wednesday studio" in view.open(studio)["text"]
    assert "Thursday studio" not in view.open(studio)["text"]
    assert "Only in Knowledge" in view.open("space-" + str(binding("a")[0]))["text"]
    notes.sync(seeded, NEXT)
    assert visible(seeded) == ["a", "b", "c"] and visible(seeded, NOW) == ["a", "b"]
    assert "Thursday studio" in view.open(studio)["text"]
    notes.sync(seeded, NOW)
    assert (
        visible(seeded) == ["a", "b"]
        and "Thursday studio" not in view.open(studio)["text"]
    )
    notes.sync(seeded, NEXT)
    assert visible(seeded) == ["a", "b", "c"]


def test_advance_updates_space_version_and_does_not_import_other_memories(seeded):
    sid, _ = binding("b")
    prior = spaces.get(sid, path=seeded)
    api.execute(
        "INSERT INTO memories(essence,embedding,created_at,updated_at,observed_at,source_trace_id) SELECT ?,embedding,created_at,updated_at,observed_at,'other' FROM memories LIMIT 1",
        "Another entry",
    )
    mid = api.execute("SELECT id FROM memories WHERE source_trace_id='other'")[0][0]
    spaces.file(sid, "memory", str(mid), by="person", path=seeded)
    previous = spaces.get(sid, path=seeded)
    notes.sync(seeded, NEXT)
    assert spaces.get(sid, path=seeded).changed_at != previous.changed_at
    assert visible(seeded) == ["a", "b", "c"]
    assert "Another entry" in Knowledge(seeded).open(f"space-{prior.id}")["text"]


def test_missing_snapshot_and_profile_boundaries(demo, tmp_path):
    assert visible(demo) == []
    other = tmp_path / "ordinary.db"
    sqlite3.connect(other).close()
    with pytest.raises(ValueError):
        notes.seed(other, ROWS)
    assert visible(other) == []
    notes.seed(demo, ROWS)
    notes.sync(demo, NOW)
    api.execute("DELETE FROM morning_demo")
    assert visible(demo) == []


def test_caller_owns_clock_transaction(seeded):
    with closing(sqlite3.connect(seeded)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN IMMEDIATE")
        notes.sync(db, NEXT)
        assert notes.read(db, NEXT)[-1] == {
            k: v for k, v in ROWS[2].items() if k != "approved"
        }
        db.rollback()
    assert visible(seeded) == ["a", "b"]


@pytest.mark.parametrize(
    "action", ["edit", "remove", "unfile", "archive", "deny", "delete_space"]
)
def test_user_changes_are_never_undone_by_sync_or_restart(seeded, action):
    sid, mid = binding("b")
    if action == "edit":
        api.execute("UPDATE memories SET essence='Changed' WHERE id=?", mid)
        assert visible(seeded) == ["a"]
        api.execute("UPDATE memories SET essence='Wednesday studio' WHERE id=?", mid)
    elif action == "remove":
        assert memory.erase_memory(mid, path=seeded)
    elif action == "unfile":
        spaces.unfile(sid, "memory", str(mid), path=seeded)
        spaces.file(sid, "memory", str(mid), by="person", path=seeded)
    elif action == "archive":
        archived = spaces.set_state(
            spaces.get(sid, path=seeded), spaces.ARCHIVED, path=seeded
        )
        assert visible(seeded) == ["a"]
        spaces.set_state(archived, spaces.ACTIVE, path=seeded)
    elif action == "deny":
        api.execute("UPDATE decision_notes SET approved=0 WHERE id='b'")
    else:
        spaces.delete(spaces.get(sid, path=seeded), path=seeded)
        spaces.make("Studio", "", path=seeded)
    notes.seed(seeded, ROWS)
    notes.sync(seeded, NOW)
    notes.sync(seeded, NEXT)
    assert visible(seeded) == (
        ["a"] if action in ("archive", "delete_space") else ["a", "c"]
    )
