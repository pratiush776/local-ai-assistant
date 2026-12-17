"""Follow one question through real Knowledge, the brief and both ways to ask."""

import json
from datetime import datetime

import pytest
import test_morning_api as api

from assistant.today import decision, morning, week, week_reply
from assistant.today.findings import Observation

demo = api.demo
ready = api.ready
OPEN = datetime.combine(week.FIRST, week.OPENING)


def find(state):
    return next((f for f in state["findings"] if f.get("comparison")), None)


@pytest.fixture
def checked(ready, demo, monkeypatch):
    week.seed(demo, deeper=True)
    decision.seed(demo, OPEN)
    monkeypatch.setattr(
        week,
        "_investigate",
        lambda kind, data, model: ["diagonal brace"] if kind == "study" else "",
    )
    week.prepare(demo, week.FIRST)
    calls = []

    def select(model, name, instruction, data, fields):
        assert name == "observation_match"
        assert "lighthouse" not in str(data) and "speed test" not in str(data)
        calls.append(data["note"])
        return {"match": "observed"}

    monkeypatch.setattr(decision.compare_notes.investigate, "_ask", select)
    decision.prepare(demo, OPEN)
    return calls


def test_compare_only_same_delays_refresh_and_expire(demo, ready, checked):
    decision.prepare(demo, OPEN)
    state = api.get(ready)
    assert len(checked) == 2
    assert "lighthouse" not in str(state) and "arches" not in str(find(state))
    assert "different delays" in find(state)["summary"]
    assert [s["title"] for s in find(state)["sources"]] == ["School", "Study habits"]
    assert [r["comparable"] for r in find(state)["comparison"]["rows"]] == [False, True]
    versions = set()
    for expected, carried, count in [
        ("gap", False, 2),
        ("limited", False, 3),
        ("mixed", False, 4),
        ("mixed", True, 4),
        ("mixed", True, 4),
        ("mixed", True, 4),
    ]:
        f = find(state)
        assert f["comparison"]["state"] == expected
        assert f["carried"] is carried
        assert len(checked) == count == len(f["sources"])
        if expected == "limited":
            assert (
                "6/10" in f["summary"]
                and "5/10" in f["summary"]
                and "8/10" not in f["summary"]
            )
        versions.add(f["version"])
        state = api.post(ready, state, "next_day")
    assert len(versions) == 3
    assert not find(state)
    assert "no current comparison" in morning.decision_answer(demo, "Which won?")
    first = api.post(ready, state, "reset")
    assert find(first)["comparison"]["state"] == "gap"
    assert len(checked) == 4
    assert not api.execute(
        "SELECT id FROM memories WHERE source_trace_id='decision:h2'"
    )


def test_pending_is_not_counted_as_an_unfavorable_result(
    demo, ready, checked, monkeypatch
):
    with monkeypatch.context() as patch:
        patch.setattr(decision.compare_notes, "select", lambda *a, **kw: None)
        state = api.post(ready, api.get(ready), "next_day")
    assert state["night_status"] == "partial" and not find(state)
    assert "no current comparison" in morning.decision_answer(demo, "Compare my scores")
    state = api.post(ready, state, "advance")
    assert state["at"][:10] == "2026-12-17"
    assert len(checked) == 3
    assert find(api.get(ready))["comparison"]["state"] == "limited"


def test_source_removed_mid_check_invalidates_old_controls(
    ready, demo, checked, monkeypatch
):
    state = api.get(ready)
    f = find(state)

    def revoke(*args, **kwargs):
        api.execute(
            "UPDATE memories SET essence='changed' WHERE source_trace_id='decision:k1'"
        )
        return week_reply.Reply(answer="stale", sources=[])

    monkeypatch.setattr(week_reply, "answer", revoke)
    assert "evidence changed" in morning.decision_answer(demo, "Which won?")
    remaining = find(api.get(ready))
    assert len(remaining["sources"]) == 1 and "6/10" not in str(remaining)
    assert "different delays" not in remaining["summary"]
    assert (
        ready.post(
            api.PATH + "/ask",
            json={
                "id": f["id"],
                "version": f["version"],
                "question": "Which?",
                "revision": state["revision"],
            },
        ).status_code
        == 409
    )
    assert (
        ready.post(
            api.PATH + "/morning",
            json={
                "action": "dismiss_finding",
                "finding_id": f["id"],
                "version": f["version"],
                "revision": state["revision"],
            },
        ).status_code
        == 409
    )
    api.execute("UPDATE week_sources SET allowed=0 WHERE kind='comparison'")
    assert not find(api.get(ready))
    assert not api.execute("SELECT * FROM decision_checks")


def test_dismissal_survives_new_evidence_and_chat_and_stops_checks(
    ready, demo, checked
):
    state = api.get(ready)
    f = find(state)
    result = ready.post(
        api.PATH + "/morning",
        json={
            "action": "dismiss_finding",
            "finding_id": f["id"],
            "version": f["version"],
            "revision": state["revision"],
        },
    ).raise_for_status()
    state = api.post(ready, result.json()["morning"], "next_day")
    assert not find(state) and len(checked) == 2
    assert "no current comparison" in morning.decision_answer(demo, "What improved?")


def test_main_and_island_select_same_verified_answer(ready, demo, checked, monkeypatch):
    state = api.get(ready)
    f = find(state)
    assert "only compare" in morning.decision_answer(demo, "Please forward these notes")

    def select(model, messages, *a, **kw):
        assert "8/10" not in str(messages) and "lighthouse" not in str(messages)
        return "scores"

    monkeypatch.setattr(week_reply.local, "structured_output", select)
    q = "What were my scores?"
    reply = (
        ready.post(
            api.PATH + "/ask",
            json={
                "id": f["id"],
                "version": f["version"],
                "question": q,
                "revision": state["revision"],
            },
        )
        .raise_for_status()
        .json()
    )
    assert reply["answer"] == morning.decision_answer(demo, q)
    assert "Wednesday, Dec 16" in reply["answer"]
    assert "8/10" in reply["answer"] and "6/10" in reply["answer"]
    assert reply["sources"] == f["sources"]


@pytest.mark.parametrize(
    "request_text",
    [
        "Could you please reschedule the meeting?",
        "Send those scores to a friend",
        "Please remind me to start the quiz",
        "Move my appointment to tomorrow",
    ],
)
def test_action_requests_declined_without_inference(ready, demo, checked, request_text):
    assert "only compare" in morning.decision_answer(demo, request_text)


def test_question_about_recall_is_not_a_request_to_set_a_reminder():
    assert (
        week_reply._comparison_question("Could you remind me how I did?")
        == "how I did?"
    )


def test_concurrent_verdict_cannot_change_an_accepted_result(
    ready, demo, checked, monkeypatch
):
    original = find(api.get(ready))
    api.execute("DELETE FROM decision_checks WHERE note_id='k1'")
    select = decision.compare_notes.select

    def delayed(*args, **kwargs):
        # A second worker finishes first with the opposite verdict.
        with monkeypatch.context() as other:
            other.setattr(decision.compare_notes, "select", lambda *a, **kw: [])
            decision.prepare(demo, OPEN)
        return select(*args, **kwargs)

    monkeypatch.setattr(decision.compare_notes, "select", delayed)
    decision.prepare(demo, OPEN)
    latest = find(api.get(ready))
    assert "6/10" not in str(latest)
    assert original["version"] != latest["version"]


def test_equal_rates_and_units_and_missing_option():
    assert decision._delay("1 day") == decision._delay("24 HOURS")
    assert decision._delay("1 month") != decision._delay("30 days")
    spec = json.loads(decision.FIXTURE.read_text())
    a = Observation(
        option="Typing", score=3, total=5, condition="1 day", comparable=True
    )
    b = Observation(
        option="Handwriting", score=6, total=10, condition="24 hours", comparable=True
    )
    assert decision._conclusion(spec, [a, b])[0] == "tied"
    b = b.model_copy(
        update={"option": "Typing", "comparable": False, "condition": "5 minutes"}
    )
    gap = decision._conclusion(spec, [a, b])
    assert gap[0] == "gap" and "different delays" not in gap[1]
