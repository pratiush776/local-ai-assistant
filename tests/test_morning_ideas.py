"""The option list works offline and grants no new use of an interest."""

import json
from copy import deepcopy

import pytest

from assistant.today import ideas, mira


@pytest.fixture
def context():
    data = json.loads(mira.FIXTURE.read_text())
    for key in ("calendar", "reminders", "mail", "updates", "mail_available"):
        del data[key]
    data["preferences"] = deepcopy(ideas.PREFERENCES)
    return data


def test_prepared_options_are_short_independent_and_unscheduled(context):
    original = deepcopy(context)
    options = ideas.proposals(context, bridge_ready=True)
    assert [(o["id"], o["minutes"]) for o in options] == [
        ("bridge", 5),
        ("sketch", 8),
        ("music", 4),
    ]
    bridge, sketch, music = options
    assert bridge["title"] == "Bridge practice" and bridge["steps"] == []
    assert "door" in sketch["steps"][0] and "chorus" in music["steps"][0]
    for option in options:
        assert set(option) == {"id", "title", "summary", "minutes", "reason", "steps"}
        assert 0 < len(option["summary"]) <= 55 and "\n" not in option["summary"]
        assert option["reason"] and option["title"]
        assert "guitar" not in json.dumps(option).lower()
    assert all(2 <= len(option["steps"]) <= 3 for option in (sketch, music))
    assert ideas.proposals(context, bridge_ready=False) == [sketch, music]
    sketch["steps"].clear()
    assert ideas.proposals(context, bridge_ready=False)[0]["steps"]
    assert context == original


def test_existing_interests_alone_do_not_authorize_new_choices(context):
    del context["preferences"]
    assert not ideas.proposals(context, bridge_ready=False)
    assert [o["id"] for o in ideas.proposals(context, bridge_ready=True)] == ["bridge"]


@pytest.mark.parametrize(
    "change",
    [
        {"allowed": False},
        {"allowed": "true"},
        {"author": "assistant"},
        {"use": "when_asked_for_relaxation"},
        {"profile": "different-owner"},
        {"applies_on": "2026-12-17"},
        {"text": ""},
    ],
)
def test_out_of_scope_or_revoked_choice_does_not_affect_others(context, change):
    context["preferences"][1].update(change)
    options = ideas.proposals(context, bridge_ready=True)
    assert [o["id"] for o in options] == ["bridge", "sketch"]


def test_conflicting_or_missing_grants_withhold_only_affected_choice(context):
    sketch, music = context["preferences"]
    context["preferences"] = [music, sketch, {**sketch, "allowed": False}]
    assert [o["id"] for o in ideas.proposals(context, bridge_ready=False)] == ["music"]
    context["preferences"] = [sketch]
    assert [o["id"] for o in ideas.proposals(context, bridge_ready=False)] == ["sketch"]


@pytest.mark.parametrize(
    "change",
    [
        {"local_date": "2026-12-17"},
        {"profile": {"id": "different-owner"}},
        {"fictional": False},
        {"preferences": None},
    ],
)
def test_choices_never_carry_over_to_another_day_or_profile(context, change):
    context.update(change)
    assert not ideas.proposals(context, bridge_ready=False)
