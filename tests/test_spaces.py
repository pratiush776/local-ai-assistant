"""Spaces in Knowledge (`assistant.spaces.store`, `assistant.knowledge_view`): the store's
rules; the Spaces tab, its rows and its search; a space opened, and the spaces a memory,
a person or a file is in; each change by hand through the real app (a space made,
edited, archived, brought back, deleted; a thing filed into it and taken out), with its
quiet line and every refusal; a link whose thing is gone, removed by the store that
removes the thing or when it is met; and what the model reads of the tab and a space.

Every store is on the test's own database, as `tests/test_knowledge_view.py` sets it
up (its fixtures); the model is scripted. No model server, no network.
"""

import json
import sqlite3
from contextlib import closing, contextmanager

import pytest
import test_api_app
import test_knowledge_view
from fake_model_server import final, reply, tool_call
from test_knowledge_view import (
    a_chat_with_a_turn,
    act,
    file,
    hand_notes,
    memory,
    person,
)
from test_snapshot import turn

from assistant import app_view, ingest, knowledge_view
from assistant.agent import snapshot
from assistant.api import runs
from assistant.app_view import Ref
from assistant.ingest import documents
from assistant.media.keeper import Keeper
from assistant.memory import store as memory_store
from assistant.people import store as people
from assistant.spaces import store as spaces
from assistant.tools import registry, screen
from assistant.tools import spaces as space_tool

db = test_api_app.db
start = test_api_app.start
ran = test_api_app.ran
names = test_api_app.names
client = test_api_app.client
embedded = test_knowledge_view.embedded
knowledge = test_knowledge_view.knowledge
asking_about_a_memory = test_knowledge_view.asking_about_a_memory

SPACES = "/v0/apps/knowledge/spaces"


def make(client, name, description="", **body):
    return client.post(SPACES, json={"name": name, "description": description, **body})


def made(client, name, description="") -> str:
    answer = make(client, name, description)
    assert answer.status_code == 201, answer.json()
    [ref] = answer.json()["changed"]
    return ref["id"]


def key(space_id: str) -> int:
    return int(space_id.removeprefix("space-"))


def filed(db) -> list[tuple]:
    with closing(sqlite3.connect(db)) as con:
        return con.execute(
            "SELECT space_id, kind, thing, filed_by FROM space_links ORDER BY rowid"
        ).fetchall()


def rows(knowledge, tab="spaces", q=None) -> list[dict]:
    return [item.fields for item in knowledge.list(tab, q, None).items]


# ---------- the store ----------


@pytest.mark.parametrize(
    ("given", "kept"),
    [
        ("  Health  ", "Health"),
        ("x" * 60, "x" * 60),
        ("x" * 61, None),
        ("", None),
        ("   ", None),
        ("Two\nlines", None),
        ("Tab\there", None),
        (7, None),
    ],
)
def test_a_name_is_trimmed_one_line_of_at_most_sixty(given, kept):
    assert spaces.name_of(given) == kept


@pytest.mark.parametrize(
    ("given", "kept"),
    [
        ("", ""),
        ("  Runs and the knee  ", "Runs and the knee"),
        ("Line one\nline two", "Line one\nline two"),
        ("y" * 500, "y" * 500),
        ("y" * 501, None),
        ("bell\x07", None),
        (None, None),
    ],
)
def test_a_description_is_at_most_five_hundred(given, kept):
    assert spaces.description_of(given) == kept


def test_a_name_is_unique_in_any_case(tmp_path):
    path = tmp_path / "app.db"
    spaces.make("Ärzte", "", path=path)
    for taken in ("ärzte", "ÄRZTE"):
        with pytest.raises(spaces.Taken):
            spaces.make(taken, "", path=path)
    other = spaces.make("Health", "", path=path)
    with pytest.raises(spaces.Taken):
        spaces.edit(other, "ärzte", "", path=path)
    # its own name in another case is its own
    assert spaces.edit(other, "HEALTH", "", path=path).name == "HEALTH"


def test_a_change_is_made_to_the_version_read(tmp_path):
    path = tmp_path / "app.db"
    space = spaces.make("Health", "", path=path)
    now = spaces.edit(space, "Fitness", "Runs", path=path)
    assert (now.name, now.description, now.made_at) == (
        "Fitness",
        "Runs",
        space.made_at,
    )
    for change in (
        lambda: spaces.edit(space, "Other", "", path=path),
        lambda: spaces.set_state(space, spaces.ARCHIVED, path=path),
        lambda: spaces.delete(space, path=path),
    ):
        with pytest.raises(spaces.Changed):
            change()
    assert spaces.get(space.id, path=path) == now


def test_an_archived_space_takes_no_filing_but_gives_things_back(tmp_path):
    path = tmp_path / "app.db"
    space = spaces.make("Health", "", path=path)
    spaces.file(space.id, "memory", "1", by="person", path=path)
    with pytest.raises(spaces.Changed):  # in it already
        spaces.file(space.id, "memory", "1", by="person", path=path)
    archived = spaces.set_state(
        spaces.get(space.id, path=path), spaces.ARCHIVED, path=path
    )
    with pytest.raises(spaces.Changed):  # already archived
        spaces.set_state(archived, spaces.ARCHIVED, path=path)
    with pytest.raises(spaces.Changed):
        spaces.file(space.id, "person", "2", by="person", path=path)
    assert spaces.links(path=path) == [(space.id, "memory", "1")]
    spaces.unfile(space.id, "memory", "1", path=path)
    with pytest.raises(spaces.Changed):  # not in it
        spaces.unfile(space.id, "memory", "1", path=path)
    with pytest.raises(spaces.Changed):  # no such space
        spaces.file(999, "memory", "1", by="person", path=path)
    assert spaces.links(path=path) == []


def test_an_archived_space_takes_nothing_added_even_what_it_holds(tmp_path):
    path = tmp_path / "app.db"
    space = spaces.make("Health", "", path=path)
    spaces.add(space.id, [("memory", "1")], by="person", path=path)
    assert spaces.add(space.id, [("memory", "1")], by="person", path=path) == []
    spaces.set_state(spaces.get(space.id, path=path), spaces.ARCHIVED, path=path)
    with pytest.raises(spaces.Changed):  # archived, though every thing is in it
        spaces.add(space.id, [("memory", "1")], by="person", path=path)
    with pytest.raises(spaces.Changed):  # gone
        spaces.add(999, [("memory", "1")], by="person", path=path)


def test_adding_and_placing_take_the_write_lock_before_they_read(tmp_path, monkeypatch):
    path = tmp_path / "app.db"
    space = spaces.make("Health", "", path=path)
    said: list[str] = []
    opened = spaces._connect

    @contextmanager
    def traced(at):
        with opened(at) as db:
            db.set_trace_callback(said.append)
            yield db

    monkeypatch.setattr(spaces, "_connect", traced)
    spaces.add(space.id, [("memory", "1")], by="person", path=path)
    assert said[0] == "BEGIN IMMEDIATE"
    said.clear()
    spaces.place("memory", "2", [space.id], before=[], by="person", path=path)
    assert said[0] == "BEGIN IMMEDIATE"


def test_a_filing_that_lands_meanwhile_is_passed_over(tmp_path):
    """A link written between what adding or placing reads and what it writes (here by
    a trigger on the space's change) is passed over, never an error."""
    path = tmp_path / "app.db"
    health = spaces.make("Health", "", path=path)
    moving = spaces.make("Moving house", "", path=path)

    def meanwhile(space_id: int) -> None:
        """Memory 2 filed into the space `space_id` as that space is changed."""
        with closing(sqlite3.connect(path)) as con, con:
            con.execute("DROP TRIGGER IF EXISTS meanwhile")
            con.execute(
                "CREATE TRIGGER meanwhile AFTER UPDATE OF changed_at ON spaces "
                f"WHEN NEW.id = {space_id} BEGIN INSERT OR IGNORE INTO space_links "
                "(space_id, kind, thing, filed_by, filed_at) "
                "VALUES (NEW.id, 'memory', '2', 'splash', NEW.changed_at); END"
            )

    meanwhile(health.id)
    added = spaces.add(
        health.id, [("memory", "1"), ("memory", "2")], by="person", path=path
    )
    assert added == [("memory", "1")]
    meanwhile(moving.id)
    into, out = spaces.place(
        "memory", "2", [moving.id], before=[health.id], by="person", path=path
    )
    assert (into, out) == ([], [health.id])
    assert sorted(spaces.links(path=path)) == [
        (health.id, "memory", "1"),
        (moving.id, "memory", "2"),
    ]


def test_a_space_deleted_takes_its_links_and_nothing_else(tmp_path):
    path = tmp_path / "app.db"
    health = spaces.make("Health", "", path=path)
    moving = spaces.make("Moving house", "", path=path)
    for space in (health, moving):
        spaces.file(space.id, "memory", "1", by="person", path=path)
    spaces.delete(spaces.get(health.id, path=path), path=path)
    assert spaces.get(health.id, path=path) is None
    assert spaces.links(path=path) == [(moving.id, "memory", "1")]


def test_unlink_does_nothing_in_a_database_with_no_spaces():
    with closing(sqlite3.connect(":memory:")) as con:
        spaces.unlink(con, "person", [1])  # an eval's in-memory tools database
        assert con.execute("SELECT name FROM sqlite_master").fetchall() == []


# ---------- the tab and its rows ----------


def test_the_spaces_tab_lists_the_active_then_the_archived(client, db, knowledge):
    old = made(client, "Old flat", "Packing  list\nand keys")
    health = made(client, "Health", "Doctor visits and running")
    moving = made(client, "Moving house")
    mid = memory(db, "The user's knee hurts after 3 km")
    pid = person(db, "Dr. Okoye")
    doc = file(db, "10K plan.pdf")
    for thing in (f"memory-{mid}", f"person-{pid}", f"file-{doc}"):
        assert act(client, thing, action="file", text=health).status_code == 200
    assert act(client, old, action="archive").status_code == 200

    listed = knowledge.list("spaces", None, None)

    assert listed.what == "spaces"
    assert [item.ref.id for item in listed.items] == [health, moving, old]
    assert [item.fields for item in listed.items] == [
        {
            "kind": "space",
            "title": "Health",
            "line": "3 things · Doctor visits and running",
            "date": listed.items[0].fields["date"],
            "progress": None,
            "archived": False,
        },
        {
            "kind": "space",
            "title": "Moving house",
            "line": "Nothing filed",
            "date": listed.items[1].fields["date"],
            "progress": None,
            "archived": False,
        },
        {
            "kind": "space",
            "title": "Old flat",
            "line": "Archived · Nothing filed · Packing list and keys",
            "date": listed.items[2].fields["date"],
            "progress": None,
            "archived": True,
        },
    ]
    # filing changed Health: it is the most recently changed
    assert listed.items[0].fields["date"] > listed.items[1].fields["date"]
    # the row as the model reads it
    assert listed.items[2].line == (
        "space | Old flat | Archived · Nothing filed · Packing list and keys"
    )
    one = act(client, f"memory-{mid}", action="unfile", text=health)
    assert one.status_code == 200
    assert rows(knowledge)[0]["line"] == "2 things · Doctor visits and running"
    assert act(client, f"person-{pid}", action="unfile", text=health).status_code == 200
    assert rows(knowledge)[0]["line"] == "1 thing · Doctor visits and running"


def test_all_and_its_search_hold_no_space(client, db, knowledge):
    made(client, "Health", "Doctor visits")
    mid = memory(db, "Health insurance renews in May")

    assert [item.ref.id for item in knowledge.list("all", None, None).items] == [
        f"memory-{mid}"
    ]
    for tab in (None, "all", "memories"):
        searched = knowledge.list(tab, "health", None)
        assert [item.ref.id for item in searched.items] == [f"memory-{mid}"]


def test_the_spaces_tab_searches_names_and_descriptions(client, db, knowledge):
    health = made(client, "Health", "Doctor visits and running")
    moving = made(client, "Moving house", "Boxes, the van, the DOCTOR's new address")
    made(client, "Garden")
    memory(db, "The doctor is on Elm Street")

    searched = knowledge.list("spaces", "doctor", None)

    assert [item.ref.id for item in searched.items] == [moving, health]
    assert searched.what == 'spaces matching "doctor"'
    assert [i.ref.id for i in knowledge.list("spaces", "moving", None).items] == [
        moving
    ]
    # through the app: a search names its tab when it is the Spaces tab, no other
    answer = client.get(
        "/v0/apps/knowledge/items", params={"tab": "spaces", "q": " doctor "}
    ).json()
    assert [row["ref"]["id"] for row in answer["rows"]] == [moving, health]
    assert answer["what"] == 'spaces matching "doctor"'
    refused = client.get(
        "/v0/apps/knowledge/items", params={"tab": "memories", "q": "doctor"}
    )
    assert (refused.status_code, refused.json()) == (422, {"error": "query"})


def test_the_spaces_tab_comes_in_batches(client, db, knowledge, monkeypatch):
    monkeypatch.setattr(knowledge_view, "BATCH", 2)
    ids = [made(client, f"Space {n}") for n in range(3)]
    archived = made(client, "Archived one")
    assert act(client, archived, action="archive").status_code == 200

    first = client.get("/v0/apps/knowledge/items", params={"tab": "spaces"}).json()
    then = client.get(
        "/v0/apps/knowledge/items", params={"tab": "spaces", "cursor": first["next"]}
    ).json()

    got = [(r["ref"]["id"], r["pos"]) for r in first["rows"] + then["rows"]]
    assert got == [(ids[2], 1), (ids[1], 2), (ids[0], 3), (archived, 4)]
    assert then["next"] is None


# ---------- a space opened, and a thing's spaces ----------


def test_a_space_opened_shows_what_is_filed_people_then_memories_then_files(
    client, db, knowledge
):
    health = made(client, "Health", "Doctor visits\nand running")
    mid = memory(db, "The user's knee hurts after 3 km")
    pid = person(db, "Dr. Okoye", labels=("my GP",))
    doc = file(db, "10K plan.pdf")
    for thing in (f"file-{doc}", f"memory-{mid}", f"person-{pid}"):
        assert act(client, thing, action="file", text=health).status_code == 200

    opened = knowledge.open(health)

    assert opened["ref"] == {"kind": "space", "id": health}
    assert (opened["kind"], opened["title"], opened["subtitle"]) == (
        "space",
        "Health",
        None,
    )
    assert opened["actions"] == ["edit", "archive", "delete", "add"]
    about, held = opened["sections"]
    assert about == {
        "heading": "What it's for",
        "blocks": [{"type": "text", "text": "Doctor visits\nand running"}],
        "count": None,
    }
    assert (held["heading"], held["count"]) == ("In this space", 3)
    # one list, people then memories then files
    [block] = held["blocks"]
    assert [i["ref"]["id"] for i in block["items"]] == [
        f"person-{pid}",
        f"memory-{mid}",
        f"file-{doc}",
    ]
    assert block["items"][0]["line"] == "My GP"
    file_line = block["items"][2]["line"]
    # as the model reads it
    assert opened["text"] == (
        "space | Health\n"
        "What it's for:\n"
        "- Doctor visits and running\n"
        "In this space:\n"
        "- Dr. Okoye | My GP\n"
        "- The user's knee hurts after 3 km | From a chat that was deleted\n"
        f"- 10K plan.pdf | {file_line}"
    )
    # through the app, as the page reads it
    page = client.get(f"/v0/apps/knowledge/items/{health}").json()
    assert page == {
        k: v for k, v in opened.items() if k not in ("text", "outside_text")
    }


def test_a_space_with_nothing_filed_and_an_archived_one(client, db, knowledge):
    empty = made(client, "Garden")
    opened = knowledge.open(empty)
    # the page draws the card's heading row alone; the model reads it in words
    assert opened["sections"] == [
        {"heading": "In this space", "blocks": [], "count": 0}
    ]
    assert opened["text"] == (
        "space | Garden\nIn this space:\n- Nothing is filed here yet."
    )
    assert act(client, empty, action="archive").status_code == 200
    opened = knowledge.open(empty)
    assert opened["subtitle"] == "Archived"
    assert opened["actions"] == ["edit", "restore", "delete"]
    assert opened["text"].splitlines()[:2] == ["space | Garden", "Archived"]
    for gone in ("space-999", "space-0", "space-01"):
        with pytest.raises(app_view.NotFound):
            knowledge.open(gone)


def test_a_thing_opened_shows_the_spaces_it_is_in(client, db, knowledge):
    health = made(client, "Health", "Doctor visits")
    old = made(client, "Old flat")
    made(client, "Garden")
    mid = memory(db, "The user's knee hurts after 3 km")
    pid = person(db, "Dr. Okoye")
    doc = file(db, "10K plan.pdf")
    things = (f"memory-{mid}", f"person-{pid}", f"file-{doc}")
    for thing in things:
        for space in (health, old):
            assert act(client, thing, action="file", text=space).status_code == 200
    assert act(client, old, action="archive").status_code == 200

    for thing in things:
        section = knowledge.open(thing)["sections"][-1]
        assert (section["heading"], section["count"]) == ("Spaces", 2)
        [links] = section["blocks"]
        assert [(i["ref"]["id"], i["title"], i["line"]) for i in links["items"]] == [
            (health, "Health", "3 things · Doctor visits"),
            (old, "Old flat", "Archived · 3 things"),
        ]
    assert knowledge.open(f"memory-{mid}")["text"].endswith(
        "Spaces:\n- Health | 3 things · Doctor visits\n- Old flat | Archived · 3 things"
    )
    lone = memory(db, "Unfiled")
    opened = knowledge.open(f"memory-{lone}")
    # the page always has the card (its "Add" lives there); the model is not told it
    assert opened["sections"][-1] == {"heading": "Spaces", "blocks": [], "count": 0}
    assert "Spaces" not in opened["text"]


# ---------- a link whose thing is gone ----------


def test_the_stores_that_remove_a_thing_remove_its_links(client, db, knowledge):
    health = made(client, "Health")
    erased = memory(db, "The user's PIN is 4321")
    plan, _ = documents.get_or_create("blob-plan", "plan.pdf", db_path=db)
    pointer = memory(db, "Pointer to the plan", points_to={plan.doc_id})
    pid = person(db, "Dr. Okoye")
    kept = memory(db, "The user dislikes olives")
    for thing in (
        f"memory-{erased}",
        f"memory-{pointer}",
        f"person-{pid}",
        f"file-{plan.doc_id}",
        f"memory-{kept}",
    ):
        assert act(client, thing, action="file", text=health).status_code == 200

    assert act(client, f"memory-{erased}", action="erase").status_code == 200
    people.delete_person(pid)
    assert ingest.erase(plan.doc_id, db_path=db)  # the file, and its pointer memory

    # each went in its own store's change: nothing was healed by a read
    assert filed(db) == [(key(health), "memory", str(kept), "person")]


def test_a_link_whose_thing_is_gone_is_not_shown_and_is_removed_when_met(
    client, db, knowledge
):
    health = made(client, "Health")
    gone = memory(db, "Gone by another road")
    kept = memory(db, "The user dislikes olives")
    for mid in (gone, kept):
        assert (
            act(client, f"memory-{mid}", action="file", text=health).status_code == 200
        )
    with sqlite3.connect(db) as con:  # gone without its store's unlink
        con.execute("DELETE FROM memories WHERE id = ?", (gone,))

    [row] = rows(knowledge)
    assert row["line"] == "1 thing"
    assert filed(db) == [(key(health), "memory", str(kept), "person")]
    [_, held] = [None, *knowledge.open(health)["sections"]][-2:]
    assert [i["ref"]["id"] for i in held["blocks"][0]["items"]] == [f"memory-{kept}"]


# ---------- a space made by hand ----------


def test_a_space_made_by_hand_leaves_its_line(client, db, knowledge, model_server):
    thread_id = a_chat_with_a_turn(client, model_server)

    answer = make(client, "  Health  ", "  Doctor visits  ", thread_id=thread_id)

    assert answer.status_code == 201
    [ref] = answer.json()["changed"]
    assert answer.json()["line"] == "You made the space Health."
    space = spaces.get(key(ref["id"]), path=db)
    assert (space.name, space.description, space.state) == (
        "Health",
        "Doctor visits",
        "active",
    )
    [note] = hand_notes(db, thread_id)
    assert note == {
        "app": "knowledge",
        "action": "make",
        "refs": [ref],
        "line": "You made the space Health.",
    }
    # a description is not needed, and no chat writes no line
    bare = client.post(SPACES, json={"name": "Garden"})
    assert bare.status_code == 201 and bare.json()["line"] is None


@pytest.mark.parametrize(
    ("body", "status", "word"),
    [
        ({"name": ""}, 422, "text"),
        ({"name": "   "}, 422, "text"),
        ({"name": "x" * 61}, 422, "text"),
        ({"name": "A\nB"}, 422, "text"),
        ({"name": 7}, 422, "text"),
        ({}, 422, "text"),
        ({"name": "Garden", "description": "y" * 501}, 422, "text"),
        ({"name": "Garden", "description": 3}, 422, "text"),
        ({"name": "health"}, 409, "exists"),
        ({"name": "Garden", "thread_id": 4}, 422, "thread_id"),
    ],
)
def test_a_space_made_refuses_what_it_can_not_take(
    client, db, knowledge, body, status, word
):
    made(client, "Health")

    refused = client.post(SPACES, json=body)

    assert (refused.status_code, refused.json()) == (status, {"error": word})
    assert [s.name for s in spaces.every(path=db)] == ["Health"]


def test_a_space_made_is_refused_while_away_or_busy(
    client, db, knowledge, model_server, monkeypatch
):
    thread_id = a_chat_with_a_turn(client, model_server)
    with monkeypatch.context() as m:
        m.setattr(Keeper, "away", lambda self: {"job_id": "j", "kind": "video"})
        away = make(client, "Health", thread_id=thread_id)
    with monkeypatch.context() as m:
        m.setattr(runs.Runs, "running", lambda self, chat: chat == thread_id)
        busy = make(client, "Health", thread_id=thread_id)
    with monkeypatch.context() as m:
        m.setattr(runs.Runs, "held", lambda self, chat: "saving")
        saving = make(client, "Health", thread_id=thread_id)

    assert (away.status_code, away.json()) == (409, {"error": "away"})
    assert (busy.status_code, busy.json()) == (409, {"error": "busy"})
    assert (saving.status_code, saving.json()) == (409, {"error": "busy"})
    assert spaces.every(path=db) == []


# ---------- a space changed by hand ----------


@pytest.mark.parametrize(
    ("fields", "line"),
    [
        ({"name": "Fitness"}, "You renamed Health to Fitness."),
        ({"name": "Fitness", "description": "Runs"}, "You renamed Health to Fitness."),
        ({"description": "Runs and the knee"}, "You changed what Health is about."),
        ({"name": "Health", "description": ""}, "You changed what Health is about."),
    ],
)
def test_an_edit_names_the_space_as_it_was_and_is(
    client, db, knowledge, model_server, fields, line
):
    thread_id = a_chat_with_a_turn(client, model_server)
    health = made(client, "Health", "Doctor visits")

    answer = act(client, health, action="edit", fields=fields, thread_id=thread_id)

    assert answer.status_code == 200
    assert answer.json() == {
        "changed": [{"kind": "space", "id": health}],
        "line": line,
    }
    space = spaces.get(key(health), path=db)
    assert space.name == fields.get("name", "Health")
    assert space.description == fields.get("description", "Doctor visits")
    [note] = hand_notes(db, thread_id)
    assert (note["action"], note["line"]) == ("edit", line)


@pytest.mark.parametrize(
    ("fields", "status", "word"),
    [
        (None, 422, "fields"),
        ({}, 422, "fields"),
        ({"title": "Fitness"}, 422, "fields"),
        ({"name": "Fitness", "notes": "x"}, 422, "fields"),
        ({"name": ""}, 422, "text"),
        ({"name": "x" * 61}, 422, "text"),
        ({"description": "y" * 501}, 422, "text"),
        ({"name": " Health ", "description": "Doctor visits"}, 422, "unchanged"),
        ({"name": "GARDEN"}, 409, "exists"),
    ],
)
def test_an_edit_refuses_what_it_can_not_take(
    client, db, knowledge, fields, status, word
):
    health = made(client, "Health", "Doctor visits")
    made(client, "Garden")
    body = {} if fields is None else {"fields": fields}

    refused = act(client, health, action="edit", **body)

    assert (refused.status_code, refused.json()) == (status, {"error": word})
    space = spaces.get(key(health), path=db)
    assert (space.name, space.description) == ("Health", "Doctor visits")


def test_an_edit_refuses_a_space_changed_meanwhile(client, db, knowledge, monkeypatch):
    health = made(client, "Health")
    real = spaces.edit

    def meanwhile(space, name, description, *, path):  # renamed elsewhere first
        real(space, "Wellbeing", "", path=path)
        return real(space, name, description, path=path)

    monkeypatch.setattr(spaces, "edit", meanwhile)

    refused = act(client, health, action="edit", fields={"name": "Fitness"})

    assert (refused.status_code, refused.json()) == (409, {"error": "changed"})
    assert spaces.get(key(health), path=db).name == "Wellbeing"


def test_archive_and_bring_back(client, db, knowledge, model_server):
    thread_id = a_chat_with_a_turn(client, model_server)
    health = made(client, "Health")

    archived = act(client, health, action="archive", thread_id=thread_id)
    again = act(client, health, action="archive", thread_id=thread_id)
    back = act(client, health, action="restore", thread_id=thread_id)
    active = act(client, health, action="restore", thread_id=thread_id)

    assert archived.json()["line"] == "You archived Health."
    assert back.json()["line"] == "You brought Health back."
    for refused in (again, active):
        assert (refused.status_code, refused.json()) == (409, {"error": "changed"})
    assert [n["line"] for n in hand_notes(db, thread_id)] == [
        "You archived Health.",
        "You brought Health back.",
    ]
    assert spaces.get(key(health), path=db).state == "active"


def test_delete_takes_the_space_and_its_links_and_leaves_the_things(
    client, db, knowledge, model_server
):
    thread_id = a_chat_with_a_turn(client, model_server)
    health = made(client, "Health", "Doctor visits")
    garden = made(client, "Garden")
    mid = memory(db, "The user's knee hurts after 3 km")
    for space in (health, garden):
        assert (
            act(client, f"memory-{mid}", action="file", text=space).status_code == 200
        )

    answer = act(client, health, action="delete", thread_id=thread_id)

    assert answer.status_code == 200
    assert answer.json() == {
        "changed": [{"kind": "space", "id": health}],
        "line": "You deleted the space Health.",
    }
    assert spaces.get(key(health), path=db) is None
    assert filed(db) == [(key(garden), "memory", str(mid), "person")]
    assert [r.id for r in memory_store.list_memories(path=db)] == [mid]
    gone = act(client, health, action="delete")
    assert (gone.status_code, gone.json()) == (404, {"error": "not_found"})


def test_a_space_takes_no_memory_change_and_a_thing_no_space_change(
    client, db, knowledge
):
    health = made(client, "Health")
    mid = memory(db, "A fact")
    for action in ("correct", "erase", "file", "unfile"):
        refused = act(client, health, action=action, text=health)
        assert (refused.status_code, refused.json()) == (422, {"error": "action"})
    for action in ("edit", "archive", "restore", "delete"):
        refused = act(client, f"memory-{mid}", action=action, fields={"name": "X"})
        assert (refused.status_code, refused.json()) == (422, {"error": "action"})
    assert spaces.get(key(health), path=db).name == "Health"
    assert len(memory_store.list_memories(path=db)) == 1


# ---------- a thing filed by hand ----------


def test_filing_and_taking_out_name_the_thing_and_the_space(
    client, db, knowledge, model_server
):
    thread_id = a_chat_with_a_turn(client, model_server)
    health = made(client, "Health")
    mid = memory(db, "The user's PIN is 4321")
    pid = person(db, "Dr. Okoye")
    doc = file(db, "10K plan.pdf")
    lines = []
    for thing, added, taken in (
        (
            f"memory-{mid}",
            "You added a memory to Health.",
            "You took a memory out of Health.",
        ),
        (
            f"person-{pid}",
            "You added Dr. Okoye to Health.",
            "You took Dr. Okoye out of Health.",
        ),
        (
            f"file-{doc}",
            "You added a file to Health.",
            "You took a file out of Health.",
        ),
    ):
        kind = thing.partition("-")[0]
        answer = act(client, thing, action="file", text=health, thread_id=thread_id)
        assert answer.status_code == 200
        assert answer.json() == {
            "changed": [{"kind": kind, "id": thing}, {"kind": "space", "id": health}],
            "line": added,
        }
        out = act(client, thing, action="unfile", text=health, thread_id=thread_id)
        assert out.json()["line"] == taken
        lines += [added, taken]

    notes = hand_notes(db, thread_id)
    assert [n["line"] for n in notes] == lines
    assert notes[0]["refs"] == [
        {"kind": "memory", "id": f"memory-{mid}"},
        {"kind": "space", "id": health},
    ]
    # a memory's words are never in a line
    assert "4321" not in json.dumps(notes)
    assert filed(db) == []


def test_filing_by_hand_is_filed_by_the_person(client, db, knowledge):
    health = made(client, "Health")
    mid = memory(db, "A fact")
    assert act(client, f"memory-{mid}", action="file", text=health).status_code == 200
    assert filed(db) == [(key(health), "memory", str(mid), "person")]


@pytest.mark.parametrize("named", [None, "", "health", "space-x", "memory-1", 7])
def test_a_filing_must_name_a_space(client, db, knowledge, named):
    made(client, "Health")
    mid = memory(db, "A fact")
    body = {} if named is None else {"text": named}

    refused = act(client, f"memory-{mid}", action="file", **body)

    assert (refused.status_code, refused.json()) == (422, {"error": "text"})
    assert filed(db) == []


def test_a_filing_is_refused_when_the_space_is_not_as_read(client, db, knowledge):
    health = made(client, "Health")
    old = made(client, "Old flat")
    mid = memory(db, "A fact")
    assert act(client, old, action="archive").status_code == 200
    assert act(client, f"memory-{mid}", action="file", text=health).status_code == 200

    for action, space in (
        ("file", old),  # archived: no new filing until it is brought back
        ("file", health),  # in it already
        ("file", "space-999"),  # gone
        ("unfile", old),  # not in it
    ):
        refused = act(client, f"memory-{mid}", action=action, text=space)
        assert (refused.status_code, refused.json()) == (409, {"error": "changed"})
    gone = act(client, "memory-999", action="file", text=health)
    assert (gone.status_code, gone.json()) == (404, {"error": "not_found"})
    assert filed(db) == [(key(health), "memory", str(mid), "person")]
    # taken out of an archived space, all the same
    assert act(client, old, action="restore").status_code == 200
    assert act(client, f"memory-{mid}", action="file", text=old).status_code == 200
    assert act(client, old, action="archive").status_code == 200
    assert act(client, f"memory-{mid}", action="unfile", text=old).status_code == 200


def test_a_filing_waits_while_a_question_names_the_thing(
    client, db, knowledge, model_server, asking_about_a_memory
):
    from fake_model_server import final, tool_call
    from test_api_app import new_thread, whole_turn

    health = made(client, "Health")
    assert memory(db, "A fact") == 1
    thread_id = new_thread(client)
    model_server.script(final(tool_calls=[tool_call("forget_it", {})]))
    whole_turn(client, thread_id, "forget it")

    held = act(client, "memory-1", action="file", text=health, thread_id=thread_id)

    assert (held.status_code, held.json()) == (409, {"error": "waiting"})
    assert filed(db) == []


def test_a_change_of_a_space_is_refused_while_away_or_busy(
    client, db, knowledge, model_server, monkeypatch
):
    thread_id = a_chat_with_a_turn(client, model_server)
    health = made(client, "Health")
    mid = memory(db, "A fact")
    with monkeypatch.context() as m:
        m.setattr(Keeper, "away", lambda self: {"job_id": "j", "kind": "video"})
        away = act(client, health, action="archive", thread_id=thread_id)
    with monkeypatch.context() as m:
        m.setattr(runs.Runs, "running", lambda self, chat: chat == thread_id)
        busy = act(
            client, f"memory-{mid}", action="file", text=health, thread_id=thread_id
        )

    assert (away.status_code, away.json()) == (409, {"error": "away"})
    assert (busy.status_code, busy.json()) == (409, {"error": "busy"})
    assert spaces.get(key(health), path=db).state == "active"
    assert filed(db) == []


# ---------- several things added to a space at once ----------


def test_several_things_added_to_a_space_have_one_line(
    client, db, knowledge, model_server
):
    thread_id = a_chat_with_a_turn(client, model_server)
    health = made(client, "Health")
    mid = memory(db, "The user's PIN is 4321")
    pid = person(db, "Dr. Okoye")
    doc = file(db, "10K plan.pdf")
    assert act(client, f"person-{pid}", action="file", text=health).status_code == 200
    things = [f"memory-{mid}", f"person-{pid}", f"file-{doc}"]

    answer = act(client, health, action="add", items=things, thread_id=thread_id)

    # the one in it already is passed over
    assert answer.status_code == 200
    assert answer.json() == {
        "changed": [
            {"kind": "space", "id": health},
            {"kind": "memory", "id": f"memory-{mid}"},
            {"kind": "file", "id": f"file-{doc}"},
        ],
        "line": "You added 2 things to Health.",
    }
    assert filed(db) == [
        (key(health), "person", str(pid), "person"),
        (key(health), "memory", str(mid), "person"),
        (key(health), "file", doc, "person"),
    ]
    [note] = hand_notes(db, thread_id)
    assert (note["action"], note["line"]) == ("add", "You added 2 things to Health.")
    assert "4321" not in json.dumps(note)


def test_one_thing_added_to_a_space_is_told_as_its_filing(
    client, db, knowledge, model_server
):
    thread_id = a_chat_with_a_turn(client, model_server)
    health = made(client, "Health")
    pid = person(db, "Dr. Okoye")
    mid = memory(db, "A fact")
    assert act(client, f"memory-{mid}", action="file", text=health).status_code == 200

    answer = act(
        client,
        health,
        action="add",
        items=[f"memory-{mid}", f"person-{pid}"],
        thread_id=thread_id,
    )

    assert answer.json() == {
        "changed": [
            {"kind": "person", "id": f"person-{pid}"},
            {"kind": "space", "id": health},
        ],
        "line": "You added Dr. Okoye to Health.",
    }
    [note] = hand_notes(db, thread_id)
    assert note["action"] == "file"


def test_adding_to_a_space_is_refused_whole(client, db, knowledge):
    health = made(client, "Health")
    old = made(client, "Old flat")
    assert act(client, old, action="archive").status_code == 200
    mid = memory(db, "A fact")
    pid = person(db, "Dr. Okoye")
    thing = f"memory-{mid}"

    for target, body, status, word in (
        (health, {}, 422, "items"),
        (health, {"items": []}, 422, "items"),
        (health, {"items": thing}, 422, "items"),
        (health, {"items": [mid]}, 422, "items"),
        (health, {"items": [thing] * 51}, 422, "items"),
        (health, {"items": [thing, "memory-999"]}, 404, "not_found"),
        (health, {"items": [thing, f"memory-0{mid}"]}, 404, "not_found"),
        (health, {"items": [thing, old]}, 404, "not_found"),  # a space is no thing
        (old, {"items": [thing]}, 409, "changed"),  # archived
        ("space-999", {"items": [thing]}, 404, "not_found"),
        (thing, {"items": [f"person-{pid}"]}, 422, "action"),  # a memory takes none
    ):
        refused = act(client, target, action="add", **body)
        assert (refused.status_code, refused.json()) == (status, {"error": word}), body
    assert filed(db) == []
    assert act(client, health, action="add", items=[thing]).status_code == 200
    unchanged = act(client, health, action="add", items=[thing])
    assert (unchanged.status_code, unchanged.json()) == (409, {"error": "unchanged"})
    assert filed(db) == [(key(health), "memory", str(mid), "person")]
    # an archived space takes none, and says so in its actions
    assert "add" not in knowledge.open(old)["actions"]


def test_adding_waits_while_a_question_names_one_of_the_things(
    client, db, knowledge, model_server, asking_about_a_memory
):
    from test_api_app import new_thread, whole_turn

    health = made(client, "Health")
    assert memory(db, "A fact") == 1
    pid = person(db, "Dr. Okoye")
    thread_id = new_thread(client)
    model_server.script(final(tool_calls=[tool_call("forget_it", {})]))
    whole_turn(client, thread_id, "forget it")

    held = act(client, health, action="add", items=[f"person-{pid}", "memory-1"])

    assert (held.status_code, held.json()) == (409, {"error": "waiting"})
    assert filed(db) == []


# ---------- the spaces a thing is in, set at once ----------


def test_a_things_spaces_are_set_at_once(client, db, knowledge, model_server):
    thread_id = a_chat_with_a_turn(client, model_server)
    health = made(client, "Health")
    moving = made(client, "Moving house")
    garden = made(client, "Garden")
    mid = memory(db, "The user's PIN is 4321")
    pid = person(db, "Dr. Okoye")
    doc = file(db, "10K plan.pdf")
    thing = {"kind": "memory", "id": f"memory-{mid}"}

    def placed(item, into, before=()):
        answer = act(
            client,
            item,
            action="spaces",
            items=into,
            before=before,
            thread_id=thread_id,
        )
        assert answer.status_code == 200, answer.json()
        return answer.json()

    # one filing alone, then one taking out alone: told as that one
    assert placed(f"memory-{mid}", [health]) == {
        "changed": [thing, {"kind": "space", "id": health}],
        "line": "You added a memory to Health.",
    }
    assert placed(f"memory-{mid}", [], [health]) == {
        "changed": [thing, {"kind": "space", "id": health}],
        "line": "You took a memory out of Health.",
    }
    assert placed(f"memory-{mid}", [moving, garden]) == {
        "changed": [
            thing,
            {"kind": "space", "id": moving},
            {"kind": "space", "id": garden},
        ],
        "line": "You changed which spaces a memory is in.",
    }
    # into Health, out of Moving house
    assert placed(f"memory-{mid}", [health, garden], [garden, moving])["changed"] == [
        thing,
        {"kind": "space", "id": health},
        {"kind": "space", "id": moving},
    ]
    assert placed(f"person-{pid}", [health, moving])["line"] == (
        "You changed which spaces Dr. Okoye is in."
    )
    assert placed(f"file-{doc}", [health, garden])["line"] == (
        "You changed which spaces a file is in."
    )
    assert sorted(filed(db)) == sorted(
        [
            (key(health), "memory", str(mid), "person"),
            (key(garden), "memory", str(mid), "person"),
            (key(health), "person", str(pid), "person"),
            (key(moving), "person", str(pid), "person"),
            (key(health), "file", doc, "person"),
            (key(garden), "file", doc, "person"),
        ]
    )
    notes = hand_notes(db, thread_id)
    assert [n["action"] for n in notes] == ["file", "unfile", *["spaces"] * 4]
    assert "4321" not in json.dumps(notes)


def test_a_stale_spaces_choice_cannot_undo_another_windows_changes(
    client, db, knowledge, model_server
):
    thread = a_chat_with_a_turn(client, model_server)
    health = made(client, "Health")
    moving = made(client, "Moving house")
    mid = memory(db, "A fact")
    item = f"memory-{mid}"

    def save(before, items):
        return act(
            client, item, action="spaces", before=before, items=items, thread_id=thread
        )

    assert save([], [health]).status_code == 200
    # The second window began with no spaces. Its stale choice omits Health.
    stale = save([], [moving])
    assert (stale.status_code, stale.json()) == (409, {"error": "changed"})
    assert filed(db) == [(key(health), "memory", str(mid), "person")]
    assert len(hand_notes(db, thread)) == 1

    # A fresh choice succeeds. A later stale choice cannot put a removed link back.
    assert save([health], [health, moving]).status_code == 200
    assert save([health, moving], [moving]).status_code == 200
    stale = save([health, moving], [health])
    assert (stale.status_code, stale.json()) == (409, {"error": "changed"})
    assert filed(db) == [(key(moving), "memory", str(mid), "person")]
    assert len(hand_notes(db, thread)) == 3


def test_a_things_spaces_are_refused_whole(client, db, knowledge):
    health = made(client, "Health")
    old = made(client, "Old flat")
    mid = memory(db, "A fact")
    thing = f"memory-{mid}"
    assert act(client, thing, action="file", text=old).status_code == 200
    assert act(client, old, action="archive").status_code == 200
    held = [(key(old), "memory", str(mid), "person")]
    garden = made(client, "Garden")
    assert act(client, garden, action="archive").status_code == 200

    for target, body, status, word in (
        (thing, {}, 422, "items"),
        (thing, {"items": health}, 422, "items"),
        (thing, {"items": [thing]}, 422, "items"),
        (thing, {"items": ["space-x"]}, 422, "items"),
        (thing, {"items": [health]}, 422, "before"),  # old page without an original set
        (thing, {"items": [health], "before": old}, 422, "before"),
        (thing, {"items": [health], "before": [thing]}, 422, "before"),
        (thing, {"items": [health], "before": [1]}, 422, "before"),
        (thing, {"items": [health], "before": [old] * 51}, 422, "before"),
        (
            thing,
            {"items": [old, health, garden], "before": [old]},
            409,
            "changed",
        ),  # Garden archived
        (thing, {"items": [old, "space-999"], "before": [old]}, 409, "changed"),  # gone
        (thing, {"items": [old], "before": [old]}, 409, "unchanged"),
        ("memory-999", {"items": []}, 404, "not_found"),
        (health, {"items": []}, 422, "action"),  # a space takes none
    ):
        refused = act(client, target, action="spaces", **body)
        assert (refused.status_code, refused.json()) == (status, {"error": word}), body
        assert filed(db) == held
    # an archived space it is in stays when named, and is left when not
    assert (
        act(
            client, thing, action="spaces", items=[old, health], before=[old]
        ).status_code
        == 200
    )
    assert (
        act(
            client, thing, action="spaces", items=[health], before=[old, health]
        ).status_code
        == 200
    )
    assert filed(db) == [(key(health), "memory", str(mid), "person")]


# ---------- what the model reads ----------


def seen(what, rows=(), opened=None):
    return snapshot.Snapshot(
        "s_1", "screen", None, "knowledge", what, tuple(rows), opened
    )


def test_the_spaces_tab_and_a_space_read_to_the_model_as_the_page_shows_them(
    client, db, knowledge
):
    health = made(client, "Health", "Doctor visits and running")
    mid = memory(db, "The user's knee hurts after 3 km")
    assert act(client, f"memory-{mid}", action="file", text=health).status_code == 200
    ref = Ref("space", health)
    tab = app_view.What("spaces", None, "spaces")

    listed = snapshot.render(seen(tab, [(ref, 1)]))
    opened = snapshot.render(seen(tab, [(ref, 1)], ref))

    assert listed.text == (
        "Knowledge is open on the screen, on its Spaces tab. A space holds what "
        "belongs to one area of the user's life. The user is looking at this list "
        "(1 space):\n"
        "1. space | Health | 1 thing · Doctor visits and running\n"
        "The user can see this list: if they asked you to read it out, say all of it "
        "from here; else do not."
    )
    assert listed.outside_text == ()
    assert opened.text.endswith(
        "This space is open on the screen. The user is reading it. Its full text:\n"
        "space | Health\n"
        "What it's for:\n"
        "- Doctor visits and running\n"
        "In this space:\n"
        "- The user's knee hurts after 3 km | From a chat that was deleted\n"
        "The user can see this item. Answer questions about it from this text."
    )
    assert "untrusted_content" not in opened.text
    with sqlite3.connect(db) as con:
        con.execute("DELETE FROM spaces")
    assert snapshot.render(seen(tab)).text == (
        "Knowledge is open on the screen. Its list (spaces) is empty."
    )


def test_screen_moves_to_the_spaces_tab_and_opens_a_space_by_its_number(
    client, db, knowledge, monkeypatch
):
    health = made(client, "Health")
    monkeypatch.setattr(
        snapshot,
        "seen",
        lambda: seen(app_view.What("all", None, "all"), (), None),
    )

    moved = screen.move("tab", tab="my spaces")

    assert moved == (
        "Knowledge is now open on the screen, showing 1 space (spaces). The user can "
        "see them. If they asked you to read them out, say all of them from here; else "
        "do not."
    )
    assert moved.data["answer"] == "You have one Space."
    shown = moved.data["shown"]
    assert shown["what"] == app_view.What("spaces", None, "spaces")
    assert shown["rows"] == [(Ref("space", health), 1)]
    monkeypatch.setattr(
        snapshot,
        "seen",
        lambda: seen(shown["what"], shown["rows"], None),
    )
    opened = screen.move("open", number=1)
    assert opened == "Space 1 is open on the screen."
    assert opened.data["shown"]["open"] == Ref("space", health)


def test_a_screen_naming_a_space_is_taken(client, db, knowledge):
    health = made(client, "Health")
    message = {
        "app": "knowledge",
        "what": {"tab": "spaces"},
        "rows": [{"ref": {"kind": "space", "id": health}, "pos": 1}],
        "open": {"kind": "space", "id": health},
    }
    got = snapshot.from_screen("t", message, db_path=db)
    assert got is not None
    assert got.what == app_view.What("spaces", None, "spaces")
    assert got.open == Ref("space", health)


# ---------- open_space: a space opened by its name, when the person asks ----------


def asked_to_open(**args):
    return final(tool_calls=[tool_call("open_space", args)])


@pytest.mark.parametrize(
    "said", ["Health", "health", "my health space", " the HEALTH "]
)
def test_open_space_opens_the_space_a_person_names(client, db, knowledge, said):
    made(client, "Moving house")
    health = made(client, "Health", "Doctor visits and running")

    opened = space_tool.open_named(said)

    assert opened == "The space Health is open on the screen."
    assert not opened.failed
    shown = opened.data["shown"]
    assert shown["app"] == "knowledge"
    assert shown["what"] == app_view.What("spaces", None, "spaces")
    assert shown["open"] == Ref("space", health)
    # beside the list of the spaces, in its order: the most recently changed first
    first, pos = shown["rows"][0]
    assert (first.id, pos) == (health, 1)
    assert len(shown["rows"]) == 2
    assert "answer" not in opened.data  # the model answers from the space's text


def test_open_space_with_no_name_shows_the_list_of_the_spaces(client, db, knowledge):
    health = made(client, "Health")

    for name in (None, "", "  "):
        listed = space_tool.open_named(name)
        assert listed == (
            "Knowledge is now open on the screen, showing 1 space (spaces). The user "
            "can see them. If they asked you to read them out, say all of them from "
            "here; else do not."
        )
        assert listed.data["shown"]["rows"] == [(Ref("space", health), 1)]
        assert listed.data["shown"]["open"] is None


def test_open_space_names_the_spaces_when_the_name_fits_none(client, db, knowledge):
    none = space_tool.open_named("Health")
    assert none.failed
    assert none == (
        "The user has no spaces yet. They make one in Knowledge, on its Spaces tab."
    )
    assert none.data is None

    made(client, "Health")
    made(client, "Moving house")
    unknown = space_tool.open_named("money")

    assert unknown.failed
    assert unknown == (
        'The user has no space called "money". Their spaces: Moving house, Health.'
    )


def test_open_space_takes_a_word_of_the_name_and_asks_when_two_fit(
    client, db, knowledge
):
    made(client, "Work projects")
    house = made(client, "Moving house")
    made(client, "Side projects")

    assert space_tool.open_named("house").data["shown"]["open"] == Ref("space", house)
    several = space_tool.open_named("my projects")
    assert several.failed
    assert several == (
        '"my projects" fits more than one space: Side projects, Work projects. '
        "Ask which one."
    )


def test_open_space_opens_an_archived_space_only_when_no_active_one_fits(
    client, db, knowledge
):
    old = made(client, "Health 2025")
    assert act(client, old, action="archive").status_code == 200

    assert space_tool.open_named("health").data["shown"]["open"] == Ref("space", old)

    health = made(client, "Health")
    assert space_tool.open_named("health").data["shown"]["open"] == Ref("space", health)


def test_asked_what_is_in_a_space_the_model_reads_it_and_the_page_shows_it(
    db, knowledge, model_server
):
    # the stores straight, with no app: its tests' set-up runs no real tool
    kept = spaces.make("Health", "Doctor visits and running", path=db)
    health = f"space-{kept.id}"
    mid = memory(db, "The user's knee hurts after 3 km")
    spaces.file(kept.id, "memory", str(mid), by="person", path=db)
    model_server.script(
        asked_to_open(name="health"),
        reply("It holds one memory: your knee hurts after 3 km."),
    )

    events = turn(db, "what's in my health space?")

    [show] = [e.data for e in events if e.kind == "show"]
    assert show["app"] == "knowledge"
    # the page is sent the space opened, as a click on its row opens it
    assert show["open"]["ref"] == {"kind": "space", "id": health}
    assert show["open"]["title"] == "Health"
    assert show["what"] == {"tab": "spaces", "q": None, "label": "spaces"}
    # the model's own answer ends the turn: code writes no line over it
    answer = "".join(e.text for e in events if e.kind == "delta")
    assert answer == "It holds one memory: your knee hurts after 3 km."
    # its second request holds the space as the screen shows it
    read = json.dumps(model_server.chats[1].json["messages"])
    assert "The space Health is open on the screen." in read
    assert "space | Health" in read
    assert "The user's knee hurts after 3 km" in read


def test_open_space_never_asks_and_is_beside_the_searches():
    tool = registry.get("open_space")
    assert tool is space_tool.open_space
    assert tool.asks is False and tool.outside_text is False
    names = [tool.name for tool in registry.TOOLS]
    assert names[:3] == ["search_knowledge", "deep_search", "open_space"]
