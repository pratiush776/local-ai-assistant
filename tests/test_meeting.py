"""Boundaries between the introduction, regular learning, and history."""

from datetime import UTC, datetime, timedelta
from threading import Event

import pytest
import test_api_app as webapp
import test_desktop_profile as desktop

from assistant import owner
from assistant.agent import introductions
from assistant.api.meeting import Meeting
from assistant.conversations import harvest, record, retirement, store
from assistant.today import project_reader

profile = desktop.profile
start = webapp.start
START = datetime(2026, 12, 18, 13, tzinfo=UTC)


def create(web):
    return web.post("/v0/meeting").raise_for_status().json()["thread_id"]


def test_only_the_personal_app_has_an_introduction(profile):
    web = desktop.client(profile, desktop=False)
    assert web.post("/v0/meeting").status_code == 404
    assert web.get("/v0/owner").status_code == 404
    web = desktop.client(profile)
    assert web.get("/v0/profile").json() == desktop.FRESH
    create(web)
    assert web.get("/v0/profile").json() == {"name": "", "onboarded": True}
    assert web.get("/v0/preparation").json()["state"] == "off"
    web.put("/v0/profile", json={"name": "Jae"}).raise_for_status()
    create(web)
    assert desktop.client(profile).get("/v0/profile").json()["name"] == "Jae"


def test_six_hours_manual_save_project_reader_and_thirty_day_expiry(profile):
    path, _ = profile
    web = desktop.client(profile)
    t = create(web)
    text = "Call me River."
    record.append_user(
        t, "new", text, surface="web", db_path=path, now=START.isoformat()
    )
    owner.collect(path, t, "new", text)
    record.append_user(
        t,
        "next",
        "I need to finish my album tomorrow.",
        surface="web",
        db_path=path,
        now=START.isoformat(),
    )
    detail = web.get(f"/v0/threads/{t}").json()
    listed = web.get("/v0/threads").json()["threads"][0]
    for row in (listed, detail):
        assert row["meeting"] and row["memory"] == "none"
    assert web.post(f"/v0/threads/{t}/save").status_code == 409
    assert web.delete(f"/v0/threads/{t}?unsaved=save").status_code == 409
    with store.connect(path) as db:
        assert not project_reader.snapshot(db, knowledge=True)["messages"]
    after = START + timedelta(hours=6, minutes=1)
    assert retirement.retire_idle(after, db_path=path) == [t]

    def forbidden(*args):
        pytest.fail("an introductory conversation entered ordinary memory")

    assert not harvest.harvest_chat(t, after, distill=forbidden, db_path=path)
    assert harvest.harvest_pending(after, distill=forbidden, db_path=path) == []
    late = after + timedelta(days=30)
    store.set_pinned(t, True, db_path=path)
    assert harvest.delete_expired(late, db_path=path) == []
    store.set_pinned(t, False, db_path=path)
    assert harvest.delete_expired(late, db_path=path) == [t]
    assert web.get(f"/v0/threads/{t}").status_code == 404
    (name,) = web.get("/v0/owner").json()["notes"]
    assert name["text"] == "River" and not name["source"] and not name["thread_id"]
    with store.connect(path) as db:
        for table in ("thread_entries", "meeting_threads", "owner_processed"):
            assert not db.execute(f"SELECT * FROM {table}").fetchall()


def test_review_is_async_once_and_an_ordinary_thread_is_ignored(profile, monkeypatch):
    path, _ = profile
    web = desktop.client(profile)
    service = Meeting(path)
    t = create(web)
    ordinary = store.create_thread(db_path=path)
    started, finish = Event(), Event()
    calls = []

    def classify(parts):
        started.set()
        assert finish.wait(5)
        calls.extend(parts)
        return ["routine"]

    monkeypatch.setattr(owner.extract, "_classify", classify)
    text = "I paint on weekends."
    for key in (t, ordinary):
        record.append_user(key, "a", text, surface="web", db_path=path)
        service.answered(key)
    assert started.wait(5)
    worker = service.worker
    assert service.pending[t] and not owner.saved(path)
    service.answered(t)
    finish.set()
    worker.join(5)
    assert not service.pending and len(calls) == 1
    url = f"/v0/meeting/{t}"
    result = web.get(url)
    assert result.headers["cache-control"] == "no-store"
    (row,) = result.json()["notes"]
    assert row["state"] == "pending" and row["text"] in text
    key = "/v0/owner/" + row["id"]
    action = {"action": "dismiss", "revision": row["revision"]}
    assert web.post(key, json={**action, "revision": True}).status_code == 422
    assert web.post(key, json=action).status_code == 200
    assert web.post(key, json=action).status_code == 409
    assert web.get(url).json()["notes"] == []
    assert web.get("/v0/owner").json()["notes"] == []
    assert not owner.review(path, ordinary)
    service.close()


def test_opt_out_survives_quit_while_previous_speech_is_playing(profile, monkeypatch):
    path, _ = profile
    thread = create(desktop.client(profile))
    service = Meeting(path)
    paused, finish = Event(), Event()

    def speaking():
        paused.set()
        assert finish.wait(5)

    monkeypatch.setattr(owner.extract, "_classify", lambda _: ["interest"])
    record.append_user(thread, "a", "I like gardening.", surface="web", db_path=path)
    service.answered(thread, speaking)
    assert paused.wait(5)
    worker = service.worker
    try:
        record.append_user(
            thread, "b", "Please stop taking notes.", surface="web", db_path=path
        )
        service.answered(thread, speaking)
        assert owner.declined(path, thread)
        service.close()
    finally:
        finish.set()
        worker.join(5)
    assert owner.declined(path, thread) and not owner.review(path, thread)


def test_intro_does_not_promise_persistence_or_block_tasks():
    assert introductions.reviewed("I'll note that. Which part?", False) == "Which part?"
    assert (
        introductions.reviewed("Try a wide shot. What else?", True)
        == "Try a wide shot."
    )
    assert introductions.reviewed("Which shot?", True) == "Which shot?"
    assert (
        introductions.reviewed(
            "I’ll keep gardening in our notes. What do you grow?", False
        )
        == "What do you grow?"
    )
    assert introductions.recall("What am I building?")
    assert not introductions.recall("Search my documents to see what am I building")
    for task in (
        "Email Chen",
        "What's on my calendar?",
        "Remind me at 3",
        "Draw a circle",
        "Look up a recipe online",
    ):
        assert not introductions.social(task)
    assert introductions.private_memory("Call me Sam. Remember that I like walks.")
    assert not introductions.private_memory("What do you remember about my walks?")


def test_help_goes_beyond_an_acknowledgement_only_when_requested():
    request = "I have a draft and no idea where to start."
    assert introductions.needs_step(request, "A cyclist lost in the rain.")
    assert not introductions.needs_step(request, "I’d rather not.")
    assert not introductions.needs_step(
        "I like pictures.", "A cyclist lost in the rain."
    )
    assert introductions.incomplete("That's a nice detail.")
    assert not introductions.incomplete(
        "Open with the cyclist disappearing into the rain."
    )


def test_only_an_actionable_revision_is_seen_and_recorded(
    profile, model_server, start, monkeypatch
):
    path, _ = profile
    monkeypatch.setattr(owner.extract, "_classify", lambda parts: ["skip"] * len(parts))
    with webapp.serving(path, desktop=True) as web:
        model_server.script(
            webapp.reply("Which moment stands out?"),
            webapp.reply("That's a nice detail. What else?"),
            webapp.reply("Start with the cyclist. Cut to the empty road."),
        )
        t = create(web)
        webapp.whole_turn(web, t, "I have footage and no idea where to start.")
        response = webapp.whole_turn(web, t, "A cyclist waiting in the rain.", "second")
        assert (
            webapp.glued(response) == "Start with the cyclist. Cut to the empty road."
        )
        assert "nice detail" not in str(record.messages(t, db_path=path))
        assert web.get("/v0/owner").json()["notes"] == []
