"""One profile, two open views and a moving local clock. No inference or accounts."""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from assistant import clock
from assistant.api import app
from assistant.today import calendar_watch, chat_context
from assistant.tools import store

INTENT = {
    "goal": "Publish a field guide",
    "outcome": "Illustrate five leaves",
    "first_step": "Sketch a maple leaf",
    "start": "09:00",
    "end": "15:00",
    "minutes": 45,
    "break_minutes": 10,
    "buffer_minutes": 25,
    "fixed": [{"label": "Team call", "start": "11:00", "end": "11:30"}],
}
HOST = "http://127.0.0.1:8000"


@pytest.fixture
def profile(tmp_path, monkeypatch):
    db = tmp_path / "scratch.db"
    monkeypatch.setattr(store, "DB_PATH", db)
    monkeypatch.setattr(store, "_db_ready", False)
    monkeypatch.delenv("ASSISTANT_DEMO_CALENDAR", raising=False)
    now = [datetime(2026, 12, 15, 7)]
    monkeypatch.setattr(clock, "local_now", lambda: now[0])
    return db, now


def client(profile):
    # Exercise just the routes. Omit server lifespan, scheduled work and model warmup.
    return TestClient(app.create_app(db_path=profile[0]), base_url=HOST)


def read(web, offset=0):
    r = web.get("/v0/day", params={"offset": offset})
    assert r.headers["cache-control"] == "no-store"
    return r.raise_for_status().json()


def command(day, action, **extra):
    return dict(
        date=day["date"],
        revision=day["revision"],
        action=action,
        action_id=uuid4().hex,
        **extra,
    )


def change(web, day, action, **extra):
    return (
        web.post("/v0/day", json=command(day, action, **extra))
        .raise_for_status()
        .json()
    )


def accepted(web, offset=0):
    preview = change(web, read(web, offset), "prepare", intent=INTENT)
    assert not preview["accepted"] and preview["proposal"]
    return change(web, preview, "accept")


def overview(web):
    response = web.get("/v0/day?offset=0&overview=true")
    assert response.headers["cache-control"] == "no-store"
    return response.raise_for_status().json()["morning"]


def test_local_overview_and_chat_share_todays_data_without_demo_or_mail(profile):
    web = client(profile)
    db, now = profile
    initial = overview(web)
    assert initial["live"] and initial["practical"]
    assert initial["items"] == initial["findings"] == initial["ideas"] == []
    assert initial["minutes_free"] is None and not initial["mail_available"]
    with store.connect() as conn:
        conn.execute("""INSERT INTO events(id,title,start,end,description,origin)
            VALUES('1','Design review','2026-12-15T08:15','2026-12-15T08:45','Green book','local')""")
        conn.executemany(
            "INSERT INTO reminders (text,date,time,done,note) VALUES (?,?,?,?,?)",
            [
                ("Call", "2026-12-15", "09:00", 0, "Ask for Mel"),
                ("Return parcel", "2026-12-15", None, 0, "Take the blue bag"),
                ("Already done", "2026-12-15", None, 1, None),
                ("Another day", "2026-12-16", "07:15", 0, None),
            ],
        )
    view = overview(web)
    assert view["minutes_free"] == 75
    assert [i["title"] for i in view["items"]] == ["Design review", "Call"]
    assert [i["summary"] for i in view["findings"]] == ["Return parcel"]
    assert "Design review" not in str(read(web))
    assert "morning" not in web.get("/v0/day?offset=1&overview=true").json()
    reader = chat_context.tool(db, live=True)
    data = reader.run()
    assert reader.outside_text and json.loads(data)["free_minutes"] == 75
    assert "Return parcel" in data and "no time set" in data
    assert not any(s in data for s in ("Green book", "Ask for Mel", "blue bag"))
    now[0] = datetime(2026, 12, 15, 7, 1)
    for kind, index, note in [
        ("item", 0, "Green book"),
        ("item", 1, "Ask for Mel"),
        ("finding", 0, "Take the blue bag"),
    ]:
        ref = chat_context.Selection(
            app="today", view=view["view_id"], kind=kind, indices=[index]
        )
        assert (
            json.loads(chat_context.selected(db, ref, live=True))["details"]["note"]
            == note
        )
    now[0] = datetime(2026, 12, 15, 8, 30)
    assert overview(web)["minutes_free"] == 0
    with store.connect() as conn:
        conn.execute("UPDATE reminders SET done=1 WHERE text='Return parcel'")
    assert chat_context.selected(db, ref, live=True) is None
    assert not overview(web)["findings"]


def test_local_schedule_edit_rechecks_the_version_and_keeps_notes(profile):
    web = client(profile)
    overview(web)
    with store.connect() as conn:
        conn.execute("""INSERT INTO reminders(text,date,time,note)
            VALUES('Library','2026-12-15','09:00','Bring a card')""")
    view = overview(web)
    edit = {
        "revision": view["revision"],
        "action": "edit_item",
        "time": "10:30",
        "item_id": view["items"][0]["item_id"],
        "title": "Return book",
    }
    url = "/v0/day/schedule"
    after = web.post(url, json=edit).raise_for_status().json()["morning"]
    assert after == overview(web) and after["view_id"] != view["view_id"]
    assert after["items"][0]["start"].endswith("10:30:00")
    assert web.post(url, json={**edit, "time": "09:30"}).status_code == 409
    reset = {"action": "reset", "revision": 0}
    assert web.post(url, json=reset).status_code == 422
    assert web.post("/v0/day/morning", json=reset).status_code == 404
    with store.connect() as conn:
        assert tuple(
            conn.execute("SELECT text,time,note FROM reminders").fetchone()
        ) == ("Return book", "10:30", "Bring a card")


def test_overview_reserves_only_accepted_current_plans_without_calendar_writes(profile):
    web = client(profile)
    preview = change(web, read(web), "prepare", intent=INTENT)
    assert not overview(web)["items"]
    change(web, preview, "accept")
    view = overview(web)
    assert view["minutes_free"] == 120
    first = view["items"][0]
    assert (
        first["title"].startswith("Plan · ") and first["note"] == INTENT["first_step"]
    )
    assert not first["item_id"]
    ref = chat_context.Selection(
        app="today", view=view["view_id"], kind="item", indices=[0]
    )
    detail = json.loads(chat_context.selected(profile[0], ref, live=True))["details"]
    assert detail["first_step"] == INTENT["first_step"]
    data = json.loads(chat_context.tool(profile[0], live=True).run())
    assert data["schedule"][0]["first_step"] == INTENT["first_step"]
    with store.connect() as conn:
        assert conn.execute("SELECT count(*) FROM events").fetchone()[0] == 0
        conn.execute("""INSERT INTO events(id,title,start,end,origin)
            VALUES('1','Meeting','2026-12-15T09:10','2026-12-15T09:30','local')""")
    assert read(web)["accepted_stale"]
    assert [i["title"] for i in overview(web)["items"]] == ["Meeting"]


def test_tomorrow_reopen_reject_then_recover_and_follow_through(profile):
    _db, now = profile
    web = client(profile)
    plan = accepted(web, 1)
    assert not read(web)["accepted"]
    now[0] = datetime(2026, 12, 16, 13, 40)
    web = client(profile)
    today = read(web)
    assert today["accepted"] == plan["accepted"]
    assert today["review"] is None
    new = change(web, today, "recover")
    assert new["accepted"] == plan["accepted"]
    assert [(b["start"], b["end"], b["kind"]) for b in new["proposal"]["blocks"]] == [
        ("13:40", "14:25", "work"),
        ("14:25", "14:35", "break"),
        ("14:35", "15:00", "buffer"),
    ]
    kept = change(web, new, "dismiss")
    assert kept["accepted"] == plan["accepted"] and not kept["proposal"]
    preview = change(web, kept, "recover")
    revised = change(web, preview, "accept")
    assert revised["accepted"] == preview["proposal"] and not revised["proposal"]
    now[0] = datetime(2026, 12, 16, 20)
    change(
        web,
        revised,
        "review",
        review={"status": "partial", "next_step": "Finish the oak"},
    )
    tomorrow = read(client(profile), 1)
    assert tomorrow["seed"]["first_step"] == "Finish the oak"
    assert not tomorrow["seed"]["fixed"] and not tomorrow["accepted"]
    assert read(web)["review"]["status"] == "partial"
    with store.connect() as conn:
        for table in ("events", "reminders", "drafts"):
            assert conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0


def test_duplicate_and_competing_changes(profile):
    web = client(profile)
    state = change(web, read(web), "prepare", intent=INTENT)
    yes = command(state, "accept")
    no = command(state, "dismiss")

    def post(payload):
        return web.post("/v0/day", json=payload).status_code

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(post, [yes, no])) == [200, 409]
    current = read(web)
    assert current["revision"] == 2
    winner = yes if current["accepted"] else no
    assert post(winner) == 200 and read(web) == current
    assert post({**winner, "action": "clear"}) == 409


@pytest.mark.parametrize("source", ["event", "reminder", "time"])
def test_accept_rechecks_changed_facts(profile, source):
    web = client(profile)
    plan = accepted(web)
    preview = change(web, plan, "prepare", intent={**INTENT, "start": "10:00"})
    with store.connect() as conn:
        if source == "event":
            conn.execute(
                "INSERT INTO events(id,title,start,end) VALUES ('1','Private','2026-12-15T10:10','2026-12-15T10:25')"
            )
        elif source == "reminder":
            conn.execute(
                "INSERT INTO reminders(text,date,time) VALUES ('Private','2026-12-15','10:05')"
            )
        else:
            profile[1][0] = datetime(2026, 12, 15, 10, 6)
    assert read(web)["proposal_stale"]
    assert web.post("/v0/day", json=command(preview, "accept")).status_code == 409
    assert read(web)["accepted"] == plan["accepted"]
    assert "Private" not in str(read(web))


@pytest.mark.parametrize("source", ["event", "reminder"])
def test_each_version_checks_its_own_window_including_buffer(profile, source):
    web = client(profile)
    saved = accepted(web)
    profile[1][0] = datetime(2026, 12, 15, 13, 40)
    new = change(web, saved, "recover")

    def insert(at, end):
        with store.connect() as conn:
            if source == "event":
                conn.execute(
                    "INSERT INTO events(id,title,start,end) VALUES (?, 'Private',?,?)",
                    (at, "2026-12-15T" + at, "2026-12-15T" + end),
                )
            else:
                conn.execute(
                    "INSERT INTO reminders(text,date,time) VALUES ('Private','2026-12-15',?)",
                    (at,),
                )

    insert("15:00", "15:40")
    assert read(web) == new
    insert("09:00", "09:20")
    current = read(web)
    assert current["accepted_stale"] and not current["proposal_stale"]
    accepted_again = change(web, new, "accept")
    assert not accepted_again["accepted_stale"]
    insert("14:59", "15:05")
    assert read(web)["accepted_stale"]


def test_evening_correction_invalidates_only_dependent_suggestions(profile):
    web = client(profile)
    old = change(web, accepted(web), "review", review={"status": "missed"})
    seed = read(web, 1)
    linked = change(web, seed, "prepare", intent=seed["seed"], from_seed=True)
    corrected = change(
        web, old, "review", review={"status": "partial", "next_step": "Check lines"}
    )
    assert web.post("/v0/day", json=command(linked, "accept")).status_code == 409
    assert read(web, 1)["seed"]["first_step"] == "Check lines"
    plan = accepted(web, 1)
    change(web, corrected, "clear")
    assert read(web, 1) == plan
    assert not read(web)["review"] and not read(web)["accepted"]


@pytest.mark.parametrize("use_suggestion", [True, False])
def test_correction_tracks_choice_even_after_edits(profile, use_suggestion):
    web = client(profile)
    old = change(web, accepted(web), "review", review={"status": "missed"})
    seed = read(web, 1)
    prepared = change(
        web, seed, "prepare", intent=seed["seed"], from_seed=use_suggestion
    )
    edited = change(
        web,
        prepared,
        "prepare",
        intent={
            **seed["seed"],
            "goal": "Revised title" if use_suggestion else INTENT["goal"],
        },
    )
    same = change(web, old, "review", review={"status": "missed"})
    assert read(web, 1) == edited
    change(web, same, "review", review={"status": "skip"})
    assert (read(web, 1)["proposal"] is None) == use_suggestion
    assert web.post("/v0/day", json=command(edited, "accept")).status_code == (
        409 if use_suggestion else 200
    )


def test_date_and_scope_boundaries(profile):
    web = client(profile)
    assert (
        web.get("/v0/day", headers={"Origin": "https://example.invalid"}).status_code
        == 403
    )
    assert web.get("/v0/day?offset=-1").status_code == 422
    day = read(web)
    for invalid in (
        {"minutes": False},
        {"start": "24:00"},
        {"goal": " "},
        {"first_step": "a\nb"},
        {"minimum": 180},
    ):
        assert (
            web.post(
                "/v0/day", json=command(day, "prepare", intent={**INTENT, **invalid})
            ).status_code
            == 422
        )
    assert read(web) == day
    saved = accepted(web)
    assert (
        web.post(
            "/v0/day", json=command(saved, "review", review={"status": "partial"})
        ).status_code
        == 422
    )
    assert read(web) == saved
    profile[1][0] = datetime(2026, 12, 16, 0, 1)
    assert web.post("/v0/day", json=command(saved, "clear")).status_code == 409
    assert not read(web)["accepted"]


def test_skip_no_seed_clear_and_no_implicit_revival(profile):
    web = client(profile)
    state = change(web, accepted(web), "review", review={"status": "skip"})
    assert state["review"]["status"] == "skip" and not read(web, 1)["seed"]
    change(web, state, "review", review={"status": "missed"})
    day = read(web, 1)
    declined = change(web, change(web, day, "prepare", intent=day["seed"]), "dismiss")
    assert not declined["seed"] and not read(web, 1)["proposal"]


def test_next_step_reaches_today_without_inventing_a_deadline(profile):
    web = client(profile)
    db, now = profile
    saved = accepted(web)
    now[0] = datetime(2026, 12, 15, 20)
    change(
        web,
        saved,
        "review",
        review={"status": "partial", "next_step": "Finish the oak"},
    )
    now[0] = datetime(2026, 12, 16, 7)
    view = overview(web)
    assert not view["items"]
    (idea,) = view["ideas"]
    assert view["suggested_id"] == idea["id"]
    assert idea["steps"][0] == "Finish the oak"
    context = json.loads(chat_context.tool(db, live=True).run())
    assert context["free_minutes"] is None
    assert context["suggested_now"]["fits_now"] is None
    assert "finish_at" not in context["suggested_now"]
    assert "Finish the oak" in str(context["suggested_now"])
    state = read(web)
    change(
        web,
        change(web, state, "prepare", intent=state["seed"], from_seed=True),
        "dismiss",
    )
    assert not overview(web)["ideas"]
    assert (
        web.post(
            "/v0/day/schedule",
            json={
                "revision": view["revision"],
                "action": "place",
                "idea_id": idea["id"],
                "time": "10:00",
            },
        ).status_code
        == 409
    )


def test_personal_starters_follow_reminder_changes_and_never_check_it_off(profile):
    web = client(profile)
    db, now = profile
    overview(web)
    with store.connect() as conn:
        conn.execute("""INSERT INTO reminders (text,date,time,done,note)
                        VALUES ('Send invoice','2026-12-15',NULL,0,'Private detail')""")
    initial = overview(web)
    (idea,) = initial["ideas"]
    assert idea["minutes"] == 5 and idea["can_start"]
    assert "Private detail" not in chat_context.tool(db, live=True).run()

    def edit(action, **fields):
        return web.post(
            "/v0/day/schedule",
            json=dict(
                action=action,
                revision=initial["revision"],
                idea_id=idea["id"],
                **fields,
            ),
        )

    placed = edit("place", time="08:00").raise_for_status().json()["morning"]
    assert placed["items"][0]["idea_id"] == idea["id"]
    assert placed["ideas"][0]["scheduled_at"].endswith("08:00:00")
    assert edit("place", time="09:00").status_code == 409
    now[0] = datetime(2026, 12, 15, 7, 58)
    assert overview(web)["minutes_free"] == 2
    assert not edit("remove").raise_for_status().json()["morning"]["items"]
    assert (
        edit("complete").raise_for_status().json()["morning"]["ideas"][0]["completed"]
    )
    assert edit("complete").status_code == 409
    assert overview(client(profile))["suggested_id"] is None
    with store.connect() as conn:
        assert not conn.execute("SELECT done FROM reminders").fetchone()[0]
        conn.execute("UPDATE reminders SET text='Recheck invoice'")
    assert overview(web)["suggested_id"] != idea["id"]
    assert edit("place", time="09:00").status_code == 409


def test_morning_calendar_comparison_survives_sleep_and_expires(profile):
    web = client(profile)
    db, now = profile
    overview(web)
    with store.connect() as conn:
        conn.execute("""INSERT INTO events(id,title,start,end,description,origin)
            VALUES('1','Studio','2026-12-16T10:15','2026-12-16T10:45','Private note','local')""")
    calendar_watch.prepare(db, now[0])
    with store.connect() as conn:
        conn.execute("UPDATE events SET start='2026-12-16T10:05'")
        assert "Studio" not in str(
            [tuple(r) for r in conn.execute("SELECT * FROM today_event_times")]
        )
    now[0] = datetime(2026, 12, 16, 7)
    calendar_watch.prepare(db, now[0])
    view = overview(web)
    (finding,) = view["findings"]
    assert finding["kind"] == "update"
    assert finding["schedule_change"]["received"] is None
    assert finding["schedule_change"]["previous_start"].endswith("10:15:00")
    assert finding["schedule_change"]["start"].endswith("10:05:00")
    ref = chat_context.Selection(
        app="today", view=view["view_id"], kind="finding", indices=[0]
    )
    selected = chat_context.selected(db, ref, live=True)
    assert "10:05" in selected and "Private note" not in selected
    with store.connect() as conn:
        conn.execute("UPDATE events SET start='2026-12-16T10:15'")
    assert not overview(web)["findings"]
    assert chat_context.selected(db, ref, live=True) is None
    with store.connect() as conn:
        conn.execute("UPDATE events SET start='2026-12-16T10:00'")
    now[0] = datetime(2026, 12, 16, 11)
    assert not overview(web)["findings"]
