"""A task update needs an explicit choice and only applies to the reviewed task."""

from unittest.mock import Mock

import pytest
import test_morning_api as api
import test_sol_profile as sol

from assistant.today import (
    continuity,
    investigation,
    investigation_decision,
    personal_match,
    update_review,
    week_reply,
)
from assistant.tools import store

owner = sol.owner
REPORT = "I finished sorting the blue tray of buttons."
REVISION = "Actually, I sorted the red tray instead of the blue one."


@pytest.fixture
def web(owner, monkeypatch):
    def select(goal, notes, *, model):
        material = next(n["id"] for n in notes if n["role"] == "material")
        return {"material": material, "technique": "pairs"}

    monkeypatch.setattr(personal_match, "discover", select)
    decision = investigation_decision.Decision("local", evidence=(1,))
    monkeypatch.setattr(investigation_decision, "decide", Mock(return_value=decision))
    monkeypatch.setattr(
        week_reply.local, "structured_output", Mock(return_value="update")
    )
    monkeypatch.setattr(
        update_review,
        "eligible",
        lambda finding, message, *, model: message in (REPORT, REVISION),
    )
    continuity.prepare(owner, sol.OPENING)
    assert investigation.prepare(owner, publish_local=True) == "local"
    return api.client(owner)


def project(state):
    return next(f for f in state["findings"] if f["id"] == "project-tray")


def target(state):
    finding = project(state)
    return {
        "revision": state["revision"],
        "finding_id": finding["id"],
        "version": finding["version"],
    }


def ask(web, state, question):
    body = target(state)
    body["id"] = body.pop("finding_id")
    return web.post(api.PATH + "/ask", json={**body, "question": question})


def offer(web, state, text=REPORT):
    reply = ask(web, state, text).raise_for_status().json()
    assert reply["record_reply"] == "update" and reply["can_keep"] is True
    return {
        **target(state),
        "action": "keep_update",
        "update_text": text,
        "keep_token": reply["keep_token"],
    }


def change(web, body, status=200):
    result = web.post(api.PATH + "/morning", json=body)
    assert result.status_code == status, result.text
    if status == 200:
        return result.json()["morning"]


def test_review_is_read_only_and_bound_to_exact_words_and_revision(web):
    before = api.get(web)
    body = offer(web, before)
    assert api.get(web) == before
    change(web, {**body, "update_text": REPORT.replace("blue", "red")}, 409)
    assert api.get(web) == before
    later = api.post(web, before, "advance")
    change(web, body, 409)
    change(web, {**body, **target(later)}, 409)
    assert api.get(web) == later


def test_withdrawal_during_review_invalidates_the_offer(web, monkeypatch):
    def revoke(finding, message, *, model):
        with store.connect() as db:
            db.execute("UPDATE decision_notes SET approved=0 WHERE id='blue'")
        return True

    monkeypatch.setattr(update_review, "eligible", revoke)
    result = ask(web, api.get(web), REPORT)
    assert result.status_code == 409 and "keep_token" not in result.json()


def test_undo_restores_each_saved_report_then_the_original_next_day(web, monkeypatch):
    before = api.get(web)
    assert project(before)["linked_idea"] == before["ideas"][0]["title"]
    saved = change(web, offer(web, before))
    assert project(saved)["correction"] == {"text": REPORT, "at": before["at"]}
    assert not saved["ideas"] and not saved["suggested_id"] and not saved["nudge"]
    assert saved["items"] == before["items"]
    assert (
        REPORT in ask(web, saved, "What changed?").raise_for_status().json()["answer"]
    )
    revised = change(web, offer(web, saved, REVISION))
    assert project(revised)["correction"]["text"] == REVISION
    web.app.state.local_project = True
    monkeypatch.setattr(
        investigation_decision, "decide", Mock(side_effect=AssertionError)
    )
    monkeypatch.setattr(personal_match, "discover", Mock(side_effect=AssertionError))
    tomorrow = api.post(web, revised, "next_day")
    assert project(tomorrow)["correction"] == project(revised)["correction"]
    previous = change(web, {**target(tomorrow), "action": "undo_update"})
    assert project(previous)["correction"] == project(saved)["correction"]
    restored = change(web, {**target(previous), "action": "undo_update"})
    assert not project(restored).get("correction")
    assert project(restored)["summary"] == project(before)["summary"]
    assert project(restored)["sources"] == project(before)["sources"]
    assert restored["ideas"][0]["id"] == "personal-buttons"
    change(web, {**target(restored), "action": "undo_update"}, 409)
    assert api.get(web) == restored


def test_a_report_leaves_a_manually_scheduled_activity_intact(web):
    booked = change(
        web,
        {
            "action": "place",
            "revision": api.get(web)["revision"],
            "idea_id": "personal-buttons",
            "time": "09:00",
        },
    )
    assert not project(booked).get("linked_idea")
    saved = change(web, offer(web, booked))
    assert saved["items"] == booked["items"]
    assert saved["ideas"] == booked["ideas"]


def test_related_words_alone_cannot_hide_an_unlinked_idea(web, owner):
    with store.connect() as db:
        db.execute("""UPDATE week_sources SET material=json_remove(material,'$.goals[0].linked_idea')
                      WHERE kind='investigation'""")
    assert investigation.prepare(owner, publish_local=True) == "local"
    before = api.get(web)
    assert not project(before).get("linked_idea")
    saved = change(web, offer(web, before))
    assert saved["suggested_id"] == "personal-buttons"
    assert saved["ideas"] == before["ideas"]


def test_next_day_reuses_update_until_the_task_changes(web, monkeypatch):
    saved = change(web, offer(web, api.get(web)))
    monkeypatch.setattr(
        investigation_decision, "decide", Mock(side_effect=AssertionError)
    )
    tomorrow = api.post(web, saved, "next_day")
    assert project(tomorrow)["correction"] == project(saved)["correction"]
    assert not tomorrow["ideas"] and not tomorrow["suggested_id"]
    updated = api.post(web, tomorrow, "advance")
    assert REPORT not in str(updated)
    assert updated["suggested_id"] == "personal-buttons"
    idea = updated["ideas"][0]
    assert "green tray" in idea["reason"] and "blue tray" not in idea["reason"]
    assert "green tray" not in idea["summary"]
    assert not updated["nudge"]


@pytest.mark.parametrize("action", ["reset", "withdraw", "forget"])
def test_removing_the_update_cannot_resurrect_it_on_refresh(web, owner, action):
    saved = change(web, offer(web, api.get(web)))
    if action == "reset":
        api.post(web, saved, "reset")
    elif action == "withdraw":
        with store.connect() as db:
            db.execute("UPDATE decision_notes SET approved=0 WHERE id='blue'")
        assert REPORT not in str(api.get(web))
        with store.connect() as db:
            db.execute("UPDATE decision_notes SET approved=1 WHERE id='blue'")
    else:
        assert investigation.prepare(owner, forget_only=True) == "forgotten"
        assert REPORT not in str(api.get(web))

    assert investigation.prepare(owner, publish_local=True) in {"current", "local"}
    current = api.get(web)
    assert not project(current).get("correction")
    assert current["suggested_id"] == "personal-buttons"
