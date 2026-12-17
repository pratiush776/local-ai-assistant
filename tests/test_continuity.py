"""Only a fresh, useful, permitted personal opportunity can reach the Island."""

import json
from datetime import datetime

import pytest
import test_morning_api as api

from assistant.today import (
    continuity,
    initiative_chat,
    personal_match,
    week,
    week_reply,
)

demo = api.demo
ready = api.ready
OPEN = datetime.combine(week.FIRST, week.OPENING)


@pytest.fixture
def trial(ready, demo, monkeypatch):
    week.seed(demo, deeper=True)
    continuity.seed(demo, OPEN)
    monkeypatch.setattr(
        week,
        "_investigate",
        lambda kind, *a: ["diagonal brace"] if kind == "study" else "",
    )
    calls = []

    def pick(goal, notes, **kw):
        assert "birthday toast" not in str(notes)
        assert "wedding" not in goal
        candidates = personal_match._pairs(goal, notes)
        assert len(candidates) == 1
        calls.append([n["id"] for n in notes])
        return personal_match._ids(*candidates["A"])

    monkeypatch.setattr(personal_match, "discover", pick)
    week.prepare(demo, week.FIRST)
    continuity.prepare(demo, OPEN)
    return calls


def finding(day):
    return next((f for f in day["findings"] if f["kind"] == "personal"), None)


def idea(day):
    return next(i for i in day["ideas"] if i["id"] == finding(day)["id"])


def post(c, d, act, status=200, **fields):
    r = c.post(
        api.PATH + "/morning", json=dict(revision=d["revision"], action=act, **fields)
    )
    assert r.status_code == status, r.text
    if status == 200:
        return r.json()["morning"]


def unchanged():
    return [
        api.execute("SELECT * FROM " + table)
        for table in ("events", "reminders", "drafts")
    ]


def test_entire_week_with_one_invitation_and_a_quiet_end(trial, ready, demo):
    before = unchanged()
    d = api.get(ready)
    assert not d["brief_quiet"]
    assert d["suggested_id"] == idea(d)["id"] and d["nudge"] is None
    assert [s["title"] for s in finding(d)["sources"]] == [
        "Your conversation",
        "Field recordings",
        "Editing workshop",
    ]
    assert "kettle" in idea(d)["summary"] and len(idea(d)["steps"]) == 3
    assert "fridge" not in str(d) and "private family" not in str(d)
    assert len(trial) == 1
    d = post(ready, d, "advance")
    assert d["phase"] == "offer" and d["nudge"] == idea(d)["id"]
    d = post(ready, d, "later")
    assert d["suggested_id"] is None and not d["nudge"] and idea(d)
    assert any(
        f["kind"] == "study" and f["initiative"]["surface"] == "brief"
        for f in d["findings"]
    )
    ready = api.client(demo)
    old = finding(d)
    for offset in range(7):
        if offset:
            d = post(ready, d, "next_day")
        for moment in range(4 if offset else 3):
            if moment:
                d = post(ready, d, "advance")
            assert not d["nudge"], d["at"]
            if offset in (1, 2, 3):
                assert "fridge hum" in idea(d)["summary"] and "kettle" not in str(d)
                assert (
                    finding(d)["id"] == old["id"]
                    and finding(d)["version"] != old["version"]
                )
                assert not d["suggested_id"]
            assert d["brief_quiet"] == (offset == 2)
            if offset == 2:
                assert not any(
                    f["initiative"]["surface"] == "brief" for f in d["findings"]
                )
            if offset == 3:
                assert d["night_status"] == "missed" and finding(d)["carried"]
            if offset == 5:
                assert (
                    "umbrella" in idea(d)["summary"]
                    and d["suggested_id"] == idea(d)["id"]
                )
            if offset in (4, 6):
                assert not finding(d) and not d["suggested_id"]
    assert len(trial) == 3 and unchanged() == before
    assert len(api.execute("SELECT * FROM personal_invites")) == 1


@pytest.mark.parametrize("action", ["dismiss_finding", "complete"])
def test_dismissal_and_completion_outlive_revisions_and_restart(
    trial, demo, ready, action
):
    d = api.get(ready)
    f = finding(d)
    fields = (
        {"idea_id": f["id"]}
        if action == "complete"
        else {"finding_id": f["id"], "version": f["version"]}
    )
    d = post(ready, d, action, **fields)
    assert not finding(d)
    c = api.client(demo)
    d = post(c, d, "next_day")
    assert not finding(d) and len(trial) == 1
    assert finding(post(c, d, "reset"))


def test_quiet_preserves_room_change_and_scheduling(trial, ready):
    d = post(ready, api.get(ready), "advance")
    d = post(ready, d, "quiet")
    assert d["brief_quiet"]
    assert not d["nudge"] and not d["suggested_id"] and idea(d)
    assert [
        f["kind"] for f in d["findings"] if f["initiative"]["surface"] == "brief"
    ] == ["update"]
    assert idea(d)["slots"]


def test_manual_slot_may_end_exactly_at_next_commitment(trial, ready):
    d = api.get(ready)
    api.execute(
        "INSERT INTO events(id,title,start,end,location,participants,description,organizer,origin) VALUES('new','Check in','2026-12-16T09:30','2026-12-16T09:43','','','','','local')"
    )
    d = post(ready, d, "place", idea_id=idea(d)["id"], time="09:18")
    d = post(ready, d, "advance")
    assert not d["nudge"] and idea(d)["can_start"]
    d = post(ready, d, "remove", idea_id=idea(d)["id"])
    assert not d["nudge"] and not d["suggested_id"]


def test_deleted_replacement_never_resurrects_old_version(trial, ready, demo):
    d = post(ready, api.get(ready), "next_day")
    f = finding(d)
    api.execute("DELETE FROM memories WHERE source_trace_id='decision:m2'")
    assert not finding(api.get(ready))
    continuity.prepare(demo, datetime.fromisoformat(d["at"]))
    assert not finding(api.get(ready)) and len(trial) == 2
    post(ready, d, "dismiss_finding", 409, finding_id=f["id"], version=f["version"])
    assert (
        ready.post(
            api.PATH + "/ask",
            json={
                "revision": d["revision"],
                "id": f["id"],
                "version": f["version"],
                "question": "Why?",
            },
        ).status_code
        == 409
    )


def test_calendar_busy_then_a_new_window(trial, ready):
    d = post(ready, api.get(ready), "next_day")
    assert not d["suggested_id"] and d["minutes_free"] == 12
    for _ in range(2):
        d = post(ready, d, "advance")
        assert not d["nudge"] and not idea(d)["can_start"]
    d = post(ready, d, "advance")
    assert d["nudge"] == idea(d)["id"]


def test_retry_reserves_only_one_window(trial, ready):
    api.execute("DELETE FROM personal_work")
    assert api.get(ready)["night_status"] == "partial"
    d = post(ready, api.get(ready), "advance")
    assert d["nudge"] and api.execute("SELECT * FROM personal_invites")
    assert not post(ready, post(ready, d, "advance"), "advance")["nudge"]


def test_withdrawal_while_selecting_never_publishes(trial, demo, ready, monkeypatch):
    api.execute("DELETE FROM personal_work")

    def revoke(goal, notes, **kw):
        api.execute("UPDATE week_sources SET allowed=0 WHERE kind='personal'")
        return personal_match._ids(*personal_match._pairs(goal, notes)["A"])

    monkeypatch.setattr(personal_match, "discover", revoke)
    continuity.prepare(demo, OPEN)
    assert not api.execute("SELECT * FROM personal_work")
    assert not finding(api.get(ready))


def test_conversation_follows_the_same_project_and_stops(
    trial, ready, demo, monkeypatch
):
    def answer(f, question, *, model):
        assert f.personal
        return week_reply.Reply(answer=f.personal.material, sources=f.sources)

    monkeypatch.setattr(week_reply, "answer", answer)

    def ask(q):
        return initiative_chat.answer(demo, "t", q)

    assert "kettle" in ask(
        "What do my Editing Workshop notes say about the audio story?"
    )
    assert "kettle" in ask("Which method should I use for the audio story?")
    old = finding(api.get(ready))
    d = post(ready, api.get(ready), "next_day")
    assert "fridge hum" in ask("And now?")
    post(ready, d, "dismiss_finding", 409, finding_id=old["id"], version=old["version"])
    post(ready, d, "complete", idea_id=old["id"])
    assert "no longer available" in ask("And now?")
    assert not ask("Can you publish it?").startswith("Only two")


def test_no_inference_after_deleting_space(trial, ready):
    api.execute("UPDATE spaces SET name='Unrelated' WHERE name='Editing workshop'")
    assert not finding(api.get(ready))
    assert not api.execute("SELECT 1 FROM personal_work WHERE result!='{}'")
    assert "kettle" not in json.dumps(api.get(ready))


def test_named_source_includes_only_its_current_text(trial, ready, demo):
    def read():
        return initiative_chat.answer(
            demo, "one", "What do my Field recordings notes say about the audio story?"
        )

    assert "kettle" in read() and "editor" not in read()
    post(ready, api.get(ready), "next_day")
    assert "fridge" in read() and "kettle" not in read()
