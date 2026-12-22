"""Same planner, schedule changes and chat context on a stepped sample day."""

import json
from datetime import date, datetime

import pytest
import test_conversation_plan as ren
import test_today_api as planner
from fastapi.testclient import TestClient

from assistant import clock
from assistant.api import app
from assistant.today import chat_context
from assistant.tools import registry, store

owner = ren.owner
INTENT = {
    **planner.INTENT,
    "start": "09:00",
    "end": "10:20",
    "minutes": 25,
    "break_minutes": 0,
    "buffer_minutes": 0,
    "fixed": [],
}


@pytest.fixture
def web(owner, monkeypatch):
    # Deliberately disagree with the stepped clock. Neither API nor chat should
    # silently schedule on the computer's actual date.
    monkeypatch.setattr(clock, "local_now", lambda: datetime(2030, 1, 1, 23))
    ren.prepare(owner)
    return TestClient(
        app.create_app(db_path=owner, morning_demo=True, product_demo=True),
        base_url=planner.HOST,
    )


def day_told(monkeypatch, *at):
    """What the chat reads of the sample's day (`tools.day`) when the clock agrees with
    it."""
    now = datetime(*at)
    with monkeypatch.context() as agreed:
        agreed.setenv("ASSISTANT_TODAY", now.date().isoformat())
        agreed.setattr(clock, "local_now", lambda: now)
        return registry.run("day", {})


def schedule(web, view, action, **fields):
    return web.post(
        "/v0/day/schedule",
        json={"action": action, "revision": view["revision"], **fields},
    )


def step(web, view, action, **fields):
    return (
        web.post(
            "/v0/day/morning",
            json={"action": action, "revision": view["revision"], **fields},
        )
        .raise_for_status()
        .json()
    )


def selection(view, kind, index):
    return chat_context.Selection(
        app="today", view=view["view_id"], kind=kind, indices=[index]
    )


def test_planning_rechecks_real_sample_calendar_and_updates_chat(
    web, owner, monkeypatch
):
    initial = planner.read(web)
    morning = initial["morning"]
    assert morning == planner.overview(web)
    assert morning["minutes_free"] == 97 and morning["suggested_id"]
    today = web.get("/v0/day?overview=false").raise_for_status().json()
    assert "morning" not in today
    assert today["date"] == "2026-12-16" and today["now"] == "08:48"
    assert web.get("/v0/day?offset=2").status_code == 422
    preview = planner.change(web, today, "prepare", intent=INTENT)
    assert planner.overview(web)["items"] == morning["items"]
    accepted = planner.change(web, preview, "accept")
    updated = planner.read(web)
    assert updated["accepted"] == accepted["accepted"]
    m = updated["morning"]
    assert m["minutes_free"] == 12
    item = m["items"][0]
    assert item["title"] == "Plan · " + INTENT["outcome"]
    assert item["note"] == INTENT["first_step"] and item["item_id"] is None
    assert not chat_context.selected(owner, selection(morning, "item", 0))
    ref = selection(m, "item", 0)
    assert (
        json.loads(chat_context.selected(owner, ref))["details"]["first_step"]
        == INTENT["first_step"]
    )
    told = day_told(monkeypatch, 2026, 12, 16, 8, 48)
    assert f"{INTENT['outcome']} (their plan)" in told
    assert f"first step: {INTENT['first_step']}" in told
    assert told.outside_text
    idea = chat_context.suggestion(owner, date(2026, 12, 16))
    assert idea is None or idea["minutes"] <= 12
    with store.connect() as db:
        assert not db.execute(
            "SELECT 1 FROM events WHERE title=?", (item["title"],)
        ).fetchone()
    conflict = schedule(web, m, "place", idea_id=morning["suggested_id"], time="09:00")
    assert conflict.status_code == 409 and "overlap" in conflict.text

    # The sample delivery moves into the accepted window at 09:18.
    moved = step(web, m, "advance")
    assert moved["now"] == "09:18" and moved["accepted_stale"]
    assert moved["morning"] == planner.overview(web)
    assert "09:32" in moved["morning"]["items"][0]["start"]
    assert not chat_context.selected(owner, ref)
    assert INTENT["outcome"] not in day_told(monkeypatch, 2026, 12, 16, 9, 18)
    assert web.get("/v0/day?overview=false").json()["now"] == "09:18"


def test_tomorrow_stays_separate_and_chat_honors_sample_date(web, monkeypatch):
    tomorrow = planner.read(web, 1)
    assert "morning" not in tomorrow and tomorrow["date"] == "2026-12-17"
    preview = planner.change(
        web, tomorrow, "prepare", intent={**INTENT, "end": "13:00"}
    )
    accepted = planner.change(web, preview, "accept")
    assert planner.read(web, 1)["accepted"] == accepted["accepted"]
    assert not planner.read(web)["accepted"]
    assert INTENT["outcome"] not in day_told(monkeypatch, 2026, 12, 16, 8, 48)

    opened = step(web, planner.overview(web), "next_day")
    assert opened["today"] == tomorrow["date"]
    assert opened["accepted"] == accepted["accepted"]
    assert opened["morning"]["minutes_free"] == 12
    # The calendar commitment inside the plan window still appears only once.
    assert [item["title"] for item in opened["morning"]["items"]] == [
        "Plan · " + INTENT["outcome"],
        "Moonrise backdrop rehearsal",
        "Harbour puppet show",
    ]
    morning = (2026, 12, 17, 8, 48)
    assert INTENT["outcome"] in day_told(monkeypatch, *morning)
    planner.change(web, opened, "review", review={"status": "done"})
    assert INTENT["outcome"] not in day_told(monkeypatch, *morning)
    assert planner.overview(web)["minutes_free"] == 147


def test_untimed_reminder_starter_never_changes_the_reminder(web, owner):
    with store.connect() as db:
        db.execute("""INSERT INTO reminders(text,date,note)
            VALUES('Return parcel','2026-12-16','Use the blue bag')""")
    view = planner.overview(web)
    assert view["minutes_free"] == 97
    index = next(i for i, f in enumerate(view["findings"]) if f["kind"] == "reminder")
    ref = selection(view, "finding", index)
    assert "Use the blue bag" in chat_context.selected(owner, ref)
    key = next(i["id"] for i in view["ideas"] if i["title"] == "Return parcel")
    conflict = schedule(web, view, "place", idea_id=key, time="10:25")
    assert conflict.status_code == 409 and "overlap" in conflict.text
    placed = (
        schedule(web, view, "place", idea_id=key, time="09:05")
        .raise_for_status()
        .json()["morning"]
    )
    assert placed["items"][0]["idea_id"] == key and placed["minutes_free"] == 17
    assert schedule(web, view, "remove", idea_id=key).status_code == 409
    result = (
        schedule(web, placed, "remove", idea_id=key)
        .raise_for_status()
        .json()["morning"]
    )
    assert result["items"] == view["items"]
    done = step(web, result, "complete", idea_id=key)["morning"]
    assert next(i for i in done["ideas"] if i["id"] == key)["completed"]
    assert done["findings"][index]["summary"] == "Return parcel"
    with store.connect() as db:
        assert tuple(
            db.execute(
                "SELECT time,done,note FROM reminders WHERE text='Return parcel'"
            ).fetchone()
        ) == (None, 0, "Use the blue bag")
        db.execute("UPDATE reminders SET done=1 WHERE text='Return parcel'")
    assert not chat_context.selected(owner, selection(done, "finding", index))
