"""What an older version's four-question introduction left in a personal database: its own
tables go when the app starts, the notes, the name and the chat stay, and the chat stays
out of the memory."""

import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta

import pytest
import test_api_app as webapp
import test_desktop_profile as desktop
from fake_model_server import reply
from kept_note import keep

from assistant.api import profile as profiles
from assistant.conversations import harvest, record, retirement, store
from assistant.spaces import store as spaces
from assistant.today import project_reader

profile = desktop.profile
start, names, ran = webapp.start, webapp.names, webapp.ran
START = datetime(2026, 12, 18, 13, tzinfo=UTC)
SAID = "zebrawood is what I carve in the evenings"  # copied into the old tables

TABLES = """
CREATE TABLE owner_processed(
    thread_id TEXT, turn_id TEXT, PRIMARY KEY(thread_id,turn_id));
CREATE TABLE owner_declined(thread_id TEXT PRIMARY KEY);
CREATE TABLE portrait_sources(
    owner_id TEXT, thread_id TEXT, entry_id INTEGER, start INTEGER, stop INTEGER,
    PRIMARY KEY(owner_id,entry_id,start,stop));
CREATE TABLE portrait_reviews(thread_id TEXT PRIMARY KEY);
CREATE TABLE portrait_pending(
    id TEXT PRIMARY KEY,thread_id TEXT,kind TEXT,wording TEXT,parts TEXT,prior TEXT,
    revision INTEGER);
CREATE TABLE intro_review(
    thread_id TEXT PRIMARY KEY, through_id INTEGER NOT NULL,
    mode TEXT NOT NULL, state TEXT NOT NULL, due TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0, token TEXT NOT NULL);
CREATE TABLE intro_passages(
    id TEXT PRIMARY KEY, thread_id TEXT NOT NULL, entry_id INTEGER NOT NULL,
    start INTEGER NOT NULL, stop INTEGER NOT NULL, kind TEXT,
    UNIQUE(thread_id,entry_id,start,stop));
CREATE TABLE intro_guide(
    thread_id TEXT PRIMARY KEY, state TEXT NOT NULL, revision INTEGER NOT NULL,
    sources TEXT NOT NULL, skipped TEXT NOT NULL, waiting INTEGER NOT NULL);
CREATE TABLE intro_skipped(id INTEGER PRIMARY KEY);
CREATE TABLE desktop_onboarding(
    id INTEGER PRIMARY KEY CHECK(id=1), thread_id TEXT, complete INTEGER NOT NULL);
CREATE TABLE today_requests(
    id TEXT PRIMARY KEY, thread_id TEXT NOT NULL, turn_id TEXT NOT NULL,
    revision INTEGER NOT NULL, day TEXT NOT NULL, text TEXT NOT NULL,
    source TEXT NOT NULL, detail TEXT NOT NULL, requested_at TEXT NOT NULL,
    zone TEXT NOT NULL, UNIQUE(thread_id,turn_id));
"""
TRIGGERS = """
CREATE TRIGGER portrait_forget AFTER DELETE ON owner_notes BEGIN
    DELETE FROM portrait_sources WHERE owner_id=OLD.id; END;
CREATE TRIGGER portrait_correct AFTER UPDATE OF revision ON owner_notes BEGIN
    DELETE FROM portrait_sources WHERE owner_id=OLD.id; END;
CREATE TRIGGER portrait_clear AFTER DELETE ON owner_notes BEGIN
    DELETE FROM portrait_pending WHERE prior=OLD.id; END;
CREATE TRIGGER portrait_invalidate AFTER UPDATE OF revision ON owner_notes BEGIN
    DELETE FROM portrait_pending WHERE prior=OLD.id; END;
CREATE TRIGGER remove_today_request
    AFTER DELETE ON thread_entries WHEN OLD.kind='user'
    BEGIN DELETE FROM today_requests WHERE thread_id=OLD.thread_id; END;
"""
OLD = {line.split("(")[0].split()[-1] for line in TABLES.split("CREATE")[1:]}


def rows(path, tables):
    with closing(sqlite3.connect(path)) as db:
        return {t: db.execute(f"SELECT * FROM {t}").fetchall() for t in tables}


def schema(path):
    with closing(sqlite3.connect(path)) as db:
        return {name for (name,) in db.execute("SELECT name FROM sqlite_master")}


def as_it_was_left(path):
    """A finished introduction, two notes kept from it, one of them in a Space, and the
    copies the old tables held. Returns the chat and the notes."""
    note = keep(path, "I teach art", "fact")
    chat = note["thread_id"]
    keep(path, "Sam", "name", chat)
    space = spaces.make("School", "", path=path)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(
            "INSERT INTO space_links(space_id,kind,thing,filed_by,filed_at) "
            "VALUES(?,'memory',?,'person','2026-12-18')",
            (space.id, note["memory_id"].split("-")[1]),
        )
        db.execute("DELETE FROM first_meeting")
        db.executescript(TABLES + TRIGGERS)
        for table, values in {
            "owner_processed": (chat, "t1"),
            "owner_declined": ("another",),
            "portrait_sources": (note["id"], chat, 1, 0, 5),
            "portrait_reviews": (chat,),
            "portrait_pending": ("p1", chat, "interest", SAID, "[]", note["id"], 1),
            "intro_review": (chat, 1, "overnight", "pending", "2026", 0, "x"),
            "intro_passages": ("i1", chat, 1, 0, 9, "interest"),
            "intro_guide": (chat, "finished", 4, f'{{"a": "{SAID}"}}', "[]", 0),
            "intro_skipped": (1,),
            "desktop_onboarding": (1, chat, 1),
            "today_requests": ("tomorrow-1", chat, "t1", 1, "2026-12-15")
            + (SAID, SAID, "", "2026-12-14", "UTC"),
        }.items():
            marks = ",".join("?" * len(values))
            db.execute(f"INSERT INTO {table} VALUES({marks})", values)
    return chat, note


KEPT = (
    "owner_notes",
    "memories",
    "space_links",
    "desktop_profile",
    "meeting_threads",
    "conversations",
    "thread_entries",
)


def test_the_old_tables_go_once_and_the_notes_the_name_and_the_chat_stay(profile):
    path = profile[0]
    chat, note = as_it_was_left(path)
    assert OLD < schema(path) and len(OLD) == 11
    assert SAID.encode() in path.read_bytes()
    before = rows(path, KEPT)

    web = desktop.client(profile)

    assert not {n for n in schema(path) if n in OLD or n.startswith("portrait_")}
    assert "remove_today_request" not in schema(path)
    assert {"owner_greeting", "owner_corrected", "owner_erase"} < schema(path)
    assert SAID.encode() not in path.read_bytes()
    notes = [
        (ident, "also" if kind == "fact" else kind, *rest)
        for ident, kind, *rest in before["owner_notes"]
    ]
    assert rows(path, KEPT) == {**before, "owner_notes": notes}
    everything = path.read_bytes()
    assert rows(path, ["first_meeting"]) == {"first_meeting": [(1, "skipped", None)]}
    profiles.prepare(path)
    assert path.read_bytes() == everything

    assert web.get("/v0/profile").json() == {
        "name": "Sam",
        "meeting": {"state": "skipped", "thread_id": None},
    }
    assert webapp.read_thread(web, chat)["turns"]
    [found] = [n for n in web.get("/v0/owner").json()["notes"] if n["kind"] == "also"]
    assert (found["text"], found["revision"]) == ("I teach art", note["revision"])
    assert len(found["spaces"]) == 1 and found["source"] == "I teach art"
    edit = {"action": "edit", "revision": found["revision"], "text": "I teach pottery"}
    web.post("/v0/owner/" + note["id"], json=edit).raise_for_status()
    assert "I teach pottery" in str(web.get("/v0/owner").json())
    web.put("/v0/profile", json={"name": "Robin"}).raise_for_status()
    assert web.delete(f"/v0/threads/{chat}").status_code == 204
    kept = {n["text"] for n in web.get("/v0/owner").json()["notes"]}
    assert kept == {"Robin", "I teach pottery"}
    morning = web.get("/v0/day?offset=0&overview=true").json()["morning"]
    assert morning["findings"] == []


def test_another_app_leaves_a_database_as_it_is(profile):
    as_it_was_left(profile[0])
    desktop.client(profile, desktop=False)
    assert OLD < schema(profile[0])


@pytest.mark.parametrize("unsaved", ["", "?unsaved=save", "?unsaved=discard"])
def test_its_chat_is_deleted_without_a_question(profile, unsaved):
    web = desktop.client(profile)
    chat = keep(profile[0], "I teach art", "fact")["thread_id"]
    assert web.delete(f"/v0/threads/{chat}{unsaved}").status_code == 204
    assert web.get(f"/v0/threads/{chat}").status_code == 404
    [note] = web.get("/v0/owner").json()["notes"]
    assert note["text"] == "I teach art" and not note["source"]


def test_its_chat_stays_out_of_the_memory_until_it_expires(profile):
    path = profile[0]
    web = desktop.client(profile)
    chat = store.create_thread(meeting=True, db_path=path)
    said = "I need to finish my album tomorrow."
    now = START.isoformat()
    record.append_user(chat, "t", said, surface="web", db_path=path, now=now)
    detail = web.get(f"/v0/threads/{chat}").json()
    [listed] = web.get("/v0/threads").json()["threads"]
    for row in (listed, detail):
        assert row["meeting"] and row["memory"] == "none"
    assert web.post(f"/v0/threads/{chat}/save").status_code == 204
    with store.connect(path) as db:
        assert not project_reader.snapshot(db, knowledge=True)["messages"]
    after = START + timedelta(hours=6, minutes=1)
    assert retirement.retire_idle(after, db_path=path) == [chat]

    def forbidden(*args):
        pytest.fail("a meeting chat entered the memory")

    assert not harvest.harvest_chat(chat, after, distill=forbidden, db_path=path)
    assert harvest.harvest_pending(after, distill=forbidden, db_path=path) == []
    late = after + timedelta(days=30)
    store.set_pinned(chat, True, db_path=path)
    assert harvest.delete_expired(late, db_path=path) == []
    store.set_pinned(chat, False, db_path=path)
    assert harvest.delete_expired(late, db_path=path) == [chat]
    with store.connect(path) as db:
        for table in ("thread_entries", "meeting_threads"):
            assert not db.execute(f"SELECT * FROM {table}").fetchall()


def test_its_chat_goes_on_with_the_ordinary_answer(
    profile, start, model_server, names, ran
):
    with webapp.serving(profile[0], desktop=True) as web:
        chat = keep(profile[0], "I teach art", "fact")["thread_id"]
        model_server.script(reply("Tell me about a class."))
        messages = webapp.whole_turn(web, chat, "Please don't take notes tomorrow.")
        assert webapp.glued(messages) == "Tell me about a class."
        assert webapp.listed(web, chat)["memory"] == "none"
