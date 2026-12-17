"""Only the opted-in demo receives a fictional timeline. No real model or accounts."""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from assistant.api import app
from assistant.today import mira, morning, recall
from assistant.tools import store

PATH = "/v0/day"


@pytest.fixture
def demo(tmp_path, monkeypatch):
    db = tmp_path / "morning.db"
    monkeypatch.setattr(store, "DB_PATH", db)
    monkeypatch.setattr(store, "_db_ready", False)
    monkeypatch.delenv("ASSISTANT_DEMO_CALENDAR", raising=False)
    mira.seed()
    return db


def client(db, *, enabled=True):
    return TestClient(
        app.create_app(db_path=db, morning_demo=enabled),
        base_url="http://127.0.0.1:8000",
    )


def get(c):
    result = c.get(PATH)
    assert result.headers["cache-control"] == "no-store"
    return result.raise_for_status().json()["morning"]


def post(c, state, action, status=200):
    result = c.post(
        PATH + "/morning", json={"revision": state["revision"], "action": action}
    )
    assert result.status_code == status, result.text
    if status == 200:
        assert result.headers["cache-control"] == "no-store"
        return result.json()["morning"]


@pytest.fixture
def ready(demo, monkeypatch):
    calls = []

    def select(model, messages, schema, validate, **kw):
        assert model == "local-test"
        assert json.loads(messages[1]["content"]) == {
            k: p["text"]
            for k, p in zip(
                ("first", "second"),
                json.loads(mira.FIXTURE.read_text())["knowledge"][0]["passages"],
                strict=True,
            )
        }
        calls.append(kw["purpose"])
        return validate(
            {"first": "compression and tension", "second": "diagonal brace"}
        )

    monkeypatch.setattr(recall.local, "structured_output", select)
    assert mira.prepare(demo, model="local-test")
    assert mira.prepare(demo, model="local-test")
    assert calls == ["prepare_recall"]
    monkeypatch.setattr(
        recall.local,
        "structured_output",
        lambda *a, **kw: pytest.fail("inference during use"),
    )
    return client(demo)


def execute(sql, *args):
    with store.connect() as db:
        return db.execute(sql, args).fetchall()


def test_explicit_profile_only(demo):
    with pytest.raises(FileExistsError):
        mira.seed()
    ordinary = client(demo, enabled=False)
    assert "morning" not in ordinary.get(PATH).json()
    assert ordinary.post(
        PATH + "/morning", json={"action": "reset", "revision": 0}
    ).status_code in {404, 405}
    web = client(demo)
    assert web.get(PATH + "?offset=1").status_code == 422
    assert (
        web.post(
            PATH + "/morning", json={"action": "advance", "revision": 0, "at": "08:00"}
        ).status_code
        == 422
    )
    assert (
        web.post(
            PATH + "/morning",
            json={"action": "reset", "revision": 0},
            headers={"Origin": "https://other.invalid"},
        ).status_code
        == 403
    )


def test_schedule_details_read_current_notes_for_the_matching_entry(demo):
    web = client(demo)
    note = "Bring the binder.\nAsk for <two> copies."
    execute("UPDATE reminders SET note=?", note)
    execute("UPDATE events SET description='Use the side door' WHERE id='studio'")
    event, reminder, exam = get(web)["items"]
    assert event["note"] == "Use the side door"
    assert reminder["note"] == note
    assert not exam.get("note")

    execute("UPDATE reminders SET note='   '")
    assert not get(web)["items"][1].get("note")
    execute("UPDATE reminders SET note=?, done=1", note)
    assert all(item.get("note") != note for item in get(web)["items"])


def test_complete_morning_and_reopen(ready, demo):
    def snapshot():
        return [
            execute(f"SELECT * FROM {t}") for t in ("events", "reminders", "drafts")
        ]

    fixed = snapshot()
    s = get(ready)
    assert s["phase"] == "brief" and s["minutes_free"] == 62
    event, reminder, exam = s["items"]
    assert (
        event["location"] == "West Hall 204"
        and event["update"]["location"] == "West Hall 210"
    )
    assert event["leave_at"].endswith("09:50:00")
    assert reminder["kind"] == "reminder" and exam["kind"] == "upcoming"
    assert "sketchbooks" not in json.dumps(s)
    s = post(ready, s, "advance")
    assert s["phase"] == "offer" and s["minutes_free"] == 32
    assert s["exercise"]["prompt"] is None
    s = post(ready, s, "start")
    assert "____" in s["exercise"]["prompt"]
    assert "compression" not in json.dumps(s)
    post(ready, s, "next", 409)
    s = post(ready, s, "reveal")
    assert s["exercise"]["answer"] == "compression and tension"
    assert "diagonal" not in json.dumps(s)
    p = post(ready, s, "pause")
    assert "compression" not in json.dumps(p)
    c = client(demo)
    assert get(c) == p
    s = post(c, p, "resume")
    assert s["exercise"]["answer"] == "compression and tension"
    s = post(c, s, "next")
    assert s["exercise"]["index"] == 1 and s["exercise"]["source"] is None
    s = post(c, s, "reveal")
    assert s["exercise"]["answer"] == "diagonal brace"
    s = post(c, s, "next")
    assert s["phase"] == "done" and not s["can_start"]
    post(c, s, "start", 409)
    assert snapshot() == fixed


@pytest.mark.parametrize("action", ["later", "quiet"])
def test_choice_survives_refresh_and_keeps_a_direct_request_possible(ready, action):
    offer = post(ready, get(ready), "advance")
    s = post(ready, offer, action)
    assert get(ready) == s and s["phase"] == action
    post(ready, offer, "start", 409)
    assert post(ready, s, "start")["phase"] == "active"


def test_atomic_stale_tab_rejection(ready, demo):
    s = get(ready)

    def advance(_):
        return (
            client(demo)
            .post(
                PATH + "/morning", json={"action": "advance", "revision": s["revision"]}
            )
            .status_code
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(advance, range(2))) == [200, 409]
    assert get(ready)["phase"] == "offer"


def test_too_late_or_calendar_changed(ready):
    s = post(ready, get(ready), "advance")
    execute("UPDATE events SET start='2026-12-16T09:40:00' WHERE id='studio'")
    assert get(ready)["minutes_free"] == 12
    assert get(ready)["items"][0]["update"] is None
    execute("UPDATE events SET start='2026-12-16T09:30:00' WHERE id='studio'")
    post(ready, s, "start", 409)
    assert not get(ready)["can_start"]
    execute("UPDATE events SET start='2026-12-16T10:00:00' WHERE id='studio'")
    late = post(ready, get(ready), "advance")
    assert (
        late["minutes_free"] == 4 and late["phase"] == "brief" and not late["can_start"]
    )
    post(ready, late, "start", 409)
    assert post(ready, late, "reset")["phase"] == "brief"


def test_fresh_reminder_blocks_offer_and_missing_mail_is_explicit(ready):
    s = post(ready, get(ready), "advance")
    execute("UPDATE reminders SET time='09:24'")
    post(ready, s, "start", 409)
    execute("UPDATE reminders SET done=1")
    execute("UPDATE morning_demo SET mail_available=0")
    s = get(ready)
    assert not s["mail_available"] and s["items"][0]["update"] is None
    assert [i["kind"] for i in s["items"]] == ["event", "upcoming"]
    execute(
        """UPDATE morning_demo SET mail_available=1,inbox=json_set(inbox,'$.mail',json('[]'))"""
    )
    assert get(ready)["exercise"] and get(ready)["items"][0]["update"] is None


@pytest.mark.parametrize(
    "mutation",
    [
        "UPDATE morning_demo SET granted=0",
        "UPDATE morning_demo SET context=json_remove(context,'$.messages[1]')",
        "UPDATE morning_demo SET context=json_remove(context,'$.knowledge[0]')",
        "UPDATE morning_demo SET context=json_set(context,'$.knowledge[0].passages[0].text','A conflicting claim')",
        "DELETE FROM events WHERE id='exam'",
    ],
)
def test_revoke_before_reveal(ready, mutation):
    s = post(ready, get(ready), "start")
    execute(mutation)
    post(ready, s, "reveal", 409)
    assert get(ready)["exercise"] is None
    assert execute("SELECT exercise FROM morning_demo")[0][0] is None


def test_tamper_never_shown(ready):
    s = post(ready, get(ready), "start")
    execute(
        """UPDATE morning_demo SET exercise=json_set(exercise,'$[0].answer','fabricated')"""
    )
    assert get(ready)["exercise"] is None
    post(ready, s, "reveal", 409)


def test_expired_goal_never_authorizes(ready):
    with store.connect() as db:
        row = db.execute("SELECT * FROM morning_demo").fetchone()
        assert not mira.authorized_notes(db, row, datetime(2026, 12, 18, 9))


def test_revocation_while_generating(demo, monkeypatch):
    def withdraw(model, messages, schema, validate, **kw):
        execute("UPDATE morning_demo SET granted=0")
        return validate({"first": "compression", "second": "diagonal brace"})

    monkeypatch.setattr(recall.local, "structured_output", withdraw)
    assert not mira.prepare(demo)
    assert execute("SELECT exercise FROM morning_demo")[0][0] is None


def test_model_offline_keeps_facts(demo, monkeypatch):
    monkeypatch.setattr(recall, "prepare", lambda *a, **kw: [])
    assert not mira.prepare(demo)
    s = morning.access(demo).morning
    assert len(s.items) == 3 and not s.can_start and not s.exercise
