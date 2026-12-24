"""The interview sample is one disconnected profile with a real source chat."""

import json
from datetime import datetime

import pytest
import test_product_knowledge as knowledge

from assistant.conversations import store as chats
from assistant.mcp import demo
from assistant.today import (
    continuity,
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
        daily.configure(db, daily.Preferences())
    return path


def test_the_sample_chat_is_seeded_once_and_can_be_deleted(profile):
    [pilot] = chats.list_threads(db_path=profile)
    assert pilot.title == "Elm Clinic pilot" and pilot.extracted_at
    assert not chats.harvestable_thread_ids(db_path=profile)
    chats.delete_chat(pilot.thread_id, discard=True, db_path=profile)
    assert not chats.list_threads(db_path=profile)
    with daily.connect(profile, write=True) as db:
        with pytest.raises(ValueError, match="new"):
            demo_profiles.seed_chat(db)


def test_the_sample_day_and_its_mailbox_follow_the_clock(profile):
    day = morning.access(profile, product=True).morning
    assert day.name == "Maya" and day.minutes_free == 97
    assert day.night_status == "ready" and day.preparation_state == "off"
    assert not day.ideas and not any(f.record for f in day.findings)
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
    assert advance("next_day", changed.revision).at[:10] > day.at[:10]
