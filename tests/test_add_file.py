"""A file added to Knowledge by hand (`POST /v0/apps/knowledge/files`, web/API.md),
through the real app: handed to the ingestion front door, its row at the top of
Knowledge's list waiting to be read, the quiet line in the chat on the screen; each
refusal, and a name that is not trusted as a path. The app starts the file reader and
stops it.

The stored bytes are in the test's folder; the documents, the reading queue and
Knowledge's list are in the session's scratch database (they take no `db_path`), so each
test adds bytes of its own and erases what it added. The file reader is not run here (the
suite's `file_reader`): nothing reads a file, and no model is called.
"""

import secrets
import threading
from contextlib import contextmanager
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from assistant import ingest
from assistant.agent import engine, security, snapshot
from assistant.api import app as api
from assistant.api import runs
from assistant.conversations import record
from assistant.conversations import store as conversations
from assistant.ingest import blobs, documents, queue, worker
from assistant.media.keeper import Keeper
from assistant.models import gateway
from assistant.trace import recorder

HERE = "http://127.0.0.1:8000"
FILES = "/v0/apps/knowledge/files"


@pytest.fixture
def stored(monkeypatch, tmp_path) -> Path:
    """The stored bytes of the files, in the test's folder."""
    folder = tmp_path / "blobs"
    monkeypatch.setattr(blobs, "store", blobs.LocalBlobStore(folder))
    return folder


@pytest.fixture
def added():
    """The documents the test added, erased after it (they are in the shared scratch
    database)."""
    ids: list[str] = []
    yield ids
    for doc_id in ids:
        ingest.erase(doc_id)


@pytest.fixture
def db(tmp_path, monkeypatch, stored, added):
    monkeypatch.setattr(gateway, "keep_loaded", lambda: None)
    monkeypatch.setattr(engine, "read_ahead", lambda *a, **k: True)
    monkeypatch.setattr(security, "known_contacts", lambda: frozenset())
    monkeypatch.setattr(recorder, "TRACE_DIR", tmp_path / "traces")
    return tmp_path / "app.db"


@contextmanager
def serving(db):
    app = api.create_app(db_path=db, web_dist=db.parent / "no-dist")
    with TestClient(app, base_url=HERE) as client:
        yield client


@pytest.fixture
def client(db):
    with serving(db) as client:
        yield client


def words() -> bytes:
    """A file's bytes, of this test alone."""
    return f"# Notes\nThe boiler code is {secrets.token_hex(8)}.\n".encode()


def add(client, name: str, data: bytes, thread_id=None, *, content_type="text/plain"):
    fields = {} if thread_id is None else {"thread_id": thread_id}
    return client.post(FILES, files={"file": (name, data, content_type)}, data=fields)


def doc_of(answer) -> str:
    [ref] = answer.json()["changed"]
    assert ref["kind"] == "file" and ref["id"].startswith("file-")
    return ref["id"].removeprefix("file-")


def chat_with_a_turn(db: Path) -> str:
    thread_id = conversations.create_thread(title="Errands", db_path=db)
    record.append_user(thread_id, record.new_turn_id(), "hi", surface="web", db_path=db)
    return thread_id


# ---------- a file added ----------


def test_a_file_added_is_handed_to_the_front_door_and_waits_at_the_top_of_the_list(
    client, stored, added
):
    data = words()

    answer = add(client, "Boiler notes.md", data)

    assert answer.status_code == 201
    doc_id = doc_of(answer)
    added.append(doc_id)
    assert answer.json() == {
        "changed": [{"kind": "file", "id": f"file-{doc_id}"}],
        "line": None,
    }
    doc = documents.get(doc_id)
    assert doc.display_name == "Boiler notes.md"
    assert doc.origin == "upload"
    # its bytes are stored under their key, with the kind's ending, and queued for reading
    assert [p.name for p in stored.iterdir()] == [f"{blobs.sha256_bytes(data)}.md"]
    [task] = [t for t in queue.list_tasks() if t.doc_id == doc_id]
    assert task.status == "queued"
    listed = client.get("/v0/apps/knowledge/items").json()["rows"]
    assert listed[0]["ref"] == {"kind": "file", "id": f"file-{doc_id}"}
    assert listed[0]["title"] == "Boiler notes.md"
    assert listed[0]["line"] == "Waiting to be read, stage 1 of 4"
    assert listed[0]["progress"] == {"done": 0, "of": 0}


@pytest.mark.parametrize("name", ["report.pdf", "REPORT.PDF", "notes.txt", "plan.md"])
def test_each_kind_the_reader_is_offered_is_taken(client, added, name):
    answer = add(client, name, words())

    assert answer.status_code == 201
    added.append(doc_of(answer))


def test_the_quiet_line_is_written_in_the_chat_on_the_screen_and_names_no_file(
    client, db, added
):
    thread_id = chat_with_a_turn(db)

    answer = add(client, "Boiler notes.md", words(), thread_id)

    assert answer.status_code == 201
    doc_id = doc_of(answer)
    added.append(doc_id)
    assert answer.json()["line"] == "You added a file."
    [turn] = client.get(f"/v0/threads/{thread_id}").json()["turns"]
    assert turn["parts"][-1] == {
        "type": "hand",
        "line": "You added a file.",
        "refs": [{"kind": "file", "id": f"file-{doc_id}"}],
    }
    assert snapshot.HAND_LINES["add_file"] == "You added a file."


def test_no_line_in_a_chat_that_is_not_there(client, added):
    answer = add(client, "Boiler notes.md", words(), "no-such-chat")

    assert answer.status_code == 201
    added.append(doc_of(answer))
    assert answer.json()["line"] is None


# ---------- the name is words, not a path ----------


@pytest.mark.parametrize(
    ("given", "kept"),
    [
        ("../../escaped.pdf", "escaped.pdf"),
        ("/etc/passwd.txt", "passwd.txt"),
        ("folder\\inner.md", "inner.md"),
        ("a" * 300 + ".md", "a" * 300 + ".md"),
        ("Ünïcødé — notes.md", "Ünïcødé — notes.md"),
    ],
)
def test_a_name_keeps_no_folder_and_is_never_a_path(
    client, stored, tmp_path, added, given, kept
):
    data = words()

    answer = add(client, given, data)

    assert answer.status_code == 201
    doc_id = doc_of(answer)
    added.append(doc_id)
    assert documents.get(doc_id).display_name == kept
    # only the stored bytes, under their key: nothing written by the person's name
    assert [p.name for p in stored.iterdir()] == [
        f"{blobs.sha256_bytes(data)}{Path(kept).suffix}"
    ]
    assert [p for p in tmp_path.rglob("*") if p.name in (kept, "escaped.pdf")] == []


@pytest.mark.parametrize("given", [b"nul\x00.pdf", b"bell\x07.md", b"escape\x1b.txt"])
def test_a_name_with_a_control_character_is_refused(client, stored, given):
    # written into the form by hand: a browser, and the test client, escape them
    body = (
        b"--b\r\n"
        b'Content-Disposition: form-data; name="file"; filename="' + given + b'"\r\n'
        b"Content-Type: text/plain\r\n\r\n" + words() + b"\r\n--b--\r\n"
    )
    answer = client.post(
        FILES, content=body, headers={"content-type": "multipart/form-data; boundary=b"}
    )

    assert answer.status_code == 422
    assert answer.json() == {"error": "name"}
    assert not stored.exists()


# ---------- refusals ----------


@pytest.mark.parametrize(
    "name", ["photo.jpg", "contract.docx", "song.mp3", "notes", ".pdf", "dir/"]
)
def test_a_kind_the_reader_is_not_offered_is_refused(client, stored, name):
    answer = add(client, name, words())

    assert answer.status_code == 415
    assert answer.json() == {"error": "type"}
    assert not stored.exists()


def test_an_empty_file_is_refused(client, stored):
    answer = add(client, "empty.txt", b"")

    assert answer.status_code == 422
    assert answer.json() == {"error": "empty"}
    assert not stored.exists()


def test_a_file_over_the_most_is_refused(client, stored, monkeypatch):
    monkeypatch.setattr(api, "MAX_FILE_BYTES", 1000)

    # within the form's cap: read, then refused; past it: read no further
    just = add(client, "big.txt", b"x" * 1001)
    far = add(client, "big.txt", b"x" * (1000 + api.FORM_ROOM + 1))

    assert just.status_code == far.status_code == 413
    assert just.json() == far.json() == {"error": "too_big"}
    assert not stored.exists()


def test_the_most_is_twenty_megabytes():
    assert api.MAX_FILE_BYTES == 20 * 1024 * 1024


def test_the_same_file_again_is_refused_while_it_is_being_read_and_once_read(
    client, added
):
    data = words()
    first = add(client, "notes.md", data)
    doc_id = doc_of(first)
    added.append(doc_id)

    queued = add(client, "other name.md", data)  # the same bytes, by any name
    [task] = [t for t in queue.list_tasks() if t.doc_id == doc_id]
    queue.mark_done(task.id, {"inserted": 1})
    read = add(client, "notes.md", data)

    assert queued.status_code == read.status_code == 409
    assert queued.json() == read.json() == {"error": "exists"}
    assert [t.doc_id for t in queue.list_tasks()].count(doc_id) == 1
    assert documents.get(doc_id).display_name == "notes.md"


def test_the_same_file_again_after_its_reading_failed_is_read_again(client, added):
    data = words()
    doc_id = doc_of(add(client, "notes.md", data))
    added.append(doc_id)
    [task] = [t for t in queue.list_tasks() if t.doc_id == doc_id]
    queue.mark_failed(task.id, "RuntimeError: could not read it")

    again = add(client, "renamed.md", data)

    assert again.status_code == 201
    assert doc_of(again) == doc_id
    tasks = [t for t in queue.list_tasks() if t.doc_id == doc_id]
    assert [t.status for t in tasks] == ["queued", "failed"]  # newest first
    assert documents.get(doc_id).display_name == "notes.md"  # the name it has


def test_refused_while_away(client, db, stored, monkeypatch):
    monkeypatch.setattr(Keeper, "away", lambda self: {"job_id": "j", "kind": "video"})

    answer = add(client, "notes.md", words(), chat_with_a_turn(db))

    assert answer.status_code == 409
    assert answer.json() == {"error": "away"}
    assert not stored.exists()


def test_refused_while_a_turn_runs_in_the_chat(client, db, stored, monkeypatch):
    thread_id = chat_with_a_turn(db)
    monkeypatch.setattr(runs.Runs, "running", lambda self, chat: chat == thread_id)

    busy = add(client, "notes.md", words(), thread_id)

    assert busy.status_code == 409
    assert busy.json() == {"error": "busy"}
    assert not stored.exists()


def test_refused_while_the_chat_is_held_for_its_save(client, db, stored, monkeypatch):
    thread_id = chat_with_a_turn(db)
    monkeypatch.setattr(runs.Runs, "held", lambda self, chat: "saving")

    answer = add(client, "notes.md", words(), thread_id)

    assert answer.status_code == 409
    assert answer.json() == {"error": "busy"}


@pytest.mark.parametrize(
    "request_kwargs",
    [
        {"json": {"file": "notes.md"}},  # not a form
        {"content": b"--x--\r\n", "headers": {"content-type": "multipart/form-data"}},
        {"data": {"file": "notes.md"}},  # a form with no file in it
        {"files": {"other": ("notes.md", b"words", "text/plain")}},
        {
            "files": [
                ("file", ("a.md", b"one", "text/plain")),
                ("file", ("b.md", b"two", "text/plain")),
            ]
        },
        {  # a thread_id that is a file, not words
            "files": [
                ("file", ("notes.md", b"words", "text/plain")),
                ("thread_id", ("chat.txt", b"c1", "text/plain")),
            ]
        },
        {  # a field besides the thread_id
            "files": {"file": ("notes.md", b"words", "text/plain")},
            "data": {"thread_id": "c1", "other": "x"},
        },
    ],
)
def test_a_body_that_is_not_a_form_of_one_file_is_refused(
    client, stored, request_kwargs
):
    answer = client.post(FILES, **request_kwargs)

    assert answer.status_code == 422
    assert answer.json() == {"error": "file"}
    assert not stored.exists()


# ---------- the file reader ----------


def test_the_app_starts_the_file_reader_and_stops_it(db, file_reader):
    with serving(db):
        assert (file_reader.started, file_reader.stopped) == (1, 0)
    assert (file_reader.started, file_reader.stopped) == (1, 1)


def test_the_real_file_reader_runs_while_the_app_runs(db, monkeypatch):
    # The real start and stop, on a queue that gives no task: nothing of the shared
    # queue is claimed or put back.
    monkeypatch.setattr(ingest, "start_worker", worker.start_worker)
    monkeypatch.setattr(ingest, "stop_worker", worker.stop_worker)
    monkeypatch.setattr(worker.queue, "claim_next", lambda: None)
    monkeypatch.setattr(worker.queue, "reclaim_orphaned", lambda: 0)

    def reading() -> list[threading.Thread]:
        return [t for t in threading.enumerate() if t.name == "ingestion-worker"]

    assert reading() == []
    with serving(db):
        assert [t.is_alive() for t in reading()] == [True]
    assert reading() == []
