"""What an older version left in a personal database when it read the chats at night for
projects: they go when the app starts, the topics and what was found for them stay."""

import json
import sqlite3
from contextlib import closing

import pytest
import test_desktop_profile as desktop
import test_today_api as planner
from kept_note import keep

from assistant.api import profile as profiles
from assistant.conversations import store
from assistant.today import daily, placement
from assistant.tools import store as tools

profile = desktop.profile
SAID = "zebrawood bowls for the spring fair"  # what was read from a chat
TOPIC = "Outdoor light photography"
KEY = "project-" + "a" * 32

TABLES = """
CREATE TABLE today_preparation(
    id INTEGER PRIMARY KEY CHECK(id=1), preferences TEXT NOT NULL, epoch INTEGER NOT NULL,
    state TEXT DEFAULT 'idle', checked_at TEXT, checked_day TEXT,
    inputs TEXT, projects TEXT DEFAULT '[]', studies TEXT DEFAULT '{}',
    retry_at TEXT, attempts INTEGER DEFAULT 0);
CREATE TABLE today_project_updates(
    key TEXT PRIMARY KEY, done INTEGER NOT NULL, next_step TEXT,
    changed TEXT NOT NULL, thread TEXT NOT NULL, previous_step TEXT);
CREATE TABLE today_sessions(day TEXT NOT NULL, idea_id TEXT PRIMARY KEY);
"""
TRIGGERS = {
    "today_invalidate_thread_entries_DELETE": "DELETE ON thread_entries",
    "today_invalidate_conversations_DELETE": "DELETE ON conversations",
    "today_invalidate_memories_DELETE": "DELETE ON memories",
    "today_invalidate_memories_UPDATE": "UPDATE OF essence,points_to ON memories",
    "today_invalidate_spaces_UPDATE": "UPDATE OF state,name ON spaces",
}


def study():
    return {
        "summary": "Public sources · " + TOPIC,
        "insight": "Low light softens shadows.",
        "next_step": "Photograph one wall twice.",
        "limit": "These public pages are about the topic you chose, not about you.",
        "sources": [{"title": "example.org", "text": "Low light is soft."}],
        "day": "2026-12-15",
    }


def as_it_was_left(path, **preferences):
    """A night that read one project and looked up one topic, with a next step saved for
    the project and a session of it in the calendar. Returns the note of the chat."""
    note = keep(path, "I turn bowls on a lathe", "also")
    prefs = {"enabled": True, "knowledge": True, "hour": 5, "topics": [TOPIC]}
    projects = [{"key": KEY, "action": SAID, "thread": note["thread_id"]}]
    tools.ensure_ready()
    with tools.connect() as db:
        db.execute("""INSERT INTO events(id,title,start,end,origin)
            VALUES('bowl','A session','2026-12-15T10:00','2026-12-15T10:20','local')""")
        placement._prepare_links(db)
        links = [(f"2026-12-15/{KEY}", "bowl"), ("focus-1", "another")]
        db.executemany("INSERT INTO morning_placements VALUES(?,?)", links)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("PRAGMA secure_delete=ON")  # as the app writes
        db.executescript(TABLES)
        db.execute(
            "INSERT INTO today_preparation VALUES(1,?,7,'ready',?,?,?,?,?,NULL,1)",
            (json.dumps({**prefs, **preferences}), "2026-12-15T10:00:00+00:00")
            + ("2026-12-15", "digest", json.dumps(projects))
            + (json.dumps({TOPIC: study()}),),
        )
        db.execute(
            "INSERT INTO today_project_updates VALUES(?,0,?,'2026-12-15',?,NULL)",
            (KEY, "Sand the " + SAID, note["thread_id"]),
        )
        sessions = [("2026-12-15", KEY), ("2026-12-15", "focus-2")]
        db.executemany("INSERT INTO today_sessions VALUES(?,?)", sessions)
        for name, event in TRIGGERS.items():
            db.execute(f"""CREATE TRIGGER {name} AFTER {event} BEGIN
                UPDATE today_preparation SET projects='[]', inputs=NULL,
                       checked_day=NULL, state='idle', retry_at=NULL, attempts=0;
                DELETE FROM today_project_updates WHERE 1; END""")
    return note


def test_the_projects_go_and_the_topic_stays_with_what_was_found(profile):
    path = profile[0]
    note = as_it_was_left(path)
    assert SAID.encode() in path.read_bytes()

    web = desktop.client(profile)

    assert web.get("/v0/preparation").json() == {
        "hour": 5,
        "topics": [TOPIC],
        "epoch": 7,
        "state": "ready",
        "checked_at": "2026-12-15T10:00:00+00:00",
    }
    morning = planner.overview(web)
    [found] = [f for f in morning["findings"] if f.get("web")]
    assert found["web"]["insight"] == "Low light softens shadows."
    [entry] = morning["items"]
    assert entry["title"] == "A session" and entry["idea_id"] is None
    assert not morning["ideas"]
    with daily.connect(path) as db:
        names = {name for (name,) in db.execute("SELECT name FROM sqlite_master")}
        assert not {n for n in names if n.startswith("today_invalidate_")}
        assert "today_project_updates" not in names
        assert not {"inputs", "projects"} & set(daily.read(db).keys())
        links = db.execute("SELECT idea_id FROM morning_placements").fetchall()
        assert [key for (key,) in links] == ["focus-1"]
        sessions = db.execute("SELECT idea_id FROM today_sessions").fetchall()
        assert [key for (key,) in sessions] == ["focus-2"]
    left = b"".join(f.read_bytes() for f in path.parent.glob(path.name + "*"))
    assert not [w for w in (SAID, KEY, "today_invalidate") if w.encode() in left]
    everything = path.read_bytes()
    profiles.prepare(path)
    assert path.read_bytes() == everything

    [known] = [n for n in web.get("/v0/owner").json()["notes"] if n["kind"] == "also"]
    edit = {"action": "edit", "revision": known["revision"], "text": "I turn vases"}
    web.post("/v0/owner/" + note["id"], json=edit).raise_for_status()
    assert "I turn vases" in str(web.get("/v0/owner").json())
    assert store.delete_chat(note["thread_id"], discard=True, db_path=path) == "deleted"
    assert web.get("/v0/preparation").json()["state"] == "ready"


@pytest.mark.parametrize(
    "preferences", [{"topics": []}, {"enabled": False, "topics": []}]
)
def test_a_night_that_only_read_projects_is_off(profile, preferences):
    as_it_was_left(profile[0], **preferences)
    state = desktop.client(profile).get("/v0/preparation").json()
    assert (state["state"], state["hour"], state["topics"]) == ("off", 5, [])
