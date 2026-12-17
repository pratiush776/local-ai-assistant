import json
from datetime import datetime

import pytest

from assistant.today import brief, mira, placement
from assistant.tools import store

NOW = datetime(2026, 12, 16, 9, 18)


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "morning.db")
    monkeypatch.delenv("ASSISTANT_DEMO_CALENDAR", raising=False)
    mira.seed()
    with store.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        yield conn


def schedule(db, start, idea="bridge"):
    placement.schedule(
        db,
        idea_id=idea,
        title="Bridge practice",
        minutes=5,
        start=start,
        now=NOW,
        items=brief.project(json.loads(mira.FIXTURE.read_text()), NOW)["items"],
    )


def test_read_and_rejection_leave_an_older_demo_untouched(db):
    schema = db.execute("PRAGMA schema_version").fetchone()[0]
    assert placement.links(db) == {}
    with pytest.raises(placement.Conflict):
        placement.remove(db, idea_id="bridge")
    for start in (
        "9:20",
        "12:30:00",
        "24:00",
        "13:60",
        " 13:00",
        "09:17",
        "23:56",
        "09:46",
        "09:50",
        "10:59",
        "16:56",
        "17:00",
    ):
        with pytest.raises(placement.Conflict):
            schedule(db, start)
    assert db.total_changes == 0
    assert db.execute("PRAGMA schema_version").fetchone()[0] == schema


def test_exact_boundaries_and_unique_local_events(db):
    for start in ("09:18", "09:45", "11:00", "16:55", "17:01", "23:55"):
        schedule(db, start)
        (event_id,) = placement.links(db).values()
        row = db.execute("SELECT * FROM events WHERE id=?", (event_id,)).fetchone()
        assert row["origin"] == "local" and row["title"] == "Bridge practice"
        assert row["start"] == f"2026-12-16T{start}"
        if start == "23:55":
            assert row["end"] == "2026-12-17T00:00"
        changes = db.total_changes
        with pytest.raises(placement.Conflict):
            schedule(db, "12:00")
        with pytest.raises(placement.Conflict):
            schedule(db, start, idea="other")
        assert db.total_changes == changes
        placement.remove(db, idea_id="bridge")
        assert not placement.links(db)
    assert db.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 2


def test_missing_carryover_and_unreadable_spans_are_not_free(db):
    db.execute("""INSERT INTO events(id,start,end)
        VALUES('night','2026-12-15T23:55','2026-12-16T09:22:01')""")
    with pytest.raises(placement.Conflict):
        schedule(db, "09:22")
    db.execute("UPDATE events SET end=NULL WHERE id='night'")
    with pytest.raises(placement.Conflict):
        schedule(db, "09:23")


def test_only_pending_timed_reminders_block_a_slot(db):
    db.execute("UPDATE reminders SET time='12:04'")
    with pytest.raises(placement.Conflict):
        schedule(db, "12:00")
    db.execute("UPDATE reminders SET time='unknown'")
    with pytest.raises(placement.Conflict):
        schedule(db, "12:00")
    db.execute("UPDATE reminders SET done=1, time='12:04'")
    db.execute("INSERT INTO reminders(date) VALUES('2026-12-16')")
    schedule(db, "12:00")


def test_caller_can_roll_back_event_mapping_and_id_together(db):
    schema = db.execute("PRAGMA schema_version").fetchone()[0]
    schedule(db, "12:00")
    db.rollback()
    assert placement.links(db) == {}
    assert db.execute("PRAGMA schema_version").fetchone()[0] == schema
    assert db.execute("SELECT last FROM event_ids").fetchone()[0] == 0
    assert db.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 2


@pytest.mark.parametrize(
    "mutation",
    [
        "UPDATE events SET title='Changed' WHERE id=?",
        "UPDATE events SET title=title WHERE id=?",
        "INSERT OR REPLACE INTO events SELECT * FROM events WHERE id=?",
    ],
)
def test_external_edit_or_replacement_relinquishes_ownership(db, mutation):
    schedule(db, "13:00")
    old = placement.links(db)["bridge"]
    db.execute(mutation, (old,))
    assert not placement.links(db)
    with pytest.raises(placement.Conflict):
        placement.remove(db, idea_id="bridge")
    schedule(db, "14:00")
    assert placement.links(db)["bridge"] != old
    placement.remove(db, idea_id="bridge")
    assert db.execute("SELECT 1 FROM events WHERE id=?", (old,)).fetchone()
