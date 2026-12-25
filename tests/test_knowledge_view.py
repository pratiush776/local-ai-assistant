"""Knowledge, the island's app of what Splash keeps (`assistant.knowledge_view`): its
memories, people and files, newest first, in batches, all on one tab and each kind on its
own; the search, of every kind whatever the tab but Spaces (`tests/test_spaces.py`);
each row's line;
an item opened as sections and blocks; a memory erased or corrected by hand through the
real app, with its quiet line naming no text; and what the model reads of it: its
words, a screen naming it read in full, a file's text fenced.

Every store is on the test's own database (`db`), the people's tables too
(`tools.store.DB_PATH`); the embedder is a fake that counts its calls; the model is
scripted. No model server, no network.
"""

import json
import sqlite3
import threading
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import numpy as np
import pytest
import test_api_app
from fake_model_server import final, reply, tool_call, untimed
from test_api_app import new_thread, read_thread, whole_turn
from test_snapshot import reminders, rows

from assistant import app_view, apps, knowledge_view
from assistant.agent import security, snapshot
from assistant.api import app as api
from assistant.app_view import Ref
from assistant.conversations import record
from assistant.conversations import store as conversations
from assistant.ingest import blobs, documents, queue
from assistant.memory import store as memory_store
from assistant.people import store as people
from assistant.spaces import store as spaces
from assistant.tools import mail, registry, store
from assistant.tools.tool import Card, Row, Tool

db = test_api_app.db
start = test_api_app.start
ran = test_api_app.ran
names = test_api_app.names
client = test_api_app.client

DAY = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
SOURCE = "test-knowledge"


@pytest.fixture
def embedded(monkeypatch):
    """The texts the fake embedder was asked to embed, in order."""
    seen: list[str] = []

    def embed(texts, prefix, **_):
        seen.extend(texts)
        return np.ones((len(texts), 4), dtype="float32")

    monkeypatch.setattr(memory_store, "embed", embed)
    return seen


@pytest.fixture
def knowledge(db, monkeypatch, embedded):
    """Knowledge's provider on the test's database, the people's tables there too."""
    monkeypatch.setattr(store, "DB_PATH", db)
    monkeypatch.setattr(store, "_db_ready", False)
    store.init_db()
    provider = knowledge_view.Knowledge(db)
    monkeypatch.setitem(apps.PROVIDERS, "knowledge", provider)
    return provider


def at(days: float) -> datetime:
    return DAY + timedelta(days=days)


def memory(db, text, days=0.0, source="thread:none", points_to=None) -> int:
    return memory_store.add_entry(
        text,
        observed_at=at(days),
        source_trace_id=source,
        points_to=points_to,
        path=db,
    )


def person(db, name, days=0.0, labels=()) -> int:
    pid = people.create_person(name, labels=labels)
    with sqlite3.connect(db) as conn:
        conn.execute(
            "UPDATE person SET updated = ? WHERE id = ?", (at(days).isoformat(), pid)
        )
    return pid


def file(db, name, days=0.0, title="") -> str:
    doc, _ = documents.get_or_create(f"blob-{name}", name, db_path=db)
    with sqlite3.connect(db) as conn:
        conn.execute(
            "UPDATE documents SET created_at = ?, title = ? WHERE doc_id = ?",
            (at(days).isoformat(), title, doc.doc_id),
        )
    return doc.doc_id


def chat(db, title) -> str:
    return conversations.create_thread(title=title, db_path=db)


def listed(provider, tab=None, q=None, cursor=None):
    return provider.list(tab, q, cursor)


def ids(batch) -> list[str]:
    return [item.ref.id for item in batch.items]


# ---------- the list ----------


def test_the_list_mixes_the_kinds_newest_first_in_batches(db, knowledge):
    made = {}
    for n in range(10):
        made[f"memory-{memory(db, f'Fact {n}', n * 3)}"] = n * 3
        made[f"person-{person(db, f'Person {n}', n * 3 + 1)}"] = n * 3 + 1
        made[f"file-{file(db, f'f{n}.pdf', n * 3 + 2)}"] = n * 3 + 2
    # two ties on the moment of the newest person (day 28): kind, then id, decide
    tied_memories = [f"memory-{memory(db, f'Same moment {n}', 28)}" for n in range(2)]
    newest_person = next(id for id, day in made.items() if day == 28)

    first = listed(knowledge)
    assert first.what == "all"
    assert len(first.items) == knowledge_view.BATCH
    assert first.first == 1
    then = listed(knowledge, cursor=first.next)
    assert then.next is None
    assert then.first == 26
    got = ids(first) + ids(then)
    assert len(got) == 32 and len(set(got)) == 32
    assert got[0] == next(id for id, day in made.items() if day == 29)
    # the tie: the person before the memories, the memories newest id first
    assert got[1:4] == [newest_person, *reversed(tied_memories)]
    dates = [item.fields["date"] for item in first.items + then.items]
    assert dates == sorted(dates, reverse=True)
    assert [made.get(id, 28) for id in got] == sorted(made.values(), reverse=True)[
        :1
    ] + [28, 28, 28] + sorted(made.values(), reverse=True)[2:]
    assert listed(knowledge).items == first.items  # the same order every time

    row = first.items[0].fields
    assert set(row) == {"kind", "title", "line", "date", "progress"}
    # the row as the model reads it: its kind, title and line, as the page shows them
    assert first.items[0].line == " | ".join((row["kind"], row["title"], row["line"]))


def test_a_row_added_between_batches_shifts_nothing(db, knowledge, monkeypatch):
    monkeypatch.setattr(knowledge_view, "BATCH", 2)
    for n in range(4):
        memory(db, f"Fact {n}", n)
    first = listed(knowledge)
    memory(db, "Newest", 10)  # before the cursor's place: not in the next batch
    then = listed(knowledge, cursor=first.next)
    assert [i.fields["title"] for i in first.items + then.items] == [
        "Fact 3",
        "Fact 2",
        "Fact 1",
        "Fact 0",
    ]
    assert then.first == 3


def test_each_tab_holds_its_kind_newest_first(db, knowledge):
    made = []
    for n in range(3):
        made.append(f"memory-{memory(db, f'Fact {n}', n * 3)}")
        made.append(f"person-{person(db, f'Person {n}', n * 3 + 1)}")
        made.append(f"file-{file(db, f'f{n}.pdf', n * 3 + 2)}")
    newest_first = list(reversed(made))

    everything = listed(knowledge, tab="all")
    assert ids(everything) == newest_first == ids(listed(knowledge))
    for tab, kind in (("memories", "memory"), ("people", "person"), ("files", "file")):
        one = listed(knowledge, tab=tab)
        assert one.what == tab
        assert ids(one) == [id for id in newest_first if id.startswith(f"{kind}-")]
        assert {item.ref.kind for item in one.items} == {kind}
        assert {item.fields["kind"] for item in one.items} == {kind}
        assert (one.first, one.next) == (1, None)


def test_the_notes_about_the_person_are_memories_like_the_others(db, knowledge):
    note = f"memory-{memory(db, 'Moves into design', 1, source='owner:one')}"
    fact = f"memory-{memory(db, 'The design fair is in May', source='thread:a')}"
    for tab in (None, "all", "memories"):
        assert ids(listed(knowledge, tab=tab)) == [note, fact]
    assert ids(listed(knowledge, q="design")) == [note, fact]


def test_a_tab_has_its_own_batches_and_cursor(db, knowledge, monkeypatch):
    monkeypatch.setattr(knowledge_view, "BATCH", 2)
    for n in range(3):
        memory(db, f"Fact {n}", n * 2)
        person(db, f"Person {n}", n * 2 + 1)

    first = listed(knowledge, tab="memories")
    assert [i.fields["title"] for i in first.items] == ["Fact 2", "Fact 1"]
    assert first.first == 1 and first.next is not None
    then = listed(knowledge, tab="memories", cursor=first.next)
    assert [i.fields["title"] for i in then.items] == ["Fact 0"]
    assert (then.first, then.next) == (3, None)

    # one batch of its kind is the whole tab, however many items the others hold
    monkeypatch.setattr(knowledge_view, "BATCH", 3)
    assert listed(knowledge, tab="all").next is not None
    people_tab = listed(knowledge, tab="people")
    assert [i.fields["title"] for i in people_tab.items] == [
        "Person 2",
        "Person 1",
        "Person 0",
    ]
    assert people_tab.next is None


def test_search_reads_every_kind_whatever_the_tab(db, knowledge):
    mid = memory(db, "The user's bike is a blue Trek", 1)
    pid = person(db, "Trek Fan", 2)
    doc = file(db, "trek.pdf", 3)
    found = [f"file-{doc}", f"person-{pid}", f"memory-{mid}"]

    for tab in (None, *knowledge_view.TABS):
        if tab in knowledge_view.SEARCHED_TABS:
            continue  # the Spaces tab searches its spaces (`tests/test_spaces.py`)
        searched = listed(knowledge, tab=tab, q="trek")
        assert ids(searched) == found
        assert searched.what == 'items matching "trek"'


def test_a_tab_through_the_app(client, db, knowledge):
    mid = memory(db, "The user dislikes olives")
    person(db, "Dana", 1)

    on_tab = client.get("/v0/apps/knowledge/items", params={"tab": "memories"}).json()
    assert on_tab["what"] == "memories"
    assert [(r["ref"]["id"], r["pos"]) for r in on_tab["rows"]] == [
        (f"memory-{mid}", 1)
    ]
    for old in ("recent", "Memories", "memory"):
        refused = client.get("/v0/apps/knowledge/items", params={"tab": old})
        assert (refused.status_code, refused.json()) == (422, {"error": "tab"})


def test_the_list_refuses_another_tab_and_a_cursor_it_did_not_make(knowledge):
    for old in ("old", "recent"):
        with pytest.raises(app_view.BadRequest, match="tab"):
            listed(knowledge, tab=old)
    for bad in ("nope", json.dumps([1, "memory", "1", 2]), json.dumps(["", "", "", 0])):
        with pytest.raises(app_view.BadRequest, match="cursor"):
            listed(knowledge, cursor=bad)


def test_search_reads_memories_people_and_files(db, knowledge):
    memory(db, "The user's bike is a blue Trek", 1)
    memory(db, "The user dislikes olives", 2)
    pid = person(db, "Dana Whitfield", 3, labels=("my dentist",))
    people.add_handle(pid, "dana@clinic.example", confirmed=True)
    people.add_note(pid, "Works at the TREK clinic downtown")
    other = person(db, "Sam", 4)
    people.add_name(other, "Sammy")
    file(db, "insurance.pdf", 5, title="Home insurance policy for 2026")
    file(db, "taxes.pdf", 6)

    def found(q):
        return {item.fields["title"] for item in listed(knowledge, q=q).items}

    assert found("trek") == {"The user's bike is a blue Trek", "Dana Whitfield"}
    assert found("DENTIST") == {"Dana Whitfield"}  # a label
    assert found("clinic.example") == {"Dana Whitfield"}  # a handle
    assert found("sammy") == {"Sam"}  # an alias
    assert found("insurance") == {"insurance.pdf"}
    assert found("policy") == {"insurance.pdf"}  # the file's title
    assert found("nothing like it") == set()
    assert listed(knowledge, q="trek").what == 'items matching "trek"'


# ---------- each row's line ----------


def test_a_memory_says_where_it_came_from(db, knowledge):
    bank = chat(db, "Bank errands")
    untitled = chat(db, "")
    doc = file(db, "insurance.pdf")
    rows_by_title = {}
    for text, source in (
        ("From a kept chat", f"thread:{bank}"),
        ("From an untitled chat", f"thread:{untitled}"),
        ("From a deleted chat", "thread:gone"),
        ("From a file", f"doc:{doc}"),
        ("From a removed file", "doc:gone"),
        ("From something else", "turn-1234"),
    ):
        memory(db, text, source=source)
    for item in listed(knowledge).items:
        rows_by_title[item.fields["title"]] = item.fields["line"]

    assert rows_by_title["From a kept chat"] == "From the chat Bank errands"
    assert rows_by_title["From an untitled chat"] == "From a chat"
    assert rows_by_title["From a deleted chat"] == "From a chat that was deleted"
    assert rows_by_title["From a file"] == "From insurance.pdf"
    assert rows_by_title["From a removed file"] == "From a file that is no longer here"
    assert rows_by_title["From something else"] == "Saved Tuesday, December 1, 2026"


def test_a_chat_deleted_by_its_user_leaves_its_memory_saying_so(db, knowledge):
    gone = chat(db, "Old plans")
    memory(db, "The user plans a trip to Oslo", source=f"thread:{gone}")
    assert conversations.delete_chat(gone, discard=True, db_path=db) == "deleted"
    [item] = listed(knowledge).items
    assert item.fields["line"] == "From a chat that was deleted"


def test_a_person_shows_their_first_label_and_a_change_waiting(db, knowledge):
    dana = person(db, "Dana", 1, labels=("my dentist", "neighbour"))
    sam = person(db, "Sam", 2)
    lee = person(db, "Lee", 3)
    for pid, name in ((dana, "Dana"), (sam, "Sam")):
        people.record_proposal(
            source="thread:t1",
            evidence=f"{name} moved",
            kind="note",
            subject=name,
            person_id=pid,
            payload={"note": f"{name} moved to Leeds"},
        )
    lines = {
        item.fields["title"]: item.fields["line"] for item in listed(knowledge).items
    }
    assert lines == {
        "Dana": "My dentist, a change waits for your yes",
        "Sam": "A change waits for your yes",
        "Lee": "",
    }
    assert lee


def test_a_file_being_read_says_its_stage(db, knowledge):
    waiting = file(db, "waiting.pdf", 1)
    reading = file(db, "reading.pdf", 2)
    read = file(db, "read.pdf", 3)
    queue.enqueue(read, "/blob/read", "read.pdf", db_path=db)
    done = queue.claim_next(db_path=db)
    queue.mark_done(done.id, {"inserted": 4}, db_path=db)
    task = queue.enqueue(reading, "/blob/reading", "reading.pdf", db_path=db)
    queue.claim_next(db_path=db)
    queue.update_progress(task, "embedding", 3, 10, db_path=db)
    queue.enqueue(waiting, "/blob/waiting", "waiting.pdf", db_path=db)

    by_title = {item.fields["title"]: item.fields for item in listed(knowledge).items}

    assert by_title["waiting.pdf"]["line"] == "Waiting to be read, stage 1 of 4"
    assert by_title["waiting.pdf"]["progress"] == {"done": 0, "of": 0}
    assert by_title["reading.pdf"]["line"] == "Indexing it, stage 3 of 4"
    assert by_title["reading.pdf"]["progress"] == {"done": 3, "of": 10}
    assert by_title["read.pdf"]["line"] == "Added Friday, December 4, 2026"
    assert by_title["read.pdf"]["progress"] is None


# ---------- an item opened ----------


def test_a_memory_opened_shows_its_source_and_what_it_names(db, knowledge):
    bank = chat(db, "Bank errands")
    doc = file(db, "statement.pdf")
    dana = person(db, "Dana Whitfield", labels=("my sister",))
    people.add_name(dana, "Dee")
    person(db, "Ann")
    mid = memory(
        db,
        "Dee and the user share the bank statement",
        source=f"thread:{bank}",
        points_to={doc},
    )

    opened = knowledge.open(f"memory-{mid}")

    assert opened["ref"] == {"kind": "memory", "id": f"memory-{mid}"}
    assert opened["kind"] == "memory"
    assert opened["title"] == "Dee and the user share the bank statement"
    # the chat it came from has a day of its own: the page says no "Saved" day
    assert opened["subtitle"] is None
    assert opened["actions"] == ["correct", "erase", "file", "unfile", "spaces"]
    came, linked, spaces = opened["sections"]
    assert (came["heading"], came["count"]) == ("Came from", None)
    assert (linked["count"], spaces) == (
        2,
        {"heading": "Spaces", "blocks": [], "count": 0},
    )
    [block] = came["blocks"]
    assert block["type"] == "chat"
    assert block["thread_id"] == bank
    assert (block["title"], block["exists"]) == ("Bank errands", True)
    assert block["date"] is not None
    assert linked["heading"] == "Linked"
    [links] = linked["blocks"]
    assert links["type"] == "links"
    assert [(i["ref"], i["title"]) for i in links["items"]] == [
        ({"kind": "person", "id": f"person-{dana}"}, "Dana Whitfield"),
        ({"kind": "file", "id": f"file-{doc}"}, "statement.pdf"),
    ]
    assert links["items"][0]["line"] == "My sister"
    # as the model reads it: the page's words, a section's blocks as lines
    assert opened["text"] == (
        "memory | Dee and the user share the bank statement\n"
        "Saved Tuesday, December 1, 2026\n"
        "Came from:\n"
        "- From the chat Bank errands\n"
        "Linked:\n"
        "- Dana Whitfield | My sister\n"
        f"- statement.pdf | {links['items'][1]['line']}"
    )


def test_a_memory_from_a_deleted_chat_or_a_file_opened(db, knowledge):
    doc = file(db, "insurance.pdf")
    gone = memory(db, "The user plans a trip", source="thread:gone")
    filed = memory(db, "Home insurance policy", source=f"doc:{doc}")
    other = memory(db, "Something kept", source="turn-1")

    opened = knowledge.open(f"memory-{gone}")
    came, spaces = opened["sections"]
    # no dated row in Came from: the page says the day it was saved
    assert opened["subtitle"].startswith("Saved ")
    assert spaces == {"heading": "Spaces", "blocks": [], "count": 0}
    assert came["blocks"] == [
        {
            "type": "chat",
            "thread_id": "gone",
            "title": None,
            "date": None,
            "exists": False,
        }
    ]
    opened = knowledge.open(f"memory-{filed}")
    came, _ = opened["sections"]
    [links] = came["blocks"]
    assert links["items"][0]["ref"] == {"kind": "file", "id": f"file-{doc}"}
    # the file's row carries its day: the page says no "Saved" day
    assert opened["subtitle"] is None
    assert knowledge.open(f"memory-{other}")["sections"] == [
        {"heading": "Spaces", "blocks": [], "count": 0}
    ]


def test_a_person_opened_shows_how_to_reach_them_notes_memories_and_relations(
    db, knowledge
):
    dana = person(db, "Dana Whitfield", labels=("my dentist",))
    people.add_handle(dana, "dana@clinic.example", confirmed=True)
    people.add_handle(dana, "+1 555 0100", kind="phone")
    people.add_note(dana, "Works downtown")
    people.record_proposal(
        source="thread:t1",
        evidence="Dana moved",
        kind="note",
        subject="Dana",
        person_id=dana,
        payload={"note": "Moved to Leeds"},
    )
    mark = person(db, "Mark")
    people.add_relation(dana, mark, "manager")  # Mark is Dana's manager
    lily = person(db, "Lily")
    people.add_relation(lily, dana, "aunt")  # Dana is Lily's aunt
    mentioned = memory(db, "Dana Whitfield fixed the user's tooth")
    memory(db, "Danae is someone else")

    opened = knowledge.open(f"person-{dana}")

    assert (opened["title"], opened["subtitle"]) == ("Dana Whitfield", "my dentist")
    assert opened["actions"] == ["file", "unfile", "spaces"]
    reach, notes, memories, related, spaces = opened["sections"]
    assert [s["count"] for s in opened["sections"]] == [None, 2, 1, 2, 0]
    assert spaces == {"heading": "Spaces", "blocks": [], "count": 0}
    assert reach == {
        "heading": "How to reach them",
        "count": None,
        "blocks": [
            {
                "type": "lines",
                "rows": [
                    {
                        "label": "Email",
                        "value": "dana@clinic.example",
                        "state": "Confirmed",
                    },
                    {
                        "label": "Phone",
                        "value": "+1 555 0100",
                        "state": "Not confirmed",
                    },
                ],
            }
        ],
    }
    assert notes == {
        "heading": "Notes",
        "count": 2,
        "blocks": [
            {"type": "text", "text": "Works downtown"},
            {
                "type": "lines",
                "rows": [
                    {
                        "label": "New note",
                        "value": "Moved to Leeds",
                        "state": "Waiting for your yes",
                    }
                ],
            },
        ],
    }
    assert memories["heading"] == "Memories that mention them"
    [links] = memories["blocks"]
    assert [i["ref"]["id"] for i in links["items"]] == [f"memory-{mentioned}"]
    assert related["heading"] == "Related"
    [links] = related["blocks"]
    assert [(i["title"], i["line"]) for i in links["items"]] == [
        ("Mark", "Mark is Dana Whitfield's manager"),
        ("Lily", "Dana Whitfield is Lily's aunt"),
    ]
    assert links["items"][0]["ref"] == {"kind": "person", "id": f"person-{mark}"}


def test_a_file_opened_shows_its_state_and_the_memories_from_it(db, knowledge):
    doc = file(db, "insurance.pdf", 2)
    pointer = memory(db, "Home insurance policy", source=f"doc:{doc}")
    pointed = memory(db, "The policy renews in May", points_to={doc})
    memory(db, "Unrelated")

    opened = knowledge.open(f"file-{doc}")

    assert opened["title"] == "insurance.pdf"
    # read and ready: the page says only the day it was added
    assert opened["subtitle"] == "Added Thursday, December 3, 2026"
    # the model reads its state as before
    assert opened["text"].splitlines()[1] == "Added Thursday, December 3, 2026 · Ready"
    assert opened["actions"] == ["file", "unfile", "spaces"]
    from_it, spaces = opened["sections"]
    assert (from_it["heading"], from_it["count"]) == ("Memories from it", 2)
    assert spaces == {"heading": "Spaces", "blocks": [], "count": 0}
    [links] = from_it["blocks"]
    assert {i["ref"]["id"] for i in links["items"]} == {
        f"memory-{pointer}",
        f"memory-{pointed}",
    }
    queue.enqueue(doc, "/blob", "insurance.pdf", db_path=db)
    assert knowledge.open(f"file-{doc}")["subtitle"].endswith("· Being read")
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE documents SET status = 'pending_review'")
        conn.execute("UPDATE ingestion_tasks SET status = 'done'")
    assert knowledge.open(f"file-{doc}")["subtitle"].endswith("· Held for your review")


def test_an_item_not_there_or_named_another_way_is_not_found(db, knowledge):
    mid = memory(db, "A fact")
    for id in ("memory-999", f"memory-0{mid}", "person-1", "file-nope", "note-1", ""):
        with pytest.raises(app_view.NotFound):
            knowledge.open(id)
    assert set(knowledge.get([f"memory-{mid}", f"memory-0{mid}", "x"])) == {
        f"memory-{mid}"
    }


def test_a_memory_links_no_file_its_came_from_shows(db, knowledge):
    doc = file(db, "insurance.pdf")
    other = file(db, "receipt.pdf")
    mid = memory(
        db, "Home insurance policy", source=f"doc:{doc}", points_to={doc, other}
    )

    came, linked, _ = knowledge.open(f"memory-{mid}")["sections"]

    [came_links] = came["blocks"]
    assert [i["ref"]["id"] for i in came_links["items"]] == [f"file-{doc}"]
    [links] = linked["blocks"]
    assert ([i["ref"]["id"] for i in links["items"]], linked["count"]) == (
        [f"file-{other}"],
        1,
    )


# ---------- a file's text and its bytes, for the page ----------


LEASE = (
    "# Lease summary\n\n"
    "This is the lease for the flat on Alder Street.\n\n"
    "## Rent and payments\n\n"
    "Rent is due on the first of each month.\n\n"
    "## Keys\n\n"
    "Two keys, one fob.\n"
)


def kept_file(db, name, data: bytes) -> str:
    """A file whose bytes are in the (test's own) blob store."""
    key = blobs.store.put(data, ext="." + name.rpartition(".")[2])
    doc, _ = documents.get_or_create(key, name, db_path=db)
    return doc.doc_id


def test_a_files_text_is_read_again_from_its_bytes_in_reading_order(
    client, db, knowledge
):
    doc = kept_file(db, "lease.md", LEASE.encode())

    whole = client.get(f"/v0/apps/knowledge/items/file-{doc}/text")

    assert whole.status_code == 200
    text = whole.json()["text"]
    assert whole.json()["cut"] is False
    # every heading once, in the file's order, its paragraphs apart
    places = [
        text.index(part)
        for part in (
            "Lease summary",
            "This is the lease",
            "Rent and payments",
            "Rent is due",
            "Keys",
            "Two keys",
        )
    ]
    assert places == sorted(places)
    assert text.count("Lease summary") == 1
    assert "\n\n" in text


def test_a_files_text_is_cut_at_a_word(client, db, knowledge, monkeypatch):
    doc = kept_file(db, "notes.txt", b"anything")
    monkeypatch.setattr(
        knowledge_view, "read_text", lambda path: "Rent is due on the first day."
    )

    def text(limit):
        answer = client.get(
            f"/v0/apps/knowledge/items/file-{doc}/text", params={"limit": limit}
        )
        return answer.status_code, answer.json()

    assert text("14") == (200, {"text": "Rent is due on", "cut": True})
    assert text("12") == (200, {"text": "Rent is due", "cut": True})  # mid-word
    assert text("3") == (200, {"text": "Ren", "cut": True})  # one long word
    assert text("29") == (200, {"text": "Rent is due on the first day.", "cut": False})
    assert text("600") == (200, {"text": "Rent is due on the first day.", "cut": False})
    assert text("9999999") == (
        200,
        {"text": "Rent is due on the first day.", "cut": False},
    )
    for bad in ("0", "-1", "x", "1.5", "", "10000000", "00000001"):
        assert text(bad) == (422, {"error": "limit"}), bad


def test_a_files_whole_text_is_cut_at_its_most(client, db, knowledge, monkeypatch):
    doc = kept_file(db, "long.txt", b"anything")
    words = "word " * 50_000  # 250,000 characters
    monkeypatch.setattr(knowledge_view, "read_text", lambda path: words)

    whole = client.get(f"/v0/apps/knowledge/items/file-{doc}/text").json()

    assert whole["cut"] is True
    assert len(whole["text"]) <= api.MOST_FILE_TEXT
    assert whole["text"] == words[: api.MOST_FILE_TEXT].rstrip()
    first = client.get(
        f"/v0/apps/knowledge/items/file-{doc}/text", params={"limit": "600"}
    ).json()
    assert (len(first["text"]), first["cut"]) == (599, True)


def test_a_file_with_no_words_has_an_empty_text(client, db, knowledge, monkeypatch):
    for at, read in enumerate(("", "\n\n  \n")):
        doc = kept_file(db, f"scan{at}.pdf", b"an image alone, %d" % at)
        monkeypatch.setattr(knowledge_view, "read_text", lambda path, read=read: read)
        for params in ({}, {"limit": "600"}):
            answer = client.get(
                f"/v0/apps/knowledge/items/file-{doc}/text", params=params
            )
            assert (answer.status_code, answer.json()) == (
                200,
                {"text": "", "cut": False},
            )


def test_a_files_text_is_read_once_and_kept_for_its_version(db, knowledge, monkeypatch):
    doc = kept_file(db, "notes.txt", b"version one")
    read: list[Path] = []

    def reader(path):
        read.append(path)
        return path.read_text()

    monkeypatch.setattr(knowledge_view, "read_text", reader)

    assert knowledge.text(f"file-{doc}") == "version one"
    assert knowledge.text(f"file-{doc}") == "version one"
    assert len(read) == 1  # the second asking takes what was kept
    # a new version of the file is read again, and the old version's text goes
    second = blobs.store.put(b"version two", ext=".txt")
    documents.set_blob_key(doc, second, db_path=db)
    assert knowledge.text(f"file-{doc}") == "version two"
    assert len(read) == 2
    with closing(sqlite3.connect(db)) as con:
        kept = con.execute("SELECT blob_key, text FROM document_texts").fetchall()
    assert kept == [(second, "version two")]


def test_a_file_asked_for_twice_at_once_is_read_once(db, knowledge, monkeypatch):
    doc = kept_file(db, "notes.txt", b"read me")
    started, release = threading.Event(), threading.Event()
    read = []

    def slow(path):
        read.append(path)
        started.set()
        release.wait(5)
        return "read me"

    monkeypatch.setattr(knowledge_view, "read_text", slow)
    answers: list[str] = []
    first = threading.Thread(
        target=lambda: answers.append(knowledge.text(f"file-{doc}"))
    )
    second = threading.Thread(
        target=lambda: answers.append(knowledge.text(f"file-{doc}"))
    )
    first.start()
    assert started.wait(5)
    second.start()  # asks while the first reads
    release.set()
    first.join(5)
    second.join(5)

    assert answers == ["read me", "read me"]
    assert len(read) == 1


def test_a_files_kept_text_goes_with_the_file(db, knowledge, monkeypatch):
    doc = kept_file(db, "notes.txt", b"anything")
    monkeypatch.setattr(knowledge_view, "read_text", lambda path: "kept words")
    knowledge.text(f"file-{doc}")
    key = documents.get(doc, db_path=db).blob_key
    assert documents.kept_text(doc, key, db_path=db) == "kept words"

    assert documents.delete(doc, db_path=db)

    assert documents.kept_text(doc, key, db_path=db) is None
    # a text read while its file was deleted is not kept
    assert documents.keep_text(doc, key, "late words", db_path=db) is False
    with closing(sqlite3.connect(db)) as con:
        assert con.execute("SELECT COUNT(*) FROM document_texts").fetchone() == (0,)


def test_a_files_text_is_refused_for_no_file_or_one_not_read(
    client, db, knowledge, monkeypatch
):
    mid = memory(db, "A fact")
    doc = kept_file(db, "lease.md", LEASE.encode())
    gone = file(db, "gone.pdf")  # its bytes are not in the store

    def refused(item):
        answer = client.get(f"/v0/apps/knowledge/items/{item}/text")
        return answer.status_code, answer.json()

    for item in (f"memory-{mid}", "file-nope", f"file-0{doc}", "space-1"):
        assert refused(item) == (404, {"error": "not_found"}), item
    assert refused(f"file-{gone}") == (404, {"error": "not_found"})
    queue.enqueue(doc, "/blob", "lease.md", db_path=db)
    assert refused(f"file-{doc}") == (409, {"error": "being_read"})
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE ingestion_tasks SET status = 'failed'")
        conn.execute("UPDATE documents SET status = 'failed'")
    assert refused(f"file-{doc}") == (409, {"error": "not_read"})
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE ingestion_tasks SET status = 'done'")
        conn.execute("UPDATE documents SET status = 'ready'")

    def broken(path):
        raise RuntimeError("no reader")

    monkeypatch.setattr(knowledge_view, "read_text", broken)
    assert refused(f"file-{doc}") == (409, {"error": "not_read"})


def test_a_file_opened_holds_none_of_its_text(client, db, knowledge, monkeypatch):
    doc = kept_file(db, "lease.md", LEASE.encode())
    read = []
    monkeypatch.setattr(knowledge_view, "read_text", lambda path: read.append(path))

    opened = knowledge.open(f"file-{doc}")

    assert read == []  # the file is read again only when its text is asked for
    assert "Rent is due" not in json.dumps(opened)


@pytest.mark.parametrize(
    ("name", "header"),
    [
        (
            "lease.md",
            "attachment; filename=\"lease.md\"; filename*=UTF-8''lease.md",
        ),
        (
            'Mietvertrag "Ä".pdf',
            (
                'attachment; filename="Mietvertrag____.pdf"; '
                "filename*=UTF-8''Mietvertrag%20%22%C3%84%22.pdf"
            ),
        ),
        (  # no line break reaches the header
            "a\r\nb;.txt",
            "attachment; filename=\"a__b_.txt\"; filename*=UTF-8''a%0D%0Ab%3B.txt",
        ),
        (  # no folder
            "../../etc/c.txt",
            "attachment; filename=\"c.txt\"; filename*=UTF-8''c.txt",
        ),
    ],
)
def test_a_files_bytes_are_given_to_be_saved(client, db, knowledge, name, header):
    data = b"%PDF-1.4 <script>alert(1)</script>"
    doc = kept_file(db, name if "." in name else name + ".bin", data)

    answer = client.get(f"/v0/apps/knowledge/items/file-{doc}/original")

    assert answer.status_code == 200
    assert answer.content == data
    assert answer.headers["content-type"] == "application/octet-stream"
    assert answer.headers["x-content-type-options"] == "nosniff"
    assert answer.headers["content-disposition"] == header


def test_a_files_bytes_are_refused_for_no_file_or_bytes_gone(client, db, knowledge):
    mid = memory(db, "A fact")
    gone = file(db, "gone.pdf")
    for item in (f"memory-{mid}", "file-nope", f"file-{gone}"):
        answer = client.get(f"/v0/apps/knowledge/items/{item}/original")
        assert (answer.status_code, answer.json()) == (404, {"error": "not_found"})


@pytest.mark.parametrize(
    ("text", "names", "named"),
    [
        ("Lunch with Ann on Friday", ["Ann"], True),
        ("lunch with ANN", ["Ann"], True),  # any case
        ("Anna came by", ["Ann"], False),  # not inside another word
        ("Joanne came by", ["Ann"], False),
        ("Saw Dee today", ["Dana Whitfield", "Dee"], True),  # an alias
        ("Dana Whitfield's car", ["Dana Whitfield"], True),
        ("Dana came", ["Dana Whitfield"], False),  # the whole name
        ("Anything", ["", "  "], False),
    ],
)
def test_a_name_is_mentioned_only_as_a_whole_word(text, names, named):
    assert knowledge_view.mentions(text, names) is named


# ---------- the apps ----------


def test_the_apps_list_knowledge_last_with_its_kinds(client):
    listed_apps = client.get("/v0/apps").json()["apps"]

    assert [app["app"] for app in listed_apps] == [
        "mail",
        "reminders",
        "calendar",
        "clock",
        "knowledge",
    ]
    assert listed_apps[-1] == {
        "app": "knowledge",
        "title": "Knowledge",
        "kind": "memory",
        "kinds": ["memory", "person", "file", "space"],
        "search": True,
        "open": True,
        "actions": [
            "correct",
            "erase",
            "edit",
            "archive",
            "restore",
            "delete",
            "file",
            "unfile",
            "add",
            "spaces",
        ],
        "tabs": [
            {"id": "all", "label": "All"},
            {"id": "spaces", "label": "Spaces"},
            {"id": "memories", "label": "Memories"},
            {"id": "people", "label": "People"},
            {"id": "files", "label": "Files"},
        ],
    }
    # the others: Mail lists drafts too, Calendar lists the reminders beside its events
    assert [
        (app["title"], app["kind"], app["kinds"], app["search"], app["open"])
        for app in listed_apps[:4]
    ] == [
        ("Mail", "mail", ["mail", "draft"], True, True),
        ("Reminders", "reminder", ["reminder"], False, False),
        ("Calendar", "event", ["event", "reminder"], False, False),
        ("Clock", "reminder", ["reminder"], False, False),
    ]
    assert listed_apps[1]["actions"] == ["done", "undone", "edit", "delete"]


def test_the_items_and_an_item_through_the_app(client, db, knowledge):
    mid = memory(db, "The user dislikes olives")
    pid = person(db, "Dana", 1)

    first = client.get("/v0/apps/knowledge/items").json()
    assert first["what"] == "all"
    assert [(r["ref"]["id"], r["pos"], r["kind"]) for r in first["rows"]] == [
        (f"person-{pid}", 1, "person"),
        (f"memory-{mid}", 2, "memory"),
    ]
    searched = client.get("/v0/apps/knowledge/items", params={"q": "olives"}).json()
    assert [r["ref"]["id"] for r in searched["rows"]] == [f"memory-{mid}"]
    opened = client.get(f"/v0/apps/knowledge/items/memory-{mid}")
    assert opened.status_code == 200
    assert opened.json()["title"] == "The user dislikes olives"
    assert client.get("/v0/apps/knowledge/items/memory-999").status_code == 404


# ---------- a change by hand ----------


def a_chat_with_a_turn(client, model_server) -> str:
    thread_id = new_thread(client)
    model_server.script(reply("Hello."))
    whole_turn(client, thread_id, "hi")
    return thread_id


def act(client, item, **body):
    return client.post(f"/v0/apps/knowledge/items/{item}/act", json=body)


def hand_notes(db, thread_id) -> list[dict]:
    return [
        e.payload["data"]
        for e in record.entries(thread_id, db_path=db)
        if e.kind == "note" and e.payload["what"] == snapshot.HAND
    ]


def test_erase_removes_the_memory_and_its_line_names_no_text(
    client, db, knowledge, model_server
):
    thread_id = a_chat_with_a_turn(client, model_server)
    mid = memory(db, "The user's PIN is 4321")
    kept = memory(db, "The user dislikes olives")

    erased = act(client, f"memory-{mid}", action="erase", thread_id=thread_id)

    assert erased.status_code == 200
    assert erased.json() == {
        "changed": [{"kind": "memory", "id": f"memory-{mid}"}],
        "line": "You erased a memory.",
    }
    assert [r.id for r in memory_store.list_memories(path=db)] == [kept]
    [note] = hand_notes(db, thread_id)
    assert note == {
        "app": "knowledge",
        "action": "erase",
        "refs": [{"kind": "memory", "id": f"memory-{mid}"}],
        "line": "You erased a memory.",
    }
    assert "4321" not in json.dumps(read_thread(client, thread_id))
    gone = act(client, f"memory-{mid}", action="erase")
    assert (gone.status_code, gone.json()) == (404, {"error": "not_found"})


def test_erase_refuses_a_memory_changed_meanwhile(client, db, knowledge, monkeypatch):
    mid = memory(db, "The user lives in Leeds")
    real = memory_store.erase_memory

    def meanwhile(memory_id, *, expected, path):  # the harvest rewrites it first
        with sqlite3.connect(path) as conn:
            conn.execute(
                "UPDATE memories SET essence = 'The user lives in York', "
                "observed_at = ? WHERE id = ?",
                (datetime.now(UTC).isoformat(timespec="microseconds"), memory_id),
            )
        return real(memory_id, expected=expected, path=path)

    monkeypatch.setattr(memory_store, "erase_memory", meanwhile)

    refused = act(client, f"memory-{mid}", action="erase")

    assert (refused.status_code, refused.json()) == (409, {"error": "changed"})
    [left] = memory_store.list_memories(path=db)
    assert left.essence == "The user lives in York"


def test_a_person_or_a_file_takes_no_change(client, db, knowledge):
    pid = person(db, "Dana")
    doc = file(db, "insurance.pdf")
    for item in (f"person-{pid}", f"file-{doc}"):
        for action in ("erase", "correct"):
            refused = act(client, item, action=action, text="Something")
            assert (refused.status_code, refused.json()) == (422, {"error": "action"})
    assert people.get(pid) is not None
    assert documents.get(doc, db_path=db) is not None
    assert act(client, "memory-1", action="forget").json() == {"error": "action"}


@pytest.fixture
def asking_about_a_memory():
    """A tool that asks before it acts on the memory memory-1 (its card's ``refs``)."""

    def card(args):
        return Card(
            "other",
            "Forget this?",
            "Forget",
            (Row("Memory", "a fact"),),
            None,
            "Done.",
            "Not done.",
            "Not done.",
            refs=(Ref("memory", "memory-1"),),
        )

    registry.install(
        SOURCE,
        [
            Tool(
                "forget_it",
                "Forget a fact.",
                {"type": "object", "properties": {}, "required": []},
                lambda: "forgotten",
                card=card,
                source=SOURCE,
            )
        ],
    )
    yield
    registry.remove(SOURCE)


def test_a_change_waits_while_a_question_names_the_memory(
    client, db, knowledge, model_server, asking_about_a_memory
):
    assert memory(db, "A fact") == 1
    thread_id = new_thread(client)
    model_server.script(final(tool_calls=[tool_call("forget_it", {})]))
    whole_turn(client, thread_id, "forget it")

    held = act(client, "memory-1", action="erase", thread_id=thread_id)

    assert (held.status_code, held.json()) == (409, {"error": "waiting"})
    assert len(memory_store.list_memories(path=db)) == 1


def test_correct_puts_the_words_in_place_and_its_line_names_no_text(
    client, db, knowledge, model_server, embedded
):
    thread_id = a_chat_with_a_turn(client, model_server)
    mid = memory(db, "The user lives in Leeds")
    embedded.clear()

    corrected = act(
        client,
        f"memory-{mid}",
        action="correct",
        text="  The user lives in York  ",
        thread_id=thread_id,
    )

    assert corrected.status_code == 200
    assert corrected.json() == {
        "changed": [{"kind": "memory", "id": f"memory-{mid}"}],
        "line": "You corrected a memory.",
    }
    [now] = memory_store.list_memories(path=db)
    assert (now.id, now.essence) == (mid, "The user lives in York")
    assert embedded == ["The user lives in York"]  # one embedding of the new words
    [note] = hand_notes(db, thread_id)
    assert note["line"] == "You corrected a memory."
    assert "York" not in json.dumps(note) and "Leeds" not in json.dumps(note)


def test_correct_refuses_words_another_memory_says(client, db, knowledge, embedded):
    mid = memory(db, "The user lives in Leeds")
    memory(db, "The user lives in York")
    embedded.clear()

    refused = act(
        client, f"memory-{mid}", action="correct", text="The user lives in York"
    )

    assert (refused.status_code, refused.json()) == (409, {"error": "exists"})
    assert embedded == []  # refused before any model call
    assert {r.essence for r in memory_store.list_memories(path=db)} == {
        "The user lives in Leeds",
        "The user lives in York",
    }


def test_correct_refuses_a_collision_the_store_finds(
    client, db, knowledge, monkeypatch
):
    mid = memory(db, "The user lives in Leeds")
    real = memory_store.edit_memory

    def meanwhile(record, essence, *, path):  # another memory says it just now
        memory(db, essence, 5)
        return real(record, essence, path=path)

    monkeypatch.setattr(memory_store, "edit_memory", meanwhile)

    refused = act(
        client, f"memory-{mid}", action="correct", text="The user lives in York"
    )

    assert (refused.status_code, refused.json()) == (409, {"error": "exists"})


def test_correct_refuses_a_memory_changed_meanwhile(client, db, knowledge, monkeypatch):
    mid = memory(db, "The user lives in Leeds")
    real = memory_store.edit_memory

    def meanwhile(record, essence, *, path):  # the harvest rewrites it first
        with sqlite3.connect(path) as conn:
            conn.execute(
                "UPDATE memories SET essence = 'The user lives in Hull', "
                "observed_at = ? WHERE id = ?",
                (datetime.now(UTC).isoformat(timespec="microseconds"), record.id),
            )
        return real(record, essence, path=path)

    monkeypatch.setattr(memory_store, "edit_memory", meanwhile)

    refused = act(
        client, f"memory-{mid}", action="correct", text="The user lives in York"
    )

    assert (refused.status_code, refused.json()) == (409, {"error": "changed"})
    [left] = memory_store.list_memories(path=db)
    assert left.essence == "The user lives in Hull"


@pytest.mark.parametrize(
    ("body", "word"),
    [
        ({}, "text"),
        ({"text": ""}, "text"),
        ({"text": "   "}, "text"),
        ({"text": "x" * 2001}, "text"),
        ({"text": 7}, "text"),
        ({"text": " The user lives in Leeds "}, "unchanged"),
    ],
)
def test_correct_refuses_words_it_can_not_take(
    client, db, knowledge, embedded, body, word
):
    mid = memory(db, "The user lives in Leeds")
    embedded.clear()

    refused = act(client, f"memory-{mid}", action="correct", **body)

    assert (refused.status_code, refused.json()) == (422, {"error": word})
    assert embedded == []
    [left] = memory_store.list_memories(path=db)
    assert left.essence == "The user lives in Leeds"


def test_correct_takes_words_of_the_most_length(client, db, knowledge):
    mid = memory(db, "The user lives in Leeds")
    longest = "y" * knowledge_view.MOST_CHARS
    assert (
        act(client, f"memory-{mid}", action="correct", text=longest).status_code == 200
    )


def test_correct_says_when_the_embedder_is_not_reached(
    client, db, knowledge, monkeypatch
):
    mid = memory(db, "The user lives in Leeds")

    def down(texts, prefix, **_):
        raise httpx.ConnectError("no model server")

    monkeypatch.setattr(memory_store, "embed", down)

    refused = act(
        client, f"memory-{mid}", action="correct", text="The user lives in York"
    )

    assert (refused.status_code, refused.json()) == (502, {"error": "unreachable"})
    [left] = memory_store.list_memories(path=db)
    assert left.essence == "The user lives in Leeds"


# ---------- what the model reads ----------


def test_a_screen_naming_knowledge_reads_to_the_model_in_full(
    client, db, knowledge, model_server, monkeypatch
):
    monkeypatch.setitem(apps.PROVIDERS, "reminders", reminders())
    mid = memory(db, "The user dislikes olives")
    on_reminders = {
        "app": "reminders",
        "what": {"tab": "today"},
        "rows": rows("reminder", "r1"),
    }
    on_knowledge = {
        "app": "knowledge",
        "what": {"tab": "memories"},
        "rows": [{"ref": {"kind": "memory", "id": f"memory-{mid}"}, "pos": 1}],
        "open": {"kind": "memory", "id": f"memory-{mid}"},
    }

    def two_messages(second_screen) -> tuple[list[dict], list[dict]]:
        thread_id = new_thread(client)
        model_server.script(reply("One."), reply("Two."))
        for client_id, text, screen in (
            ("c1", "what's on today?", on_reminders),
            ("c2", "and now?", second_screen),
        ):
            with client.stream(
                "POST",
                f"/v0/threads/{thread_id}/messages",
                json={"text": text, "client_id": client_id, "screen": screen},
            ) as response:
                assert response.status_code == 200
                response.read()
            test_api_app.idle(client, thread_id)
        kept = [
            e.payload["data"]
            for e in record.entries(thread_id, db_path=db)
            if e.kind == "note" and e.payload["what"] == snapshot.NOTE
        ]
        return untimed(model_server.chats[-1].json["messages"]), kept

    with_knowledge, kept = two_messages(on_knowledge)

    assert with_knowledge[-1]["role"] == "user"
    assert with_knowledge[-1]["content"] == (
        "Knowledge is open on the screen. The user is looking at this list (1 item):\n"
        "1. memory | The user dislikes olives | From a chat that was deleted\n"
        "The user can see this list: if they asked you to read it out, say all of it "
        "from here; else do not.\n\n"
        "This item is open on the screen. The user is reading it. Its full text:\n"
        "memory | The user dislikes olives\n"
        "Saved Tuesday, December 1, 2026\n"
        "Came from:\n"
        "- From a chat that was deleted\n"
        "The user can see this item. Answer questions about it from this text.\n\n"
        "and now?"
    )
    assert [k["app"] for k in kept] == ["reminders", "knowledge"]


def test_a_file_reads_to_the_model_fenced_a_memory_and_a_person_not(db, knowledge):
    doc = file(db, "insurance.pdf")
    mid = memory(db, "The user dislikes olives")
    pid = person(db, "Dana", 1)

    def seen(ref, rows=()):
        return snapshot.Snapshot(
            "s_1",
            "screen",
            None,
            "knowledge",
            app_view.What("all", None, "all"),
            tuple(rows),
            ref,
        )

    file_ref = Ref("file", f"file-{doc}")
    opened = snapshot.render(seen(file_ref))
    assert opened.outside_text == ("knowledge",)
    assert "<untrusted_content source='knowledge'" in opened.text
    assert "insurance.pdf" in opened.text
    listed = snapshot.render(seen(None, [(file_ref, 1)]))
    assert listed.outside_text == ("knowledge",)
    assert "<untrusted_content source='knowledge'" in listed.text

    for own in (Ref("memory", f"memory-{mid}"), Ref("person", f"person-{pid}")):
        rendered = snapshot.render(seen(own, [(own, 1)]))
        assert rendered.outside_text == ()
        assert "untrusted_content" not in rendered.text


def test_a_knowledge_screen_it_can_not_read_is_a_422(client, db, knowledge):
    thread_id = new_thread(client)
    for bad in (
        {"app": "knowledge", "what": {"tab": "old"}, "rows": []},
        {"app": "knowledge", "what": {"tab": "recent"}, "rows": []},
        {"app": "knowledge", "what": {"tab": "all"}, "rows": rows("mail", "m1")},
    ):
        refused = client.post(
            f"/v0/threads/{thread_id}/messages",
            json={"text": "hi", "client_id": "c1", "screen": bad},
        )
        assert (refused.status_code, refused.json()) == (422, {"error": "screen"})


def test_linked_file_names_stay_inside_the_fence(db, knowledge):
    doc = file(db, "outside-name.pdf")
    pid = person(db, "Dana Whitfield")
    mid = memory(db, "Dana Whitfield likes olives", source=f"doc:{doc}")
    linked = memory(db, "Packing list", points_to=[doc])
    health = spaces.make("Health", "", path=db)
    spaces.file(health.id, "memory", str(mid), by="person", path=db)
    clean = spaces.make("Empty", "", path=db)

    def seen(ref, listed=False):
        return snapshot.Snapshot(
            "s_1",
            "screen",
            None,
            "knowledge",
            app_view.What("all", None, "all"),
            ((ref, 1),) if listed else (),
            None if listed else ref,
        )

    source = Ref("memory", f"memory-{mid}")
    for screen in (
        seen(source, listed=True),
        seen(source),
        seen(Ref("memory", f"memory-{linked}")),
        seen(Ref("person", f"person-{pid}")),
        seen(Ref("space", f"space-{health.id}")),
    ):
        rendered = snapshot.render(screen)
        assert "outside-name.pdf" in rendered.text
        assert rendered.text.index("<untrusted_content") < rendered.text.index(
            "outside-name.pdf"
        )
        assert rendered.text.index("outside-name.pdf") < rendered.text.index(
            "</untrusted_content id="
        )
        assert rendered.outside_text == ("knowledge",)
    own = seen(Ref("space", f"space-{clean.id}"))
    assert not snapshot.render(own).outside_text


def test_a_draft_after_opening_a_space_with_a_file_waits_with_a_warning(
    client, db, knowledge, model_server
):
    doc = file(db, "meeting.pdf")
    health = spaces.make("Health", "", path=db)
    spaces.file(health.id, "file", doc, by="person", path=db)
    thread_id = new_thread(client)
    model_server.script(
        final(
            tool_calls=[
                tool_call(
                    "draft_email",
                    {
                        "to": "someone@example.org",
                        "subject": "Meeting",
                        "body": "Please join.",
                    },
                )
            ]
        )
    )
    screen = {
        "app": "knowledge",
        "what": {"tab": "spaces"},
        "rows": [],
        "open": {"kind": "space", "id": f"space-{health.id}"},
    }
    with client.stream(
        "POST",
        f"/v0/threads/{thread_id}/messages",
        json={
            "text": "What's in my Health space?",
            "client_id": "c1",
            "screen": screen,
        },
    ) as response:
        assert response.status_code == 200
        messages = list(test_api_app.parse(response))
    assert messages[-1]["data"] == {"stopped": "needs_decision"}
    card = messages[-2]["data"]
    assert card["kind"] == "draft"
    assert card["warning"] == security.TAINT_WARNINGS["file name"]
    assert not mail.drafts()
