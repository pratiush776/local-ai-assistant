"""Only opt-in demos import sample events, once per calendar. No live profile."""

import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from assistant import knowledge_view
from assistant.calendar_view import PROVIDER
from assistant.people import store as people
from assistant.spaces import store as spaces
from assistant.tools import registry, store

SAMPLE = {
    "id": "7",
    "title": "Ceramics class",
    "start": "2024-05-15T09:00",
    "end": "2024-05-15T10:00",
}


@pytest.fixture(autouse=True)
def profile(tmp_path, monkeypatch):
    seed = tmp_path / "calendar.json"
    seed.write_text(json.dumps({"events": [SAMPLE]}))
    monkeypatch.setattr(store, "CALENDAR_SEED", seed)
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "scratch.db")
    monkeypatch.setattr(store, "_db_ready", False)
    monkeypatch.delenv("ASSISTANT_DEMO_CALENDAR", raising=False)
    monkeypatch.setenv("ASSISTANT_TODAY", "2024-05-15")


def events():
    with store.connect() as db:
        return [tuple(r) for r in db.execute("SELECT id, origin FROM events")]


@pytest.mark.parametrize("setting", [None, "0", "false"])
def test_local_calendar_ignores_persona_files_even_with_date_pinned(
    setting, monkeypatch
):
    if setting is not None:
        monkeypatch.setenv("ASSISTANT_DEMO_CALENDAR", setting)
    store.ensure_ready()
    assert events() == []
    monkeypatch.setenv("ASSISTANT_DEMO_CALENDAR", "1")
    store.init_db()
    assert events() == []
    registry.run("add_event", {"title": "Lunch", "date": "2024-05-15"})
    assert PROVIDER.get(["event-1"])["event-1"].fields["origin"] == "local"
    PROVIDER.act("event-1", "delete")
    store.init_db()
    assert events() == []


def test_demo_origin_survives_edit_and_a_restart_without_the_flag(monkeypatch):
    monkeypatch.setenv("ASSISTANT_DEMO_CALENDAR", "1")
    store.ensure_ready()
    [item] = PROVIDER.list("today", None, None).items
    assert item.fields["origin"] == "demo"
    PROVIDER.act(
        "event-7",
        "edit",
        fields={
            "title": "Glazing class",
            "date": "2024-05-15",
            "start": "09:00",
            "end": "10:00",
        },
    )
    monkeypatch.delenv("ASSISTANT_DEMO_CALENDAR")
    store.init_db()
    fields = PROVIDER.get(["event-7"])["event-7"].fields
    assert (fields["title"], fields["origin"]) == ("Glazing class", "demo")


def test_opening_a_space_after_removing_the_only_demo_event_preserves_empty_calendar(
    monkeypatch,
):
    monkeypatch.setenv("ASSISTANT_DEMO_CALENDAR", "1")
    store.ensure_ready()
    space = spaces.make("Garden", "", path=store.DB_PATH)
    person = people.create_person("Robin")
    spaces.file(space.id, "person", str(person), by="person", path=store.DB_PATH)
    PROVIDER.act("event-7", "delete")

    # The first tool access after a restart can be an unrelated Knowledge read.
    monkeypatch.setattr(store, "_db_ready", False)
    page = knowledge_view.Knowledge(store.DB_PATH).open(f"space-{space.id}")
    assert "Robin" in page["text"]
    assert store._db_ready and events() == []
    registry.run("add_event", {"title": "Break", "date": "2024-05-15"})
    assert events() == [("8", "local")]


@pytest.mark.parametrize("populated", [True, False])
def test_old_calendar_is_never_reseeded_or_assigned_a_guessed_origin(
    monkeypatch, populated
):
    monkeypatch.setenv("ASSISTANT_DEMO_CALENDAR", "1")
    with store.connect() as db:
        db.execute(
            "CREATE TABLE events (id TEXT PRIMARY KEY, title TEXT, start TEXT, end TEXT, location TEXT)"
        )
        if populated:
            db.execute("INSERT INTO events VALUES (:id,:title,:start,:end,'')", SAMPLE)
    store.init_db()
    store.init_db()
    assert events() == ([("7", None)] if populated else [])
    if populated:
        assert "origin" not in PROVIDER.get(["event-7"])["event-7"].fields


def test_parallel_first_opens_import_the_demo_and_initialize_ids_once(monkeypatch):
    monkeypatch.setenv("ASSISTANT_DEMO_CALENDAR", "1")
    start = Barrier(4)

    def initialize():
        start.wait(timeout=10)
        store.init_db()

    with ThreadPoolExecutor(max_workers=4) as pool:
        tasks = [pool.submit(initialize) for _ in range(4)]
        for task in tasks:
            task.result()
    assert events() == [("7", "demo")]
    with store.connect() as db:
        assert [row[0] for row in db.execute("SELECT last FROM event_ids")] == [7]


def test_failed_demo_import_rolls_back_the_calendar_for_a_clean_retry(monkeypatch):
    monkeypatch.setenv("ASSISTANT_DEMO_CALENDAR", "1")
    good = store.CALENDAR_SEED.read_text()
    store.CALENDAR_SEED.write_text(json.dumps({"events": [SAMPLE, SAMPLE]}))
    with pytest.raises(sqlite3.IntegrityError):
        store.init_db()
    store.CALENDAR_SEED.write_text(good)
    store.init_db()
    assert events() == [("7", "demo")]


def test_temporary_eval_is_seeded_without_creating_a_disk_profile():
    with store.temporary_database():
        assert events() == [("7", "demo")]
        PROVIDER.act("event-7", "delete")
        store.init_db()
        assert events() == []
    assert not store.DB_PATH.exists()
