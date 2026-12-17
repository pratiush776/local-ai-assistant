"""Only the opt-in fictional trial may follow leads across publications."""

import json

import pytest
import test_morning_api as api

from assistant.today import fieldwork, research, week, week_reply
from assistant.tools import store

demo = api.demo
ready = api.ready


def lead(state):
    return next((f for f in state["findings"] if f.get("research")), None)


def change_source(kind, fn):
    payload = json.loads(
        api.execute("SELECT material FROM week_sources WHERE kind=?", kind)[0][0]
    )
    fn(payload)
    api.execute(
        "UPDATE week_sources SET material=? WHERE kind=?", json.dumps(payload), kind
    )


def ask(client, state):
    f = lead(state)
    return client.post(
        api.PATH + "/ask",
        json={
            "id": f["id"],
            "version": f["version"],
            "revision": state["revision"],
            "question": "How could I try this?",
        },
    )


def dismiss(client, state, f):
    return client.post(
        api.PATH + "/morning",
        json={
            "action": "dismiss_finding",
            "revision": state["revision"],
            "finding_id": f["id"],
            "version": f["version"],
        },
    )


@pytest.fixture
def seeded(ready, demo, monkeypatch):
    week.seed(demo, deeper=True)
    calls = []

    def nominate(kind, data, model):
        calls.append(kind)
        return "k6" if kind == "discovery" else ["diagonal brace"]

    def select(interests, topic, passages, *, model):
        assert {p["id"] for p in passages} == {"s38", "s14", "s65"}
        assert "Ash Lane" not in str((interests, topic, passages))
        calls.append("technique")
        return "s14"

    monkeypatch.setattr(week, "_investigate", nominate)
    monkeypatch.setattr(fieldwork, "select", select)
    return calls


@pytest.fixture
def prepared(seeded, demo):
    week.prepare(demo, week.FIRST)
    return seeded


def test_recheck_conflict_resolution_missed_night_and_expiry(ready, demo, prepared):
    baseline = [
        api.execute("SELECT * FROM " + table)
        for table in ("events", "reminders", "drafts")
    ]
    wed = api.get(ready)
    f = lead(wed)
    assert f["research"]["decision"] == "confirmed" and len(f["sources"]) == 4
    assert "pencil" in f["research"]["next_step"] and "Pine Street" in str(f)
    assert "Ash Lane" not in str(wed)
    assert not wed["nudge"] and f["idea_id"] is None
    week.prepare(demo, week.FIRST)
    thu = api.post(ready, wed, "next_day")
    dispute = lead(thu)
    assert f["id"] == dispute["id"] and f["version"] != dispute["version"]
    assert dispute["research"]["decision"] == "uncertain" and not dispute["carried"]
    assert dispute["research"]["next_step"] is None and "Drawing club" not in str(thu)
    assert "Pine Street" not in str(thu) and "11:30 AM" in str(dispute)
    assert ask(ready, wed).status_code == 409
    assert dismiss(ready, thu, f).status_code == 409
    fri = api.post(ready, thu, "next_day")
    restored = lead(fri)
    assert not restored["carried"] and restored["research"]["decision"] == "confirmed"
    assert "Ash Lane" in restored["research"]["check"] and "Pine Street" not in str(fri)
    assert restored["version"] not in (f["version"], dispute["version"])
    assert prepared.count("technique") == prepared.count("discovery") == 1
    sat = api.post(ready, fri, "next_day")
    assert sat["night_status"] == "missed"
    assert (
        lead(sat)["carried"] and lead(sat)["research"]["checked_on"] == fri["at"][:10]
    )
    for _ in range(3):
        sat = api.post(ready, sat, "advance")
    assert not lead(sat)
    assert baseline == [
        api.execute("SELECT * FROM " + table)
        for table in ("events", "reminders", "drafts")
    ]


def test_dismiss_only_one_lead_across_restarts_and_corrections(ready, demo, prepared):
    wed = api.get(ready)
    assert dismiss(ready, wed, wed["findings"][0]).status_code == 409
    f = lead(wed)
    resp = dismiss(ready, wed, f)
    assert resp.status_code == 200 and not lead(resp.json()["morning"])
    assert ask(ready, wed).status_code == 409
    assert dismiss(ready, wed, f).status_code == 409
    week.prepare(demo, week.FIRST)
    client = api.client(demo)
    state = api.get(client)
    assert [x["kind"] for x in state["findings"]] == ["update", "study"]
    for _ in range(3):
        state = api.post(client, state, "next_day")
        assert not lead(state)
    assert prepared.count("technique") == 1
    assert lead(api.post(client, state, "reset"))


def test_live_calendar_and_source_withdrawal(ready, demo, prepared):
    state = api.get(ready)
    api.execute("UPDATE reminders SET date='2026-12-19',time='11:59'")
    assert not lead(api.get(ready)) and ask(ready, state).status_code == 409
    api.execute("UPDATE reminders SET done=1")
    assert lead(api.get(ready))
    api.execute("DELETE FROM week_sources WHERE kind='research/workshops'")
    assert ask(ready, state).status_code == 409
    assert not api.execute("SELECT * FROM week_work WHERE kind='research'")
    week.prepare(demo, week.FIRST)
    current = lead(api.get(ready))
    assert (
        current
        and len(current["sources"]) == 3
        and not current["research"]["next_step"]
    )
    api.execute("UPDATE week_sources SET allowed=0 WHERE kind LIKE 'research/%'")
    week.prepare(demo, week.FIRST)
    current = api.get(ready)
    assert not lead(current) and any(f["kind"] == "study" for f in current["findings"])
    with store.connect() as db:
        assert research.enabled(db)


def test_refuse_stale_answer_while_model_is_working(ready, prepared, monkeypatch):
    def revoke(*args, **kwargs):
        api.execute("UPDATE week_sources SET allowed=0 WHERE kind='research/workshops'")
        return "technique"

    monkeypatch.setattr(week_reply.local, "structured_output", revoke)
    resp = ask(ready, api.get(ready))
    assert resp.status_code == 409 and "courtyard" not in resp.text


def test_no_publish_when_revoked_during_selection(ready, demo, seeded, monkeypatch):
    def drop(*args, **kwargs):
        api.execute("DELETE FROM week_sources WHERE kind='discovery'")
        return "s14"

    monkeypatch.setattr(fieldwork, "select", drop)
    week.prepare(demo, week.FIRST)
    assert not lead(api.get(ready))
    assert not api.execute(
        "SELECT * FROM week_work WHERE kind IN ('research','discovery')"
    )


def test_dawn_correction_replaces_old_detail(ready, demo, seeded):
    def update(source):
        r = source["records"][0]
        source["records"].append(
            {
                **r,
                "id": "v15",
                "published": "2026-12-16T06:00:00",
                "detail": "Use the front entrance.",
            }
        )

    change_source("research/venue", update)
    week.prepare(demo, week.FIRST)
    current = lead(api.get(ready))
    assert "front entrance" in str(current) and "Pine Street" not in str(current)


def test_missing_id_and_failed_selection_never_display_unverified_material(
    ready, demo, seeded, monkeypatch
):
    def corrupt(source):
        source["passages"].extend(
            [
                None,
                {},
                {
                    "id": None,
                    "title": "Bad guide",
                    "text": "Unverified step",
                    "published": "2026-12-10T15:00:00",
                },
            ]
        )

    change_source("research/workshops", corrupt)
    with monkeypatch.context() as patch:
        patch.setattr(fieldwork, "select", lambda *a, **k: None)
        week.prepare(demo, week.FIRST)
    first = api.get(ready)
    assert first["night_status"] == "partial" and "Unverified step" not in str(first)
    assert lead(first)["research"]["next_step"] is None
    week.prepare(demo, week.FIRST)
    retry = api.get(ready)
    assert retry["night_status"] == "ready" and lead(retry)["research"]["next_step"]
    assert seeded.count("discovery") == 1


@pytest.mark.parametrize("change", ["over_budget", "full", "same_source", "mistimed"])
def test_do_not_surface_or_prepare_an_unusable_new_lead(ready, demo, seeded, change):
    if change == "full":
        change_source("research/venue", lambda s: s["records"][0].update(status="full"))
    elif change == "mistimed":
        change_source(
            "research/venue",
            lambda s: s["records"][0].update(start="2026-12-19T11:30:00"),
        )
    elif change == "same_source":
        api.execute("DELETE FROM week_sources WHERE kind='research/organizer'")
        change_source(
            "research/venue",
            lambda s: s["records"][0].update(publisher="Neighborhood bulletin"),
        )
    else:
        change_source("discovery", lambda d: d["notices"][2].update(cost_cents=1800))
        for key in ("venue", "organizer"):
            change_source(
                "research/" + key, lambda s: s["records"][0].update(cost_cents=1800)
            )
    week.prepare(demo, week.FIRST)
    assert not lead(api.get(ready)) and "technique" not in seeded


def test_replaced_report_can_correct_prior_advice_without_retaining_old_text(
    ready, demo, prepared
):
    old = api.get(ready)
    assert lead(old)["research"]["decision"] == "confirmed"

    def close(payload):
        payload["records"][0].update(
            status="cancelled", detail="The courtyard is closed for repairs."
        )

    change_source("research/venue", close)
    assert not lead(api.get(ready))
    week.prepare(demo, week.FIRST)
    new = api.get(ready)
    assert lead(new)["research"]["decision"] == "blocked"
    assert "closed for repairs" in lead(new)["research"]["check"]
    assert "Pine Street" not in str(new) and "shadows" not in str(lead(new))
    assert ask(ready, old).status_code == 409
    api.execute("UPDATE week_sources SET allowed=0 WHERE kind='discovery'")
    assert not api.execute(
        "SELECT * FROM week_work WHERE kind IN ('research','supported')"
    )
    assert not lead(api.get(ready))


def test_only_permitted_question_topics_currently_available(
    ready, demo, prepared, monkeypatch
):
    def choose(model, messages, schema, validate, **kw):
        payload = json.loads(messages[1]["content"])
        assert "unknown" in payload["topics"]
        assert list(payload["topics"]) == schema["properties"]["key"]["enum"]
        assert "shadows" not in str(payload)
        return validate({"key": "technique"})

    monkeypatch.setattr(week_reply.local, "structured_output", choose)
    m = api.get(ready)
    assert "shadows" in ask(ready, m).json()["answer"]
    dispute = api.post(ready, m, "next_day")
    response = ask(ready, dispute)
    assert (
        "shadows" not in response.text
        and "can’t establish" in response.json()["answer"]
    )
