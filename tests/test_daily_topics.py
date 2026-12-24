"""The daily look-up of approved topics: the real scheduler and both Today readers, with
a scripted search."""

import time
from datetime import timedelta
from unittest.mock import Mock

import pytest
import test_product_knowledge as knowledge
import test_today_api as planner
from test_ren_profile import OPENING, PROFILE

from assistant.api import private_chat
from assistant.today import daily, project_research

profile = planner.profile
batches = knowledge.batches
SETTINGS = "/v0/preparation"
TOPIC = "landscape photography exercises"
OTHER = "Coastal photography techniques"


def study(topic=TOPIC, **_):
    return {
        "summary": "Public sources · " + topic,
        "insight": "Grid lines help with framing.",
        "limit": project_research._LIMIT,
        "next_step": "Compare two compositions.",
        "sources": [
            {"title": "Example", "url": "https://example.org", "text": "Grid lines."},
            {"title": "Test", "url": "https://example.net", "text": "Framing."},
        ],
    }


@pytest.fixture
def research(monkeypatch):
    search = Mock(side_effect=study)
    monkeypatch.setattr(project_research, "research", search)
    return search


@pytest.fixture
def setup(profile, research):
    path, now = profile
    web = planner.client(profile)
    return path, now, web, research


def configure(web, *topics, **kw):
    saved = web.put(SETTINGS, json={"topics": topics, **kw}).raise_for_status().json()
    assert saved.keys() == {"hour", "topics", "epoch", "state", "checked_at"}
    return saved


def shown(web):
    return [f["summary"] for f in planner.overview(web)["findings"] if f.get("web")]


def searched(research):
    return [call.args[0] for call in research.call_args_list]


def test_with_no_topic_nothing_is_looked_up(setup):
    path, now, web, research = setup
    off = {"hour": 3, "topics": [], "state": "off", "checked_at": None}
    result = web.get(SETTINGS)
    assert result.json() == {**off, "epoch": 0}
    assert result.headers["cache-control"] == "no-store"
    assert daily.Worker(path.with_name("missing.db")).state() == result.json()
    assert configure(web, hour=1) == {**off, "epoch": 1, "hour": 1}
    now[0] += timedelta(days=1)
    web.app.state.daily_worker.run(force=True)
    assert web.post(SETTINGS + "/run").status_code == 409
    assert web.get(SETTINGS).json()["state"] == "off" and not research.called
    assert planner.overview(web)["preparation_state"] == "off"


def test_once_a_day_at_the_hour_and_after_a_restart(setup):
    path, now, web, research = setup
    worker = web.app.state.daily_worker
    assert configure(web, TOPIC, hour=8)["state"] == "idle"
    worker.run()
    assert not research.called  # it is seven
    now[0] += timedelta(hours=2)
    worker.run()
    worker.run()
    assert searched(research) == [TOPIC]
    done = worker.state()
    assert done["state"] == "ready" and done["checked_at"]
    assert shown(web) == ["Public sources · " + TOPIC]
    assert not planner.overview(web)["ideas"]
    # Another hour is no new permission: nothing is searched for again today.
    assert configure(web, TOPIC, hour=9)["state"] == "ready"
    worker.run()
    assert len(research.call_args_list) == 1
    now[0] += timedelta(days=1)
    restarted = planner.client((path, now))
    assert not shown(restarted)
    assert planner.overview(restarted)["preparation_state"] == "idle"
    restarted.app.state.daily_worker.run()
    assert searched(research) == [TOPIC, TOPIC] and len(shown(restarted)) == 1


def test_a_topic_added_is_looked_up_and_one_taken_away_takes_what_was_found(setup):
    path, _, web, research = setup
    worker = web.app.state.daily_worker
    configure(web, TOPIC)
    worker.run()
    assert configure(web, TOPIC, OTHER)["state"] == "idle"
    worker.run()
    assert searched(research) == [TOPIC, OTHER] and len(shown(web)) == 2
    configure(web, OTHER)
    assert shown(web) == ["Public sources · " + OTHER]
    with daily.connect(path) as db:
        assert TOPIC not in str(tuple(daily.read(db)))
    stopped = configure(web)
    assert stopped["state"] == "off" and stopped["checked_at"] is None
    assert not shown(web)
    with daily.connect(path) as db:
        assert OTHER not in str(tuple(daily.read(db)))
    assert configure(web, OTHER)["state"] == "idle"


def test_run_now_looks_every_topic_up_again(setup):
    _, _, web, research = setup
    worker = web.app.state.daily_worker
    epoch = configure(web, TOPIC)["epoch"]
    worker.run()
    with worker.lock:
        assert web.get(SETTINGS).json()["state"] == "running"
        assert web.post(SETTINGS + "/run").status_code == 409
    current = {"If-Match": f'"{epoch}"'}
    web.post(SETTINGS + "/run", headers=current).raise_for_status()
    until = time.monotonic() + 10
    while worker.state()["state"] == "running" and time.monotonic() < until:
        time.sleep(0.01)
    assert worker.state()["state"] == "ready"
    assert searched(research) == [TOPIC, TOPIC]


def test_a_topic_revoked_in_the_middle_stops_the_run_and_stale_tabs(setup):
    path, _, web, research = setup
    worker = web.app.state.daily_worker

    def revoke(topic, *, allowed):
        assert allowed()
        configure(web)
        assert not allowed()
        return study(topic)

    research.side_effect = revoke
    epoch = configure(web, TOPIC, OTHER)["epoch"]
    worker.run()
    assert searched(research) == [TOPIC] and not shown(web)
    stale = {"If-Match": f'"{epoch}"'}
    refused = web.put(SETTINGS, headers=stale, json={"topics": [TOPIC]})
    assert refused.status_code == 409
    assert web.post(SETTINGS + "/run", headers=stale).status_code == 409
    with daily.connect(path) as db:
        assert TOPIC not in str(tuple(daily.read(db)))


def test_an_interrupted_run_keeps_what_it_found_and_retries_the_rest(setup):
    path, _, web, research = setup
    research.side_effect = [study(), None, RuntimeError("no network"), study(OTHER)]
    configure(web, TOPIC, OTHER)
    worker = web.app.state.daily_worker
    worker.run()
    assert worker.state()["state"] == "partial" and len(shown(web)) == 1
    worker.run()
    assert research.call_count == 2  # not before the time to try again

    def retry():
        with daily.connect(path, write=True) as db:
            db.execute("UPDATE today_preparation SET retry_at='2000-01-01'")
        again = daily.Worker(path)
        again.run()
        return again.state()["state"]

    assert retry() == "failed" and len(shown(web)) == 1
    assert retry() == "ready" and len(shown(web)) == 2
    assert searched(research) == [TOPIC, OTHER, OTHER, OTHER]


@pytest.mark.parametrize(
    "bad",
    [
        {"hour": 24},
        {"topics": ["a@b.com"]},
        {"topics": ["https://example.com"]},
        {"topics": ["one topic", "two topics", "three topics", "four topics"]},
        {"enabled": True},
        {"knowledge": True},
    ],
)
def test_other_choices_are_refused(setup, bad):
    web = setup[2]
    assert web.put(SETTINGS, json={"topics": [TOPIC], **bad}).status_code == 422
    assert web.get(SETTINGS).json()["epoch"] == 0


def test_a_closed_app_and_a_busy_model_look_nothing_up(setup):
    path, _, web, research = setup
    configure(web, TOPIC)
    worker = daily.Worker(path, lambda: False)
    worker.run(force=True)
    worker.available = lambda: True
    worker.closed.set()
    worker.run(force=True)
    assert not research.called


def test_a_private_session_has_no_access(setup):
    web = setup[2]
    token = web.post("/v0/private").raise_for_status().json()["token"]
    headers = {private_chat.HEADER: token}
    assert web.get(SETTINGS, headers=headers).status_code == 403
    chosen = {"topics": [TOPIC]}
    assert web.put(SETTINGS, headers=headers, json=chosen).status_code == 403
    assert web.post(SETTINGS + "/run", headers=headers).status_code == 403
    web.delete("/v0/private", headers=headers).raise_for_status()
    assert web.get(SETTINGS).json()["epoch"] == 0


def test_the_sample_day_shows_a_topic_as_the_personal_one_does(
    tmp_path, monkeypatch, batches, research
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
        daily.configure(db, daily.Preferences(topics=[TOPIC]))
    worker = daily.Worker(path)
    worker.run()
    view = morning.access(path, product=True).morning
    assert view.preparation_state == "ready" and view.minutes_free == 97
    [found] = [f for f in view.findings if f.web]
    assert found.kind == "study" and found.web.next_step == "Compare two compositions."
    with daily.connect(path, write=True) as db:
        daily.configure(db, daily.Preferences())
    view = morning.access(path, product=True).morning
    assert not any(f.web for f in view.findings) and view.preparation_state == "off"
