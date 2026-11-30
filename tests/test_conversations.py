"""The durable conversation store + the retirement sweep.

Hermetic: a temp application DB and a fake summariser (no Ollama). Proves threads and
messages persist, the live-chat cursor appends turns, a returning user reactivates a
retired thread, and the sweep condenses the WHOLE thread exactly once per thread.
"""

from datetime import UTC, datetime, timedelta

import pytest
from fake_model_server import reply

from assistant.conversations import retirement, store
from assistant.models import gateway


@pytest.fixture
def db(tmp_path):
    return tmp_path / "app.db"


# ---------- store: threads, messages, cursor ----------


def test_messages_persist_in_order_and_title_comes_from_first_user_message(db):
    tid = store.create_thread(db_path=db)
    store.append_message(
        tid, "user", "How do I fix a rattling catalytic converter?", db_path=db
    )
    store.append_message(
        tid, "assistant", "Let's check the heat shield first.", db_path=db
    )
    store.append_message(tid, "user", "It's not the shield.", db_path=db)

    msgs = store.messages_for(tid, db_path=db)
    assert [m.role for m in msgs] == ["user", "assistant", "user"]
    assert msgs[0].content.startswith("How do I fix")
    # the title is derived from the first user message (trimmed)
    assert store.get_thread(tid, db_path=db).title.startswith("How do I fix")


def test_cursor_opens_a_thread_and_appends_turns(db):
    assert store.current_thread_id(db_path=db) is None
    tid = store.append_current_turn("hi there", "hello!", db_path=db)
    assert store.current_thread_id(db_path=db) == tid
    # a second turn lands in the same thread
    again = store.append_current_turn("and again", "sure", db_path=db)
    assert again == tid
    assert len(store.messages_for(tid, db_path=db)) == 4


def test_append_turn_to_binds_the_origin_thread_despite_a_mid_turn_switch(db):
    # The misroute: a turn captures its originating thread at START; the user switches the
    # current thread while it streams; the completed turn must still land in the ORIGIN, not
    # the newly-selected thread. Both messages land together.
    origin = store.ensure_current_thread(db_path=db)
    other = store.start_new(db_path=db)  # user switches threads mid-turn
    assert store.current_thread_id(db_path=db) == other != origin

    landed = store.append_turn_to(origin, "my question", "the answer", db_path=db)
    assert landed == origin
    assert [m.content for m in store.messages_for(origin, db_path=db)] == [
        "my question",
        "the answer",
    ]
    assert (
        store.messages_for(other, db_path=db) == []
    )  # the switched-to thread is untouched


def test_append_turn_to_reopens_a_thread_deleted_since_start(db):
    # If the origin thread was deleted mid-turn, the turn is still saved under that id rather
    # than lost.
    gone = store.create_thread(db_path=db)
    store.append_turn_to(gone, "q", "a", db_path=db)  # exists -> appends
    assert len(store.messages_for(gone, db_path=db)) == 2
    missing = "deadbeefcafe"
    store.append_turn_to(missing, "q2", "a2", db_path=db)  # absent -> recreated
    assert store.get_thread(missing, db_path=db) is not None
    assert len(store.messages_for(missing, db_path=db)) == 2


def test_start_new_switches_the_current_thread(db):
    first = store.append_current_turn("one", "a", db_path=db)
    second = store.start_new(db_path=db)
    assert store.current_thread_id(db_path=db) == second != first
    store.append_current_turn("two", "b", db_path=db)
    assert len(store.messages_for(first, db_path=db)) == 2
    assert len(store.messages_for(second, db_path=db)) == 2


def test_appending_to_a_compacted_thread_reactivates_it(db):
    tid = store.create_thread(db_path=db)
    store.append_message(tid, "user", "earlier talk", db_path=db)
    store.store_resume_summary(tid, "a recap", db_path=db)
    assert store.get_thread(tid, db_path=db).status == "compacted"

    store.append_message(tid, "user", "I'm back", db_path=db)
    reopened = store.get_thread(tid, db_path=db)
    assert reopened.status == "active"  # returning reactivates it
    assert reopened.resume_summary == "a recap"  # the recap stays as the seed


def test_list_threads_floats_pinned_then_most_recent(db):
    a = store.create_thread(db_path=db)
    store.append_message(
        a, "user", "oldest", now="2026-11-01T00:00:00+00:00", db_path=db
    )
    b = store.create_thread(db_path=db)
    store.append_message(
        b, "user", "newest", now="2026-11-20T00:00:00+00:00", db_path=db
    )
    c = store.create_thread(db_path=db)
    store.append_message(
        c, "user", "middle pinned", now="2026-11-10T00:00:00+00:00", db_path=db
    )
    store.set_pinned(c, True, db_path=db)

    ordered = [t.thread_id for t in store.list_threads(db_path=db)]
    assert ordered == [c, b, a]  # pinned first, then newest-active-first


# ---------- retirement lifecycle primitives ----------


def test_claim_is_exclusive_and_only_claims_active(db):
    tid = store.create_thread(db_path=db)
    store.append_message(tid, "user", "x", db_path=db)
    assert store.claim_for_compaction(tid, db_path=db) is True
    # a second claim fails — it's already 'compacting'
    assert store.claim_for_compaction(tid, db_path=db) is False
    assert store.get_thread(tid, db_path=db).status == "compacting"


def test_recover_resets_stuck_compacting(db):
    tid = store.create_thread(db_path=db)
    store.append_message(tid, "user", "x", db_path=db)
    store.claim_for_compaction(tid, db_path=db)
    assert store.recover_compacting(db_path=db) == 1
    assert store.get_thread(tid, db_path=db).status == "active"


def test_idle_scan_skips_fresh_and_empty_threads(db):
    old = store.create_thread(db_path=db)
    store.append_message(
        old, "user", "stale", now="2026-11-01T00:00:00+00:00", db_path=db
    )
    fresh = store.create_thread(db_path=db)
    store.append_message(
        fresh, "user", "recent", now="2026-11-27T00:00:00+00:00", db_path=db
    )
    store.create_thread(db_path=db)  # an empty thread — never retired

    idle = store.idle_active_thread_ids("2026-11-15T00:00:00+00:00", db_path=db)
    assert idle == [old]


# ---------- the sweep ----------


def _recording_summarizer(seen):
    def summarize(text):
        seen.append(text)
        return f"RECAP[{len(text)} chars]"

    return summarize


def test_sweep_condenses_the_whole_thread_once(db):
    tid = store.create_thread(db_path=db)
    old = "2026-11-01T00:00:00+00:00"
    store.append_message(tid, "user", "FIRST: my car won't start", now=old, db_path=db)
    store.append_message(tid, "assistant", "check the battery", now=old, db_path=db)
    store.append_message(
        tid, "user", "LAST: it was the alternator", now=old, db_path=db
    )

    seen: list[str] = []
    now = datetime(2026, 11, 27, tzinfo=UTC)
    retired = retirement.retire_idle(
        now,
        summarize=_recording_summarizer(seen),
        short_ttl=timedelta(hours=6),
        db_path=db,
    )

    assert retired == [tid]
    # the summariser saw the ENTIRE thread — earliest and latest turns both present
    assert "FIRST:" in seen[0] and "LAST:" in seen[0]
    t = store.get_thread(tid, db_path=db)
    assert t.status == "compacted" and t.resume_summary.startswith("RECAP[")

    # a second sweep finds nothing left to do (idempotent — not re-summarised)
    seen.clear()
    assert (
        retirement.retire_idle(
            now,
            summarize=_recording_summarizer(seen),
            short_ttl=timedelta(hours=6),
            db_path=db,
        )
        == []
    )
    assert seen == []


def test_sweep_leaves_fresh_threads_active(db):
    tid = store.append_current_turn("still chatting", "ok", db_path=db)
    now = datetime(2026, 11, 27, tzinfo=UTC)
    assert (
        retirement.retire_idle(
            now, summarize=lambda t: "x", short_ttl=timedelta(hours=6), db_path=db
        )
        == []
    )
    assert store.get_thread(tid, db_path=db).status == "active"


def test_sweep_releases_a_thread_whose_summary_fails(db):
    tid = store.create_thread(db_path=db)
    store.append_message(
        tid, "user", "boom", now="2026-11-01T00:00:00+00:00", db_path=db
    )

    def boom(_text):
        raise RuntimeError("model down")

    now = datetime(2026, 11, 27, tzinfo=UTC)
    assert (
        retirement.retire_idle(
            now, summarize=boom, short_ttl=timedelta(hours=6), db_path=db
        )
        == []
    )
    # released back to active for a later retry — not stuck in 'compacting'
    assert store.get_thread(tid, db_path=db).status == "active"


def test_long_thread_is_folded_map_reduce(db, monkeypatch):
    # force a tiny window so the whole-thread fold must split + recombine
    monkeypatch.setattr(retirement, "_WINDOW_CHARS", 80)
    tid = store.create_thread(db_path=db)
    for i in range(12):
        store.append_message(
            tid,
            "user",
            f"message number {i} with some padding text",
            now="2026-11-01T00:00:00+00:00",
            db_path=db,
        )

    calls: list[str] = []

    def summarize(text):
        calls.append(text)
        return "partial recap"

    now = datetime(2026, 11, 27, tzinfo=UTC)
    retired = retirement.retire_idle(
        now, summarize=summarize, short_ttl=timedelta(hours=6), db_path=db
    )
    assert retired == [tid]
    # it took more than one call (windows) plus at least one fold pass
    assert len(calls) > 1
    assert store.get_thread(tid, db_path=db).resume_summary == "partial recap"


def test_the_scheduled_sweep_summarises_in_the_background_lane(db, model_server):
    # The real entry point the scheduler calls: its model call goes through the gateway,
    # on whichever model answers now, and says nobody is waiting on it — so a chat turn's
    # calls are served first when both want the model.
    gateway.set_primary_model("another-model:2b")
    tid = store.create_thread(db_path=db)
    store.append_message(
        tid,
        "user",
        "my civic threw a P0420 code",
        now="2020-01-01T00:00:00+00:00",
        db_path=db,
    )
    model_server.script(reply("The user's Civic threw a P0420 code."))

    assert retirement.run_sweep(db_path=db) == [tid]

    sent = model_server.chats[-1]
    assert (sent.purpose, sent.lane) == ("summary", "background")
    assert sent.json["model"] == "another-model:2b"
    thread = store.get_thread(tid, db_path=db)
    assert thread.resume_summary == "The user's Civic threw a P0420 code."
