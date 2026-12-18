"""The real scheduler and both Today readers, with a scripted inference boundary."""

import json
from datetime import timedelta
from unittest.mock import Mock

import pytest
import test_product_knowledge as knowledge
import test_today_api as planner
from test_ren_profile import OPENING, PROFILE

from assistant.conversations import record, store
from assistant.today import chat_context, daily, project_reader, project_research

profile = planner.profile
batches = knowledge.batches
SETTINGS = "/v0/preparation"
TOPIC = "landscape photography exercises"


def message(path, text="I need to practice landscape photography."):
    thread = store.create_thread(db_path=path)
    record.append_user(thread, record.new_turn_id(), text, surface="web", db_path=path)
    return thread


def propose(data, *, model):
    source = data["messages"][0]
    return [
        project_reader._proposal(
            {
                "action": "practice landscape photography",
                "message_id": source["id"],
                "quote": source["text"],
            },
            source,
            data["notes"],
        )
    ]


@pytest.fixture
def setup(profile, monkeypatch):
    path, now = profile
    web = planner.client(profile)
    web.get("/v0/day?overview=true").raise_for_status()
    thread = message(path)
    infer = Mock(side_effect=propose)
    monkeypatch.setattr(project_reader, "propose", infer)
    return path, now, web, thread, infer


def configure(web, **kw):
    return web.put(SETTINGS, json={"enabled": True, **kw}).raise_for_status().json()


def test_once_per_local_day_restart_and_user_progress(setup):
    path, now, web, _, infer = setup
    worker = web.app.state.daily_worker
    assert web.get(SETTINGS).json()["state"] == "off"
    worker.run()
    assert not infer.called
    assert web.post(SETTINGS + "/run").status_code == 409
    configure(web, hour=8)
    worker.run()
    assert not infer.called
    now[0] += timedelta(hours=2)
    worker.run()
    state = worker.state()
    assert state["state"] == "ready" and state["count"] == 1
    key = state["projects"][0]["key"]
    m = planner.overview(web)
    assert m["suggested_id"] == key and m["ideas"][0]["minutes"] == 5
    view = json.loads(chat_context.tool(path, live=True).run())
    assert "photography" in view["suggested_now"]["activity"]
    assert not view["schedule"]
    ref = chat_context.Selection(
        app="today", view=m["view_id"], kind="idea", indices=[0]
    )
    assert "photography" in chat_context.selected(path, ref, live=True)
    step = "Frame one view in two ways"

    def update(**kw):
        return (
            web.post(SETTINGS + "/project", json={"key": key, "done": False, **kw})
            .raise_for_status()
            .json()
        )

    update(next_step=step)
    assert not chat_context.selected(path, ref, live=True)
    assert planner.overview(web)["ideas"][0]["title"] == step
    worker.run()
    assert infer.call_count == 1
    now[0] += timedelta(days=1)
    restarted = planner.client((path, now))
    restarted.app.state.daily_worker.run()
    assert planner.overview(restarted)["ideas"][0]["title"] == step
    assert restarted.get(SETTINGS).json()["state"] == "ready"
    assert infer.call_count == 1  # unchanged evidence needs no second inference
    assert update(done=True)["count"] == 0
    assert not planner.overview(restarted)["ideas"]
    assert update()["projects"][0]["next_step"] == step
    assert planner.overview(restarted)["ideas"][0]["title"] == step
    update(next_step="Frame a third view")
    assert update()["projects"][0]["next_step"] == step
    assert update()["projects"][0]["next_step"] is None
    assert not planner.overview(restarted)["items"]
    configure(web, hour=11)
    assert worker.state()["count"] == 1
    configure(web, enabled=False)
    assert worker.state()["state"] == "off" and not planner.overview(web)["ideas"]


def test_forget_clears_derived_data_and_newer_reports_suppress_stale_work(setup):
    path, _, web, thread, infer = setup
    configure(web)
    worker = web.app.state.daily_worker
    worker.run()
    key = worker.state()["projects"][0]["key"]
    web.post(
        SETTINGS + "/project",
        json={"key": key, "done": False, "next_step": "tree silhouettes"},
    ).raise_for_status()
    message(path, "I cancelled my landscape photography practice.")
    assert not planner.overview(web)["ideas"]
    assert infer.call_count == 1
    store.delete_chat(thread, discard=True, db_path=path)
    with daily.connect(path) as db:
        assert daily.read(db)["projects"] == "[]"
        assert (
            db.execute("SELECT count(*) FROM today_project_updates").fetchone()[0] == 0
        )
    assert (
        web.post(SETTINGS + "/project", json={"key": key, "done": True}).status_code
        == 409
    )


def test_extraction_race_never_republishes_withdrawn_sources(setup):
    path, _, web, thread, infer = setup
    configure(web)

    def change(data, *, model):
        store.delete_chat(thread, discard=True, db_path=path)
        return propose(data, model=model)

    infer.side_effect = change
    worker = web.app.state.daily_worker
    worker.run()
    assert infer.called and worker.state()["projects"] == []


def study():
    return {
        "summary": TOPIC,
        "insight": "Grid lines help with framing.",
        "limit": "Test under similar conditions.",
        "next_step": "Compare two compositions.",
        "sources": [
            {"title": "Example", "url": "https://example.org", "text": "Grid lines."},
            {"title": "Test", "url": "https://example.net", "text": "Framing."},
        ],
    }


def test_study_uses_only_approved_phrases_and_rechecks_every_run(setup, monkeypatch):
    path, now, web, _, infer = setup
    research = Mock(return_value=study())
    monkeypatch.setattr(project_research, "research", research)
    configure(web, topics=[TOPIC])
    worker = web.app.state.daily_worker
    worker.run()
    worker.run()
    assert research.call_count == 1
    assert research.call_args.args == (TOPIC,)
    m = planner.overview(web)
    assert {f["kind"] for f in m["findings"] if f.get("web")} == {"study", "personal"}
    assert "Compare two compositions." in m["ideas"][0]["steps"]
    assert "Grid lines" in chat_context.tool(path, live=True).run()
    now[0] += timedelta(days=1)
    assert not any(f.get("web") for f in planner.overview(web)["findings"])
    worker.run()
    assert research.call_count == 2 and infer.call_count == 1
    assert configure(web, topics=[])["count"] == 1
    assert not any(f.get("web") for f in planner.overview(web)["findings"])


def test_changed_grants_stop_lookup_and_stale_tabs_cannot_restart_it(
    setup, monkeypatch
):
    path, _, web, _, _ = setup
    worker = web.app.state.daily_worker

    def revoke(topic, *, allowed, model):
        assert allowed()
        configure(web, enabled=False)
        assert not allowed()
        return study()

    research = Mock(side_effect=revoke)
    monkeypatch.setattr(project_research, "research", research)
    assert (
        web.put(SETTINGS, json={"enabled": True, "topics": ["a@b.com"]}).status_code
        == 422
    )
    epoch = configure(web, topics=[TOPIC, "Still life photography"])["epoch"]
    worker.run()
    assert research.call_count == 1 and not worker.state()["count"]
    stale = {"If-Match": f'"{epoch}"'}
    assert web.put(SETTINGS, headers=stale, json={"enabled": True}).status_code == 409
    assert web.post(SETTINGS + "/run", headers=stale).status_code == 409
    with daily.connect(path) as db:
        assert TOPIC not in str(tuple(daily.read(db)))


def test_interrupted_run_keeps_finished_work_and_retries_only_missing_topics(
    setup, monkeypatch
):
    path, _, web, _, infer = setup
    research = Mock(side_effect=[study(), None, study()])
    monkeypatch.setattr(project_research, "research", research)
    configure(web, topics=[TOPIC, "Coastal photography techniques"])
    worker = web.app.state.daily_worker
    worker.run()
    assert worker.state()["state"] == "partial"
    view = json.loads(chat_context.tool(path, live=True).run())
    assert view["overnight"] == "partial" and view["suggested_now"]
    assert worker.state()["count"] == 2
    worker.run()
    assert research.call_count == 2
    with daily.connect(path, write=True) as db:
        db.execute("UPDATE today_preparation SET retry_at='2000-01-01'")
    retry = daily.Worker(path, worker.model)
    retry.run()
    assert retry.state()["state"] == "ready" and retry.state()["count"] == 3
    assert research.call_count == 3 and infer.call_count == 1
    assert research.call_args.args == ("Coastal photography techniques",)


def test_invalid_input_shutdown_and_busy_model_do_not_publish(setup):
    path, _, web, _, infer = setup
    configure(web)
    assert web.put(SETTINGS, json={"enabled": True, "hour": 24}).status_code == 422
    assert (
        web.put(
            SETTINGS, json={"enabled": True, "topics": ["https://example.com"]}
        ).status_code
        == 422
    )
    worker = daily.Worker(path, lambda: None, lambda: False)
    worker.run(force=True)
    assert not infer.called
    worker.available = lambda: True
    worker.closed.set()
    worker.run(force=True)
    assert not infer.called


def test_sample_and_new_conversation_share_the_product_overview(
    tmp_path, monkeypatch, batches
):
    from assistant.today import continuity, investigation, mira, morning, week
    from assistant.tools import store as tools

    path = tmp_path / "product.db"
    monkeypatch.setattr(tools, "DB_PATH", path)
    monkeypatch.setattr(tools, "_db_ready", False)
    monkeypatch.delenv("ASSISTANT_DEMO_CALENDAR", raising=False)
    mira.seed(profile=PROFILE)
    week.seed(path, deeper=True)
    continuity.seed(path, OPENING, discovery=True, product=True)
    with daily.connect(path, write=True) as db:
        investigation.seed(db, morning.sample_now(db))
        daily.configure(db, daily.Preferences(enabled=True, knowledge=True))
    thread = message(path)

    def discover(data, *, model):
        assert any("stars" in m["text"] for m in data["messages"])
        assert any("gold thread" in n["text"] for n in data["notes"])
        source = next(m for m in data["messages"] if m["thread"] == thread)
        return propose({"messages": [source], "notes": data["notes"]}, model=model)

    infer = Mock(side_effect=discover)
    monkeypatch.setattr(project_reader, "propose", infer)
    worker = daily.Worker(path, lambda: "test")
    worker.run()
    assert infer.call_count == 1 and worker.state()["state"] == "ready"
    view = morning.access(path, product=True).morning
    assert view.preparation_state == "ready"
    assert view.minutes_free == 97 and len(view.ideas) == 1
    assert "photography" in view.ideas[0].title
    assert "photography" in chat_context.snapshot(path)
    with daily.connect(path, write=True) as db:
        daily.configure(db, daily.Preferences())
    assert not morning.access(path, product=True).morning.ideas
    assert "photography" not in chat_context.snapshot(path)


def test_completion_in_new_chat_survives_refresh_and_unrelated_deletion(setup):
    path, _, web, _, infer = setup
    configure(web)
    worker = web.app.state.daily_worker
    other = message(path, "I need to repair a birdhouse.")

    def stale(data, *, model):
        source = next(m for m in data["messages"] if m["thread"] == other)
        return propose(data, model=model) + [
            project_reader._proposal(
                {
                    "action": "repair a birdhouse",
                    "message_id": source["id"],
                    "quote": source["text"],
                },
                source,
                [],
            )
        ]

    infer.side_effect = stale
    worker.run()
    assert worker.state()["count"] == 2
    message(path, "I completed the landscape photography exercise.")
    extra = message(path, "Good evening.")
    assert worker.state()["count"] == 1
    worker.run(force=True)
    assert worker.state()["state"] == "ready" and worker.state()["count"] == 1
    store.delete_chat(extra, discard=True, db_path=path)
    assert worker.state()["projects"][0]["action"] == "repair a birdhouse"


def test_missing_one_refresh_does_not_discard_the_users_next_step(setup):
    path, _, web, thread, infer = setup
    configure(web)
    worker = web.app.state.daily_worker
    worker.run()
    key = worker.state()["projects"][0]["key"]
    step = "Choose a framing"
    web.post(
        SETTINGS + "/project", json={"key": key, "done": False, "next_step": step}
    ).raise_for_status()
    infer.side_effect = lambda *a, **kw: []
    worker.run(force=True)
    assert not worker.state()["projects"]
    infer.side_effect = propose
    worker.run(force=True)
    assert worker.state()["projects"][0]["next_step"] == step
    store.delete_chat(thread, discard=True, db_path=path)
    with daily.connect(path) as db:
        assert not db.execute("SELECT * FROM today_project_updates").fetchall()
