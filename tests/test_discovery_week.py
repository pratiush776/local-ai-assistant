"""Real demo permissions and timing. No inference on reads."""

import json

import pytest
import test_morning_api as api
from test_continuity import OPEN, post

from assistant.today import continuity, morning, personal_match, week, week_reply

demo = api.demo
ready = api.ready


@pytest.fixture
def day(ready, demo, monkeypatch):
    week.seed(demo, deeper=True)
    continuity.seed(demo, OPEN, discovery=True)
    monkeypatch.setattr(
        week,
        "_investigate",
        lambda kind, *a: ["diagonal brace"] if kind == "study" else "",
    )

    def select(goal, notes, **kw):
        assert "private" not in str(notes)
        assert "glove" not in str(notes)
        # Stand in for the model. Still exercise filtering and revalidation.
        pair = {"material": "ride1", "technique": "panels"}
        assert personal_match.valid(goal, notes, pair)
        return pair

    monkeypatch.setattr(personal_match, "discover", select)
    week.prepare(demo, week.FIRST)
    continuity.prepare(demo, OPEN)
    monkeypatch.setattr(
        personal_match, "discover", lambda *a, **kw: pytest.fail("inference on read")
    )
    return api.get(ready)


def test_every_card_can_show_its_plan_and_live_basis(day, demo):
    evidence = {f["idea_id"]: f for f in day["findings"] if f["idea_id"]}
    assert set(evidence) == {"bridge", "personal-strip", "sketch", "music"}
    assert day["suggested_id"] == "personal-strip"
    assert day["nudge"] is None and day["minutes_free"] == 62
    assert "private" not in str(day)
    for idea in day["ideas"]:
        proof = evidence[idea["id"]]
        assert idea["reason"] and proof["sources"]
        if idea["id"] != "bridge":
            assert proof["personal"]["steps"] == idea["steps"]
        if idea["id"] in ("music", "sketch"):
            assert [s["title"] for s in proof["sources"]] == [
                "Your request",
                "Built-in exercise",
            ]
    project = next(
        f for f in morning.access(demo).morning.findings if f.id == "personal-strip"
    )
    assert (
        "50 minutes before you need to leave at 9:50 AM"
        in week_reply.answer(project, "Why now?").answer
    )
    assert "hat" in week_reply.answer(project, "Why this?").answer


def test_option_dismissal_and_withdrawal_are_scoped(day, ready):
    item = next(f for f in day["findings"] if f["idea_id"] == "music")
    d = post(
        ready, day, "dismiss_finding", finding_id=item["id"], version=item["version"]
    )
    assert not any(i["id"] == "music" for i in d["ideas"])
    assert "Inside a chorus" not in str(d)
    assert d["suggested_id"] == "personal-strip"
    ctx = json.loads(api.execute("SELECT context FROM morning_demo")[0][0])
    ctx["preferences"] = []
    api.execute("UPDATE morning_demo SET context=?", json.dumps(ctx))
    d = api.get(ready)
    assert "One door" not in str(d)
    # The context change invalidates the exam preparation and suspends offers.
    assert "personal-strip" in {i["id"] for i in d["ideas"]}
    assert d["suggested_id"] is None


def test_stale_fit_explanation_cannot_be_served(day, ready):
    f = next(f for f in day["findings"] if f["idea_id"] == "personal-strip")
    api.execute(
        "INSERT INTO events(id,title,start,end,location,participants,description,organizer,origin) VALUES('new','Call','2026-12-16T09:01','2026-12-16T09:23','','','','','local')"
    )
    current = api.get(ready)
    assert current["suggested_id"] is None
    assert (
        ready.post(
            api.PATH + "/ask",
            json={
                "id": f["id"],
                "version": f["version"],
                "question": "Why now?",
                "revision": day["revision"],
            },
        ).status_code
        == 409
    )


def test_inference_without_a_step_anchor_stays_in_schedule(ready, day, monkeypatch):
    monkeypatch.setattr(personal_match, "can_highlight", lambda *args: False)
    quiet = api.get(ready)
    assert quiet["suggested_id"] is None
    next_step = post(ready, quiet, "advance")
    assert next_step["nudge"] is None
    assert any(i["id"] == "personal-strip" for i in next_step["ideas"])


def test_distinguish_heading_from_required_input():
    assert not personal_match.can_highlight(
        "I want to make a snack.",
        "Grocery list. Almonds.",
        "Grocery list. Sort the books by size.",
    )
    assert personal_match.can_highlight(
        "I want to make a snack.",
        "Grocery list. Almonds.",
        "Kitchen prep. Toast the almonds.",
    )


def test_personal_learning_question_alone_cannot_promote_an_option():
    goal = "How could I improve my watercolor skies?"
    material = "Blue watercolor swatches and a dry paper scrap."
    steps = "Sky study. Arrange the watercolor swatches by value. Pick one blue to repeat on paper."
    notes = [
        {"id": "m", "space": "Art", "role": "material", "text": material},
        {"id": "t", "space": "Practice", "role": "technique", "text": steps},
    ]
    assert personal_match.candidates(goal, notes)
    assert not personal_match.can_highlight(goal, material, steps)
    assert personal_match.can_highlight(
        "I want to improve my watercolor skies.", material, steps
    )


def test_grouping_does_not_remove_an_action_filter():
    assert not personal_match._usable("I want to sort papers by email.", owner=True)


def test_desired_dimensions_do_not_mean_the_owner_finished_the_project():
    assert personal_match._usable(
        "I measured the finished length at 50 cm.", inventory=True
    )
    assert not personal_match._usable("I already finished my project.", inventory=True)
    assert not personal_match._usable("I finished my project.", owner=True)
