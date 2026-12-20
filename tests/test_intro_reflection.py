"""Explicit onboarding review uses a frozen source and never edits unrelated memory."""

import time
from datetime import datetime, timedelta
from threading import Event
from uuid import uuid4

import pytest

from assistant import owner, volatile
from assistant.conversations import record, store
from assistant.jobs import control
from assistant.owner import extract, reflection
from assistant.today import daily


@pytest.fixture
def intro(tmp_path, monkeypatch):
    path = tmp_path / "app.db"
    thread = store.create_thread(meeting=True, db_path=path)
    monkeypatch.setattr(
        extract.local,
        "structured_output",
        lambda *a, **kw: pytest.fail("Unexpected model call"),
    )
    monkeypatch.setattr(reflection, "_now", lambda: datetime(2026, 12, 19, 18))
    yield path, thread
    owner.close(path)


def say(intro, text):
    path, thread = intro
    turn = uuid4().hex
    record.append_user(thread, turn, text, surface="web", db_path=path)
    return turn


def wait_until(fn):
    deadline = time.monotonic() + 4
    while not fn():
        if time.monotonic() >= deadline:
            pytest.fail("Background review did not finish")
        time.sleep(0.01)


def field(kind, text, turn):
    return {"kind": kind, "turn_id": turn, "text": text}


def test_small_profile_is_explicit_and_atomic(intro):
    path, thread = intro
    name = say(intro, "Robin")
    detail = say(intro, "A documentary about the Pacific Northwest.")
    selection = [
        field("name", "Robin", name),
        field("project", "A documentary about the Pacific Northwest", detail),
    ]
    with pytest.raises(LookupError):
        owner.save_intro(
            path, thread, [*selection, field("fact", "I teach art", detail)]
        )
    assert not owner.saved(path)
    owner.save_intro(path, thread, selection)
    owner.save_intro(path, thread, selection)
    assert owner.context(path) == [
        {"kind": item["kind"], "text": item["text"]} for item in selection
    ]
    assert not reflection.suggestions(path)
    with daily.connect(path) as db:
        assert not daily.read(db)
    second = store.create_thread(meeting=True, db_path=path)
    renamed = say((path, second), "Mo")
    owner.save_intro(path, second, [field("name", "Mo", renamed)])
    assert owner.context(path)[0]["text"] == "Mo"
    assert store.delete_chat(thread, discard=True, db_path=path) == "deleted"
    assert len(owner.saved(path)) == 2
    with daily.connect(path) as db:
        assert not db.execute(
            "SELECT 1 FROM intro_passages WHERE thread_id=?", (thread,)
        ).fetchall()


def test_overnight_uses_only_consent_window_and_pending_notes_need_approval(
    intro, monkeypatch
):
    path, thread = intro
    known = say(intro, "I live in the mountains.")
    extra = say(intro, "I like climbing. I paint on weekends.")
    rejected = say(intro, "I play piano.")
    say(intro, "I play piano.")  # a repetition of an omitted detail
    say(intro, "My sister is a teacher.")
    say(intro, "I have therapy on Monday.")
    say(intro, "I have a concert tomorrow.")
    owner.save_intro(path, thread, [field("fact", "I live in the mountains", known)])
    first = reflection.Worker(path)
    assert (
        first.choose(thread, "overnight", excluded_turns=[rejected])["state"]
        == "queued"
    )
    say(intro, "I collect fountain pens.")
    first.run()
    first.close()
    owner.close(path)
    now = datetime(2026, 12, 20, 2, 59)
    monkeypatch.setattr(reflection, "_now", lambda: now)
    second = reflection.Worker(path)
    second.recover()
    second.run()
    assert not reflection.suggestions(path)
    called = []

    def classify(passages):
        called.append(passages)
        return ["interest", "routine"]

    monkeypatch.setattr(extract, "_classify", classify)
    now += timedelta(hours=5)
    second.run()
    second.run()
    assert called == [["I like climbing", "I paint on weekends"]]
    assert reflection.status(path, thread) == {
        "mode": "overnight",
        "state": "ready",
        "count": 2,
        "deferred": False,
    }
    second.close()
    owner.close(path)
    a, b = reflection.suggestions(path)
    assert [r for r in owner.review(path, thread) if r["state"] == "pending"] == [a, b]
    assert all(r["turn_id"] == extra and r["subject"] == "owner" for r in [a, b])
    assert owner.context(path) == [{"kind": "fact", "text": "I live in the mountains"}]
    with daily.connect(path) as db:
        assert not daily.read(db)
        rows = db.execute("SELECT * FROM intro_passages").fetchall()
        assert not any(
            "paint" in str(dict(row)) or "climbing" in str(dict(row)) for row in rows
        )
    owner.act(path, a["id"], {"action": "dismiss", "revision": 1})
    owner.act(
        path, b["id"], {"action": "save", "revision": 1, "text": "I paint on Sundays"}
    )
    assert not reflection.suggestions(path)
    with pytest.raises(LookupError):
        owner.act(path, b["id"], {"action": "save", "revision": 1})
    assert {"kind": "routine", "text": "I paint on Sundays"} in owner.context(path)
    note = next(n for n in owner.saved(path) if n["kind"] == "routine")
    owner.act(path, note["id"], {"action": "forget", "revision": note["revision"]})
    owner.close(path)
    current = reflection.Worker(path)
    current.choose(thread, "overnight")
    now += timedelta(days=2)
    current.run()
    assert not reflection.suggestions(path) and len(called) == 1


def test_queue_recovers_a_lost_attempt_and_paused_jobs_do_not_run(intro, monkeypatch):
    path, thread = intro
    say(intro, "I paint on weekends.")
    worker = reflection.Worker(path, allowed=lambda: False)
    assert worker.choose(thread, "now")["deferred"]
    with daily.connect(path, write=True) as db:
        db.execute("UPDATE intro_review SET state='running',attempts=1")
    resumed = reflection.Worker(path)
    resumed.recover()
    monkeypatch.setattr(control, "jobs_enabled", lambda: False)
    resumed.run()
    assert reflection.status(path, thread)["state"] == "queued"
    monkeypatch.setattr(control, "jobs_enabled", lambda: True)
    monkeypatch.setattr(extract, "_classify", lambda _: ["interest"])
    resumed.run()
    assert len(reflection.suggestions(path)) == 1
    resumed.choose(thread, "skip")
    assert not reflection.suggestions(path)


@pytest.mark.parametrize("action", ["delete", "decline", "withdraw", "shutdown"])
def test_now_runs_off_thread_and_cannot_publish_after_revocation(
    intro, monkeypatch, action
):
    path, thread = intro
    say(intro, "I paint on weekends.")
    entered, finish = Event(), Event()

    def slow(passages):
        entered.set()
        assert finish.wait(4)
        return ["routine"]

    monkeypatch.setattr(extract, "_classify", slow)
    worker = reflection.Worker(path)
    try:
        assert not worker.choose(thread, "now")["deferred"]
        assert entered.wait(4)
        assert reflection.status(path, thread)["state"] == "running"
        if action == "delete":
            assert store.delete_chat(thread, discard=True, db_path=path) == "deleted"
        elif action == "decline":
            text = "Please stop taking notes."
            owner.collect(path, thread, say(intro, text), text)
        elif action == "withdraw":
            worker.choose(thread, "skip")
        else:
            worker.close()
    finally:
        finish.set()
    wait_until(lambda: not worker._lock.locked())
    assert not reflection.suggestions(path)
    assert not owner.saved(path)
    if action == "delete":
        with daily.connect(path) as db:
            for table in ["intro_review", "intro_passages"]:
                assert not db.execute(f"SELECT 1 FROM {table}").fetchall()


def test_private_ordinary_and_declined_chats_are_excluded(intro):
    path, thread = intro
    greeting = say(intro, "Robin")
    selected = [field("name", "Robin", greeting)]
    worker = reflection.Worker(path)
    other = store.create_thread(db_path=path)
    with pytest.raises(LookupError):
        worker.choose(other, "now")
    with pytest.raises(LookupError):
        owner.save_intro(path, other, selected)
    token = volatile.current.set(volatile.Privacy(path.parent))
    try:
        with pytest.raises(LookupError):
            worker.choose(thread, "now")
        with pytest.raises(LookupError):
            owner.save_intro(path, thread, selected)
    finally:
        volatile.current.reset(token)
    text = "Don't take notes."
    owner.collect(path, thread, say(intro, text), text)
    with pytest.raises(LookupError):
        worker.choose(thread, "now")
    with pytest.raises(LookupError):
        owner.save_intro(path, thread, selected)
    assert worker.choose(thread, "skip")["state"] == "skipped"
    assert not owner.saved(path)


def test_failure_has_finite_backoff_and_an_explicit_retry(intro, monkeypatch):
    path, thread = intro
    say(intro, "I write poems.")
    now = datetime(2026, 12, 19, 22)
    monkeypatch.setattr(reflection, "_now", lambda: now)
    attempts = []

    def fail(*args, **kwargs):
        attempts.append(1)
        return {"labels": ["save"]}

    monkeypatch.setattr(extract.local, "structured_output", fail)
    worker = reflection.Worker(path)
    worker.choose(thread, "overnight")
    for _ in range(6):
        now += timedelta(days=1)
        worker.run()
        worker.run()
    assert len(attempts) == 3 and reflection.status(path, thread)["state"] == "failed"
    assert not owner.saved(path) and not reflection.suggestions(path)
    monkeypatch.setattr(extract, "_classify", lambda _: ["interest"])
    worker.choose(thread, "now")
    wait_until(lambda: reflection.status(path, thread)["state"] == "ready")
    assert len(reflection.suggestions(path)) == 1


def test_skipped_review_reschedules_only_the_original_intro(intro, monkeypatch):
    path, thread = intro
    say(intro, "Call me Sage.")
    say(intro, "Please remember that I write poems.")
    say(intro, "Please remember that I have a therapy appointment.")
    say(intro, "Always keep your replies short.")
    mixed = say(intro, "I live in a small town. I love hiking.")
    owner.save_intro(path, thread, [field("fact", "I live in a small town", mixed)])
    worker = reflection.Worker(path)
    assert worker.choose(thread, "skip")["state"] == "skipped"
    say(intro, "I teach programming.")
    calls = []

    def classify(passages):
        calls.append(passages)
        return ["interest"]

    monkeypatch.setattr(extract, "_classify", classify)
    worker.choose(thread, "now")
    wait_until(lambda: reflection.status(path, thread)["state"] == "ready")
    assert calls == [["I love hiking"]]
    assert {n["text"] for n in reflection.suggestions(path)} == {
        "Sage",
        "I write poems",
        "Always keep your replies short",
        "I love hiking",
    }
    assert owner.context(path) == [{"kind": "fact", "text": "I live in a small town"}]
