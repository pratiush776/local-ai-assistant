"""A source change must reach the brief, its explanation and its expired controls."""

import json
from datetime import timedelta

import pytest
import test_morning_api as api

from assistant.today import week, week_reply

demo = api.demo
ready = api.ready


def find(state, kind):
    return next((f for f in state["findings"] if f["kind"] == kind), None)


def ask(client, state, kind):
    result = find(state, kind)
    return client.post(
        api.PATH + "/ask",
        json={
            "id": result["id"],
            "version": result["version"],
            "revision": state["revision"],
            "question": "How did you reach that conclusion?",
        },
    )


@pytest.fixture
def investigation(ready, demo, monkeypatch):
    week.seed(demo)
    seen = []

    def work(kind, data, model):
        seen.append(kind)
        if kind == "study":
            if len(data["passages"]) == 3:
                return ["diagonal brace", "rigid panel"]
            return ["diagonal brace"]
        return "n68"

    monkeypatch.setattr(week, "_investigate", work)
    week.prepare(demo, week.FIRST)
    return seen


def test_seven_days_recheck_only_changes_and_carry_progress(ready, demo, investigation):
    state = api.get(ready)
    assert state["night_status"] == "ready" and len(state["findings"]) == 3
    assert find(state, "update")["sources"][1]["text"] == "West Hall 204"
    initial = find(state, "study")
    assert not initial["carried"] and not find(state, "discovery")["carried"]
    assert len(initial["sources"]) == 2 and initial["idea_id"] == "bridge"
    week.prepare(demo, week.FIRST)
    assert sorted(investigation) == ["discovery", "study"]
    for action in ["advance", "later", "start", "reveal", "next", "pause", "next_day"]:
        state = api.post(ready, state, action)
    assert state["phase"] == "paused" and state["exercise"]["index"] == 1
    assert find(state, "study")["version"] != initial["version"]
    assert not find(state, "study")["carried"]
    assert find(state, "discovery")["carried"]
    assert "both" in find(state, "study")["summary"]
    assert find(state, "study")["sources"][-1]["title"] == "Class handout"
    assert {i["id"] for i in state["ideas"]} == {"bridge"}
    assert sorted(investigation) == ["discovery", "study", "study"]
    state = api.post(ready, state, "next_day")
    state = api.post(ready, state, "advance")
    assert find(state, "study") is None and not state["exercise"]
    assert state["nudge"] is None
    state = api.post(ready, state, "next_day")
    assert state["night_status"] == "missed" and find(state, "discovery")
    assert find(state, "discovery")["carried"]
    for i in range(4, 7):
        state = api.post(ready, state, "next_day")
        assert state["at"].startswith((week.FIRST + timedelta(days=i)).isoformat())
        assert not state["findings"] and not state["nudge"] and not state["ideas"]
    assert not state["next_date"]
    api.post(ready, state, "next_day", 409)
    assert not api.execute("SELECT 1 FROM events WHERE origin='local'")


def test_discovery_disappears_on_conflict_or_revocation(ready, investigation):
    state = api.get(ready)
    assert find(state, "discovery")
    api.execute(
        "UPDATE events SET start='2026-12-19T11:00',end='2026-12-19T11:30' WHERE id='crit'"
    )
    assert not find(api.get(ready), "discovery")
    assert ask(ready, state, "discovery").status_code == 409
    api.execute(
        "UPDATE events SET start='2026-12-19T12:00',end='2026-12-19T13:00' WHERE id='crit'"
    )
    assert find(api.get(ready), "discovery")
    api.execute("UPDATE reminders SET date='2026-12-19',time='11:00'")
    assert not find(api.get(ready), "discovery")
    api.execute("UPDATE reminders SET done=1")
    assert find(api.get(ready), "discovery")
    api.execute("UPDATE week_sources SET allowed=0 WHERE kind='discovery'")
    assert not find(api.get(ready), "discovery")
    assert find(api.get(ready), "study")
    assert not api.execute("SELECT * FROM week_work WHERE kind='discovery'")


def test_changing_exam_does_not_erase_unrelated_discovery(ready, investigation):
    api.execute("UPDATE events SET title='New course' WHERE id='exam'")
    current = api.get(ready)
    assert not find(current, "study") and not current["exercise"]
    assert find(current, "discovery")


def test_read_only_question_rejects_stale_evidence_before_and_after_inference(
    ready, investigation, monkeypatch
):
    state = api.get(ready)

    def select(model, messages, schema, validate, **kwargs):
        payload = json.loads(messages[1]["content"])
        assert "connection" in payload["answers"] and "guide" not in str(payload)
        return validate({"key": "details"})

    monkeypatch.setattr(week_reply.local, "structured_output", select)
    response = ask(ready, state, "discovery")
    assert (
        response.status_code == 200 and response.headers["cache-control"] == "no-store"
    )
    assert "pencil" in response.json()["answer"]
    assert response.json()["sources"] == find(state, "discovery")["sources"]

    def revoke(*args, **kwargs):
        api.execute("DELETE FROM week_sources WHERE kind='discovery'")
        return "connection"

    monkeypatch.setattr(week_reply.local, "structured_output", revoke)
    for _ in range(2):
        result = ask(ready, state, "discovery")
        assert result.status_code == 409 and "pencil" not in result.text


def test_only_failed_step_retried_and_no_publish_after_source_change(
    ready, demo, monkeypatch
):
    week.seed(demo)
    calls = []

    def first(kind, *_):
        calls.append(kind)
        return None if kind == "study" else ""

    monkeypatch.setattr(week, "_investigate", first)
    week.prepare(demo, week.FIRST)
    state = api.get(ready)
    assert state["night_status"] == "partial" and not find(state, "discovery")
    assert not api.post(ready, state, "advance")["nudge"]

    def stale(kind, *_):
        calls.append(kind)
        api.execute("UPDATE week_sources SET allowed=0 WHERE kind='study'")
        return ["diagonal brace"]

    monkeypatch.setattr(week, "_investigate", stale)
    week.prepare(demo, week.FIRST)
    assert calls.count("study") == 2 and calls.count("discovery") == 1
    assert not api.execute("SELECT 1 FROM week_work WHERE kind='study'")
    assert not find(api.get(ready), "study")


def test_no_questions_or_day_switch_for_legacy_trial(ready):
    state = api.get(ready)
    assert not state["findings"] and not state["next_date"]
    api.post(ready, state, "next_day", 409)
    result = ready.post(
        api.PATH + "/ask",
        json={"revision": 0, "question": "why", "id": "x", "version": "a"},
    )
    assert result.status_code == 409
    result = ready.post(
        api.PATH + "/ask",
        json={"revision": 0, "question": " ", "id": "x", "version": "a"},
    )
    assert result.status_code == 422
