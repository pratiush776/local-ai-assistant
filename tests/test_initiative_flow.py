"""The stepped initiative trial finds its own question, with no model in GET or replies."""

from datetime import datetime

import pytest
import test_morning_api as api

from assistant.today import initiative, morning, week

demo = api.demo
ready = api.ready
OPEN = datetime.combine(week.FIRST, week.OPENING)


def lead(m):
    return next((f for f in m["findings"] if f["comparison"]), None)


def elective(m):
    return [
        f["kind"]
        for f in m["findings"]
        if f["kind"] != "update" and f["initiative"]["surface"] == "brief"
    ]


def respond(c, m, action, score=None):
    f = lead(m)
    data = {
        "revision": m["revision"],
        "action": action,
        "finding_id": f["id"],
        "version": f["version"],
    }
    if score is not None:
        data["score"] = score
    return c.post(api.PATH + "/morning", json=data)


@pytest.fixture
def seeded(ready, demo, monkeypatch):
    week.seed(demo, deeper=True)
    initiative.seed(demo, OPEN)
    monkeypatch.setattr(
        week,
        "_investigate",
        lambda kind, data, model: ["diagonal brace"] if kind == "study" else "",
    )
    week.prepare(demo, week.FIRST)
    calls = []

    def select(model, name, instruction, data, fields):
        assert "lighthouse" not in str(data) and "interval drills" not in str(data)
        calls.append(name)
        if name == "find_comparison":
            assert (
                "handwriting" not in data["goal"].lower()
                and "typing" not in data["goal"].lower()
            )
            return {"first": "handwriting", "second": "typing", "outcome": "recall"}
        assert name == "observation_match"
        return {"match": "observed"}

    monkeypatch.setattr(initiative.inquiry.investigate, "_ask", select)
    return calls


@pytest.fixture
def live(seeded, demo):
    initiative.prepare(demo, OPEN)
    return seeded


def test_discovery_has_no_preset_and_read_is_passive(ready, demo, live):
    state = api.get(ready)
    assert not api.execute("SELECT * FROM week_sources WHERE kind='comparison'")
    assert elective(state) == ["comparison"]
    f = lead(state)
    assert f["initiative"]["question"] and "Friday" in f["initiative"]["reason"]
    assert len(f["sources"]) == 2
    assert "lighthouse" not in str(state) and "chord accuracy" not in str(state)
    assert "Handwriting" in f["summary"] and "typing" in f["summary"]
    initiative.prepare(demo, OPEN)
    assert api.get(ready) == state
    assert live == ["find_comparison", "observation_match", "observation_match"]


def test_answer_stays_visible_and_survives_conflicting_measurement(ready, live):
    before = api.get(ready)
    now = (
        respond(ready, before, "answer_gap", "7/10")
        .raise_for_status()
        .json()["morning"]
    )
    assert elective(now) == ["comparison"] and not lead(now)["initiative"]["question"]
    assert lead(now)["comparison"]["state"] == "limited"
    assert "7/10" in lead(now)["summary"]
    assert respond(ready, before, "answer_gap", "5/10").status_code == 409
    assert respond(ready, now, "answer_gap", "6/10").status_code == 409
    future = api.post(ready, now, "next_day")
    assert lead(future)["comparison"]["state"] == "mixed"
    assert sorted(r["score"] for r in lead(future)["comparison"]["rows"]) == [
        5,
        6,
        7,
        8,
    ]
    reset = api.post(ready, future, "reset")
    assert lead(reset)["comparison"]["state"] == "gap"
    assert not api.execute("SELECT * FROM initiative_answers")


@pytest.mark.parametrize(
    "score", ["9/4", "1/0", "5", "7/10.0", "-1/5", "6/10 please", None]
)
def test_no_guess_or_silent_write(ready, live, score):
    m = api.get(ready)
    assert respond(ready, m, "answer_gap", score).status_code == 422
    assert api.get(ready) == m and not api.execute("SELECT * FROM initiative_answers")


@pytest.mark.parametrize("action", ["dismiss_finding", "skip_gap"])
def test_declining_does_not_backfill_optional_lead(ready, live, action):
    m = api.get(ready)
    result = respond(ready, m, action).raise_for_status().json()["morning"]
    assert not elective(result)
    assert result["findings"][0]["kind"] == "update"
    if action == "skip_gap":
        assert not lead(result)["initiative"]["question"]
    else:
        assert not lead(result)
        assert not lead(api.post(ready, result, "next_day"))
        assert live.count("find_comparison") == 1


def test_calendar_change_suppresses_stale_question_without_inference(ready, live):
    m = api.get(ready)
    api.execute("UPDATE events SET title='Club picnic' WHERE id='exam'")
    assert not elective(api.get(ready))
    assert respond(ready, m, "answer_gap", "5/10").status_code == 409
    assert not api.execute("SELECT * FROM initiative_answers")


def test_nonparticipant_edits_cannot_erase_reply(ready, demo, live):
    m = api.get(ready)
    now = respond(ready, m, "answer_gap", "5/10").raise_for_status().json()["morning"]
    api.execute(
        "UPDATE memories SET essence='updated' WHERE source_trace_id='decision:p9'"
    )
    assert lead(api.get(ready)) == lead(now)
    api.execute(
        "UPDATE memories SET essence='other' WHERE source_trace_id='decision:n3'"
    )
    initiative.prepare(demo, OPEN)
    assert "5/10" in lead(api.get(ready))["summary"]
    api.execute(
        "UPDATE memories SET essence='altered' WHERE source_trace_id='decision:h1'"
    )
    assert not lead(api.get(ready)) and not api.execute(
        "SELECT * FROM initiative_answers"
    )
    initiative.prepare(demo, OPEN)
    assert not lead(api.get(ready))


def test_permissions_and_revisions_checked_after_slow_discovery(
    ready, demo, seeded, monkeypatch
):
    check = initiative._check

    def delayed(message, notes, model):
        result = check(message, notes, model)
        if result:
            api.execute("UPDATE morning_demo SET revision=revision+1")
        return result

    monkeypatch.setattr(initiative, "_check", delayed)
    initiative.prepare(demo, OPEN)
    state = api.get(ready)
    assert state["night_status"] == "partial" and not lead(state)
    monkeypatch.setattr(initiative, "_check", check)
    recovered = api.post(ready, state, "advance")
    assert lead(recovered)
    api.execute("UPDATE week_sources SET allowed=0 WHERE kind='initiative'")
    assert not lead(api.get(ready)) and not api.execute("SELECT * FROM initiative_work")
    assert "no current" in morning.decision_answer(demo, "Which?")
