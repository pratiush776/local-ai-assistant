"""The interview sample is one disconnected profile with a real source chat."""

import json
from datetime import datetime

import pytest
import test_product_knowledge as knowledge

from assistant.conversations import store as chats
from assistant.mcp import demo
from assistant.today import (
    continuity,
    conversation_intents,
    daily,
    demo_mail,
    demo_profiles,
    investigation,
    mira,
    morning,
    week,
)
from assistant.tools import store

batches = knowledge.batches
PROFILE = "demo-maya"


@pytest.fixture
def profile(tmp_path, monkeypatch, batches):
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".splash-mira").touch()
    path = tmp_path / "data/assistant.db"
    monkeypatch.setattr(store, "DB_PATH", path)
    monkeypatch.setattr(store, "_db_ready", False)
    monkeypatch.delenv("ASSISTANT_DEMO_CALENDAR", raising=False)
    mira.seed(profile=PROFILE)
    week.seed(path, deeper=True)
    at = datetime.combine(week.FIRST, week.OPENING)
    continuity.seed(path, at, discovery=True, product=True)
    with chats.connect(path) as db:
        db.execute("BEGIN IMMEDIATE")
        demo_profiles.seed_chat(db)
        investigation.seed(db, at)
        daily.configure(db, daily.Preferences(enabled=True, knowledge=True))
    return path


def test_project_chat_is_authoritative_and_deletable(profile):
    [pilot] = chats.list_threads(db_path=profile)
    assert pilot.title == "Elm Clinic pilot" and pilot.extracted_at
    assert not chats.harvestable_thread_ids(db_path=profile)
    with daily.connect(profile) as db:
        turns = daily.sources(
            db, morning.sample_now(db), daily.Preferences(enabled=True)
        )["messages"]
        assert all(m["author"] == "owner" for m in turns)
        assert sum("I promised" in m["text"] for m in turns) == 1
        assert all("booking ID" not in m["text"] for m in turns)
    chats.delete_chat(pilot.thread_id, discard=True, db_path=profile)
    with daily.connect(profile, write=True) as db:
        with pytest.raises(ValueError, match="new"):
            demo_profiles.seed_chat(db)
        turns = daily.sources(
            db, morning.sample_now(db), daily.Preferences(enabled=True)
        )["messages"]
        assert all("I promised" not in m["text"] for m in turns)


def test_pilot_call_changes_timing_and_laptop_handoff(profile, monkeypatch):
    def discover(messages, **kwargs):
        result = []
        for m in messages:
            for prefix in ("I promised to ", "I need to "):
                if m["text"].startswith(prefix):
                    action = m["text"].removeprefix(prefix).partition(".")[0]
                    result.append(
                        {
                            "action": action,
                            "quote": prefix + action + ".",
                            "message_id": m["id"],
                        }
                    )
        return result

    monkeypatch.setattr(conversation_intents, "discover", discover)
    worker = daily.Worker(profile, lambda: "test")
    worker.run()
    day = morning.access(profile, product=True).morning
    assert day.name == "Maya" and day.minutes_free == 97
    assert {a.minutes for a in day.ideas} == {24, 7}
    selected = next(i for i in day.ideas if i.id == day.suggested_id)
    assert selected.minutes == 24 and "Elm Clinic" in selected.title
    assert any("HDMI" in (i.note or "") for i in day.items)
    demo_mail.seed(profile.parent.parent, day)
    inbox = json.loads(demo.MAILBOX.read_text())
    assert inbox["account_email"] == "maya@example.invalid"
    assert "Duplicate bookings" in inbox["emails"][0]["subject"]
    assert not day.mail_available

    def advance(action, revision):
        result = morning.access(
            profile,
            morning.ChangeMorning(action=action, revision=revision),
            product=True,
        )
        return result.morning

    changed = advance("advance", day.revision)
    assert changed.minutes_free == 14
    assert "laptop" in next(
        i.title for i in changed.ideas if i.id == changed.suggested_id
    )
    advance("next_day", changed.revision)
    worker.run()
    [remaining] = morning.access(profile, product=True).morning.ideas
    assert remaining.id == selected.id
