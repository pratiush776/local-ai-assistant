"""Step 3.1 — the harvest + long-TTL delete sweeps over the conversations table.

Hermetic: a temp app DB, an injected distiller (the real one is Step 3.2). Proves a
retired thread is harvested exactly once, the delete sweep only ever touches harvested
threads (the D4 safety gate), pins and the long TTL are respected, and returning to a
harvested thread reopens it for re-harvest.
"""

from datetime import UTC, datetime, timedelta

import pytest

from assistant.conversations import harvest, store

OLD = "2026-10-01T00:00:00+00:00"
NOW = datetime(2026, 11, 27, tzinfo=UTC)


@pytest.fixture
def db(tmp_path):
    return tmp_path / "app.db"


def _retired_thread(db, *, last=OLD, pinned=False) -> str:
    """A thread that has been retired (compacted) but not yet harvested."""
    tid = store.create_thread(db_path=db)
    store.append_message(
        tid, "user", "the catalytic converter is failing", now=last, db_path=db
    )
    store.append_message(tid, "assistant", "yes — replace it", now=last, db_path=db)
    store.store_resume_summary(tid, "recap: converter failing", now=last, db_path=db)
    if pinned:
        store.set_pinned(tid, True, db_path=db)
    return tid


# ---------- harvest ----------


def test_harvest_runs_the_distiller_once_and_marks_extracted(db):
    tid = _retired_thread(db)
    seen: list[str] = []

    def distill(thread, messages):
        seen.append(thread.thread_id)
        assert [m.role for m in messages] == ["user", "assistant"]  # full thread

    harvested = harvest.harvest_pending(NOW, distill=distill, db_path=db)
    assert harvested == [tid] and seen == [tid]
    t = store.get_thread(tid, db_path=db)
    assert t.status == "compacted" and t.extracted_at is not None

    # a second sweep finds nothing — extracted threads aren't re-harvested
    seen.clear()
    assert harvest.harvest_pending(NOW, distill=distill, db_path=db) == []
    assert seen == []


def test_harvest_skips_active_and_already_extracted(db):
    active = store.append_current_turn("still going", "ok", db_path=db)  # active
    _retired_thread(db)  # harvestable
    harvest.harvest_pending(NOW, distill=lambda t, m: None, db_path=db)
    assert store.get_thread(active, db_path=db).status == "active"  # untouched


def test_a_failed_distill_releases_the_thread(db):
    tid = _retired_thread(db)

    def boom(thread, messages):
        raise RuntimeError("model down")

    assert harvest.harvest_pending(NOW, distill=boom, db_path=db) == []
    t = store.get_thread(tid, db_path=db)
    assert t.status == "compacted" and t.extracted_at is None  # released, not extracted


def test_recover_resets_stuck_extracting(db):
    tid = _retired_thread(db)
    store.claim_for_extraction(tid, db_path=db)
    assert store.get_thread(tid, db_path=db).status == "extracting"
    assert store.recover_extracting(db_path=db) == 1
    assert store.get_thread(tid, db_path=db).status == "compacted"


def test_returning_to_a_harvested_thread_reopens_it_for_reharvest(db):
    tid = _retired_thread(db)
    harvest.harvest_pending(NOW, distill=lambda t, m: None, db_path=db)
    assert store.get_thread(tid, db_path=db).extracted_at is not None

    store.append_message(tid, "user", "one more thing", db_path=db)  # the user returns
    t = store.get_thread(tid, db_path=db)
    assert t.status == "active" and t.extracted_at is None  # harvestable again later


# ---------- the long-TTL delete (D4 safety gate) ----------


def test_delete_clears_only_harvested_threads_past_the_ttl(db):
    tid = _retired_thread(db)
    harvest.harvest_pending(NOW, distill=lambda t, m: None, db_path=db)  # now extracted

    cleared = harvest.delete_expired(NOW, long_ttl=timedelta(days=30), db_path=db)
    assert cleared == [tid]
    t = store.get_thread(tid, db_path=db)
    assert t.status == "deleted"
    assert t.resume_summary is None  # recap dropped
    assert store.messages_for(tid, db_path=db) == []  # raw messages gone
    # but the tombstone remains so a citation 'from your chat …' still resolves
    assert t.title and t.thread_id == tid


def test_delete_never_touches_an_unharvested_thread(db):
    tid = _retired_thread(db)  # old + retired, but NOT harvested (extracted_at is NULL)
    assert harvest.delete_expired(NOW, long_ttl=timedelta(days=30), db_path=db) == []
    assert store.get_thread(tid, db_path=db).status == "compacted"
    assert len(store.messages_for(tid, db_path=db)) == 2  # content preserved


def test_delete_rechecks_eligibility_inside_the_transaction(db):
    # A thread eligible at scan time but pinned before the delete fires must be left intact:
    # delete_thread_content re-asserts the D4 predicate against the cutoff atomically, so the
    # scan->delete window cannot drop a thread that changed underneath it.
    tid = _retired_thread(db)
    harvest.harvest_pending(NOW, distill=lambda t, m: None, db_path=db)  # extracted
    cutoff = (NOW - timedelta(days=30)).isoformat()
    assert tid in store.deletable_thread_ids(
        cutoff, db_path=db
    )  # eligible at scan time

    store.set_pinned(tid, True, db_path=db)  # ...then pinned, after the scan
    acted = store.delete_thread_content(
        tid, cutoff=cutoff, now=NOW.isoformat(), db_path=db
    )
    assert acted is False  # the guarded UPDATE matched no row
    assert len(store.messages_for(tid, db_path=db)) == 2  # content preserved
    assert store.get_thread(tid, db_path=db).status != "deleted"


def test_delete_respects_pins_and_the_ttl(db):
    pinned = _retired_thread(db, pinned=True)
    recent = _retired_thread(db, last=NOW.isoformat())
    harvest.harvest_pending(NOW, distill=lambda t, m: None, db_path=db)  # extract both

    assert harvest.delete_expired(NOW, long_ttl=timedelta(days=30), db_path=db) == []
    assert store.messages_for(pinned, db_path=db)  # pinned kept
    assert store.messages_for(recent, db_path=db)  # too recent, kept
