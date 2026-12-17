"""A changed deadline can inform the day but never authorizes a delivery."""

import json
from datetime import datetime

import pytest
import test_morning_api as api

from assistant.today import initiative, initiative_chat, practical, week

demo = api.demo
ready = api.ready
OPEN = datetime.combine(week.FIRST, week.OPENING)


@pytest.fixture
def trial(ready, demo, monkeypatch):
    week.seed(demo, deeper=True)
    initiative.seed(demo, OPEN)
    practical.seed(demo)
    monkeypatch.setattr(
        week,
        "_investigate",
        lambda kind, data, model: ["diagonal brace"] if kind == "study" else "",
    )
    monkeypatch.setattr(initiative, "_check", lambda *a, **kw: [])
    calls = []

    def pick(model, name, instruction, data, fields):
        assert all(
            s not in str(data)
            for s in ("Private supplier", "Oak Lane", "Design studio")
        )
        calls.append(data)
        return {"subject": "printed portfolio boards"}

    monkeypatch.setattr(practical.logistics_evidence.investigate, "_ask", pick)
    week.prepare(demo, week.FIRST)
    initiative.prepare(demo, OPEN)
    practical.prepare(demo, OPEN)
    return calls


def current(m):
    return next((f for f in m["findings"] if f["logistics"]), None)


def reply(c, m, action, **extras):
    f = current(m)
    return c.post(
        api.PATH + "/morning",
        json=dict(
            action=action,
            revision=m["revision"],
            finding_id=f["id"],
            version=f["version"],
            **extras,
        ),
    )


def inputs():
    return [
        api.execute("SELECT * FROM " + table)
        for table in ("events", "reminders", "drafts")
    ]


def save(data):
    api.execute(
        "UPDATE week_sources SET material=? WHERE kind='practical'", json.dumps(data)
    )


def test_update_rechecks_before_actions(ready, demo, trial):
    before = inputs()
    first = api.get(ready)
    assert first["practical"] and current(first)["initiative"]["surface"] == "brief"
    assert "3 PM" in current(first)["summary"]
    assert "2:50 PM" in current(first)["logistics"]["next_step"]
    assert all(
        s not in str(first)
        for s in ("1 PM today", "Private supplier", "Oak Lane", "bound journals")
    )
    practical.prepare(demo, OPEN)
    assert len(trial) == 1
    second = api.post(ready, first, "advance")
    assert (
        "1 PM" in current(second)["summary"]
        and "3 PM" not in current(second)["summary"]
    )
    assert "12:50 PM" in current(second)["logistics"]["next_step"]
    assert len(trial) == 2
    stale = {**first, "revision": second["revision"]}
    assert reply(ready, stale, "handled").status_code == 409
    assert reply(ready, second, "ready_at", time="08:55").status_code == 409
    later = api.post(ready, second, "advance")
    expired = api.post(ready, later, "advance")
    assert current(expired)["logistics"]["state"] == "warning"
    assert "Try Northside" not in current(expired)["summary"]
    assert inputs() == before


@pytest.mark.parametrize("action", ["handled", "dismiss_finding"])
def test_suppresses_a_resolved_decision(ready, demo, trial, action):
    before = inputs()
    done = reply(ready, api.get(ready), action).raise_for_status().json()["morning"]
    assert not current(done)
    assert not any(
        f["kind"] != "update" and f["initiative"]["surface"] == "brief"
        for f in done["findings"]
    )
    later = api.post(ready, done, "advance")
    assert not current(later)
    assert not current(api.post(ready, later, "next_day"))
    assert len(trial) == 1 and inputs() == before
    assert current(api.post(ready, api.get(ready), "reset"))


def test_unknown_time_answer_is_scoped_and_reversible(ready, demo, trial):
    data = json.loads(practical.FIXTURE.read_text())
    data["goal"]["text"] = data["goal"]["text"].split(" My files")[0]
    save(data)
    assert not current(api.get(ready))
    practical.prepare(demo, OPEN)
    m = api.get(ready)
    assert current(m)["logistics"]["question"].count("?") == 1
    assert reply(ready, m, "ready_at", time="30:00").status_code == 422
    resolved = (
        reply(ready, m, "ready_at", time="11:30").raise_for_status().json()["morning"]
    )
    assert "Northside" in current(resolved)["summary"]
    assert any(s["title"] == "Your reply" for s in current(resolved)["sources"])
    assert len(trial) == 2
    api.execute("UPDATE week_sources SET allowed=0 WHERE kind='practical'")
    assert not current(api.get(ready))
    assert not api.execute("SELECT * FROM practical_response")
    assert reply(ready, resolved, "handled").status_code == 409


def test_calendar_change_uses_actual_availability_without_model(ready, demo, trial):
    m = api.get(ready)
    api.execute("""INSERT INTO events(id,title,start,end,location,participants,description,organizer,origin)
      VALUES('busy','Long workshop','2026-12-16T11:20:00','2026-12-16T15:10:00','','','','','demo')""")
    assert current(api.get(ready))["logistics"]["state"] == "warning"
    assert reply(ready, m, "handled").status_code == 409
    api.execute("DELETE FROM events WHERE title='Design critique'")
    assert not current(api.get(ready))
    assert len(trial) == 1


def test_removed_permission_during_model_call(ready, demo, trial, monkeypatch):
    save(json.loads(practical.FIXTURE.read_text()))
    extract = practical.logistics_evidence.extract

    def changed(*a, **kw):
        result = extract(*a, **kw)
        api.execute("UPDATE week_sources SET allowed=0 WHERE kind='practical'")
        return result

    monkeypatch.setattr(practical.logistics_evidence, "extract", changed)
    practical.prepare(demo, OPEN)
    assert not api.execute("SELECT * FROM practical_work")
    assert not current(api.get(ready))


def test_ambiguous_citation_cannot_overwrite_a_source(ready, demo, trial):
    data = json.loads(practical.FIXTURE.read_text())
    data["notices"].append(dict(data["notices"][1], id="b9"))
    save(data)
    practical.prepare(demo, OPEN)
    assert not current(api.get(ready)) and len(trial) == 1


def test_answer_cannot_follow_a_different_goal_or_event(ready, demo, trial):
    data = json.loads(practical.FIXTURE.read_text())
    data["goal"]["text"] = data["goal"]["text"].split(" My files")[0]
    save(data)
    practical.prepare(demo, OPEN)
    reply(ready, api.get(ready), "ready_at", time="11:30").raise_for_status()
    api.execute(
        "UPDATE events SET start='2026-12-17T10:45:00' WHERE title='Design critique'"
    )
    practical.prepare(demo, OPEN)
    assert current(api.get(ready))["logistics"]["question"]
    save(json.loads(practical.FIXTURE.read_text()))
    practical.prepare(demo, OPEN)
    assert "Your reply" not in str(current(api.get(ready)))
    assert not api.execute("SELECT * FROM practical_response")


def equipment(demo, monkeypatch):
    save(json.loads(practical.EQUIPMENT.read_text()))

    def select(model, name, instruction, data, fields):
        assert all(
            label not in str(data)
            for label in [
                "Members Desk",
                "Student board",
                "Design studio",
                "Renew the library",
            ]
        )
        assert "document camera" in data["choices"]
        return {"subject": "document camera"}

    monkeypatch.setattr(practical.logistics_evidence.investigate, "_ask", select)
    practical.prepare(demo, OPEN)


def test_trip_and_competing_offer_update_without_writes(
    ready, demo, trial, monkeypatch
):
    equipment(demo, monkeypatch)
    before = inputs()
    first = api.get(ready)
    lead = current(first)
    assert "Lens Library" in lead["summary"] and "1 PM" in lead["summary"]
    assert "delivery by 5 PM" in lead["logistics"]["reason"]
    assert "45" in lead["logistics"]["reason"] and not first["suggestions_paused"]
    assert "Lens Library" in initiative_chat.answer(
        demo, "duration", "What about the document camera?"
    )
    assert "45" in initiative_chat.answer(
        demo, "duration", "How long would the round trip take?"
    )
    assert "12:50 PM" in initiative_chat.answer(
        demo, "duration", "How late can I wait?"
    )
    assert all(
        s not in str(lead["sources"])
        for s in ("Members Desk", "Studio lights", "Student board", "9:30 AM")
    )
    revised = api.post(ready, first, "advance")
    assert current(revised)["logistics"]["last_start"] == "2026-12-16T09:20:00"
    assert "9:20 AM" in current(revised)["summary"]
    assert "9:30 AM" in current(revised)["logistics"]["reason"]
    assert "9:20 AM" in initiative_chat.answer(
        demo, "duration", "How late can I leave it?"
    )
    assert revised["minutes_free"] == 32 and revised["suggestions_paused"]
    assert revised["nudge"] is None and revised["phase"] == "brief"
    assert revised["can_start"] and revised["ideas"]
    stale = {**first, "revision": revised["revision"]}
    assert reply(ready, stale, "handled").status_code == 409
    expired = api.post(ready, revised, "advance")
    assert current(expired)["logistics"]["state"] == "warning"
    assert not expired["suggestions_paused"]
    assert inputs() == before


def test_one_due_point_can_close_a_short_opening(ready, demo, trial, monkeypatch):
    equipment(demo, monkeypatch)
    revised = api.post(ready, api.get(ready), "advance")
    api.execute("UPDATE reminders SET time='09:24' WHERE date='2026-12-16'")
    assert current(api.get(ready))["logistics"]["state"] == "warning"
    assert reply(ready, revised, "handled").status_code == 409
    api.execute("UPDATE reminders SET done=1 WHERE date='2026-12-16'")
    assert current(api.get(ready))["logistics"]["state"] == "fallback"


def test_older_extraction_without_trip_information_is_revoked(ready, demo, trial):
    api.execute("UPDATE practical_work SET proof='old-reader'")
    assert not current(api.get(ready))
    practical.prepare(demo, OPEN)
    assert current(api.get(ready)) and len(trial) == 2


def test_handling_the_urgent_item_does_not_trigger_a_new_nudge(
    ready, demo, trial, monkeypatch
):
    equipment(demo, monkeypatch)
    revised = api.post(ready, api.get(ready), "advance")
    result = reply(ready, revised, "handled").raise_for_status().json()["morning"]
    assert not result["suggestions_paused"]
    assert not current(result) and not result["nudge"]
    assert result["ideas"]


def test_same_id_cancelled_need_drops_all_optional_advice_about_it(ready, demo, trial):
    old = api.get(ready)
    data = json.loads(practical.FIXTURE.read_text())
    data["goal"]["text"] += " The critique was called off."
    save(data)
    practical.prepare(demo, OPEN)
    assert not current(api.get(ready))
    assert reply(ready, old, "handled").status_code == 409
    assert len(trial) == 1
