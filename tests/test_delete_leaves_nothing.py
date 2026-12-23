"""A deleted chat leaves nothing behind (the product owner's rule): no row, no record, no
picture, no turn record, no model-call record, and no bytes of it in the database file.
What was saved to memory stays; nothing is saved to memory here (the distiller is a
stub).

Each test plants long tokens of its own in everything a chat holds (the user's message,
the reply, a tool result, a passage a tool read and the turn keeps as a source (in its
``sources`` note only), the chat's written name, a picture's description, an uploaded
picture, a video's description), checks that each is found where it is kept, deletes the chat by one of the
paths that erase a chat, and then reads the raw bytes and the names of every file under
the test's data folder (the database and its sidecar files, the turn records, the
per-call log, the pictures): none of the tokens, the chat's id, its turn ids or its
pictures' ids may be left.

The app runs as `tests/test_api_app.py` runs it; the picture engine is
`tests/test_pictures.py`'s fake, and the video engine and ffmpeg `tests/test_video.py`'s.
"""

import json
import logging
import secrets
import sqlite3
import threading
import time
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pytest
import test_api_app
import test_pictures
import test_video
from fake_model_server import Stalled, final, reply, tool_call
from test_api_app import (
    answered,
    delete,
    gone,
    named,
    new_thread,
    parse,
    send,
    serving,
    until,
    upload,
    whole_turn,
    workers,
)
from test_pictures import PNG

from assistant import knowledge_view, storage
from assistant.agent import engine, reading, top
from assistant.api import runs
from assistant.context import builder
from assistant.conversations import attachments, harvest, record
from assistant.conversations import store as conversations
from assistant.jobs import Job, run_job
from assistant.knowledge.evidence import Evidence
from assistant.machine import Machine
from assistant.media import jobs as media_jobs
from assistant.memory import store as memory_store
from assistant.models import gateway
from assistant.spaces import store as spaces
from assistant.tools import registry
from assistant.tools.tool import ToolResult
from assistant.trace import recorder

# The fixtures taken from the app's tests and from the pictures' tests.
start, names = test_api_app.start, test_api_app.names
picture_engine = test_pictures.picture_engine
video_engine, ffmpeg = test_video.engine, test_video.ffmpeg

LONG = 9_000  # characters of filler after the tool result's token: past one page
READ_AHEAD = reply("Ok", done_reason="length", output_tokens=1)


def token(what: str) -> str:
    return f"zq{what}{secrets.token_hex(12)}"


@pytest.fixture
def db(tmp_path):
    """The app's database, in a data folder of its own: the fake picture engine and its
    log (which holds the description it was asked for) stay outside it."""
    return tmp_path / "data" / "app.db"


@pytest.fixture
def data(db, start, monkeypatch):
    """The data folder: the database, the pictures beside it, the turn records and the
    per-call log (switched back on for the test)."""
    folder = db.parent
    monkeypatch.setattr(recorder, "TRACE_DIR", folder / "traces")
    monkeypatch.setattr(gateway, "CALL_LOG_DIR", folder / "traces" / "model_calls")
    gateway.add_listener(gateway.log_call)
    yield folder
    gateway.remove_listener(gateway.log_call)


@pytest.fixture
def tools(monkeypatch):
    """Every tool returns `results[name]` (a text, or a whole `ToolResult`), but the
    picture tool, which runs as it is and starts a job for the fake engine."""
    results: dict[str, str | ToolResult] = {}
    real = registry.run

    def execute(name, args):
        if name == "make_picture":
            return real(name, args)
        result = results.get(name, f"{name} ok")
        return result if isinstance(result, ToolResult) else ToolResult(result)

    monkeypatch.setattr(registry, "run", execute)
    return results


@pytest.fixture
def app(db, data, names, tools, picture_engine):
    saved = []
    test_pictures.switched_on(db)
    with serving(
        db,
        distill=lambda thread, said: saved.append(thread.thread_id),
        machine=Machine(pictures=picture_engine.engine),
    ) as client:
        yield client, saved


# ---------- where the tokens are looked for ----------


def found(roots: list[Path], needles: dict[str, str]) -> dict[str, list[str]]:
    """Each needle that is in the bytes of a file, or in the name of a file or folder,
    among `roots` (files, or folders read whole), with where."""
    hits: dict[str, list[str]] = {}
    for root in roots:
        for path in [root] if root.is_file() else sorted(root.rglob("*")):
            data = path.read_bytes() if path.is_file() else b""
            for name, needle in needles.items():
                if needle in path.name or needle.encode() in data:
                    hits.setdefault(name, []).append(str(path))
    return hits


def database_files(folder: Path) -> list[Path]:
    return sorted(folder.glob("app.db*"))


def under(folder: Path) -> list[Path]:
    return [folder] if folder.exists() else []


def everything(folder: Path) -> list[Path]:
    """The test's data folder, and the session's scratch folder the code's default
    paths point at: a write that missed its `db_path` would land there."""
    return [folder, storage.APP_DB_PATH.parent]


def turn_ids(db: Path, thread_id: str) -> set[str]:
    """The turn ids of the chat's record, and of its picture jobs."""
    with closing(sqlite3.connect(db)) as con:
        tables = {row[0] for row in con.execute("SELECT name FROM sqlite_master")}
        ids = {
            row[0]
            for row in con.execute(
                "SELECT turn_id FROM thread_entries WHERE thread_id = ? "
                "AND turn_id IS NOT NULL",
                (thread_id,),
            )
        }
        if "media_jobs" in tables:
            ids |= {
                row[0]
                for row in con.execute(
                    "SELECT turn_id FROM media_jobs WHERE thread_id = ?", (thread_id,)
                )
            }
    return ids


def traced_ids(folder: Path, thread_id: str) -> set[str]:
    """The turn ids of the chat's turn records."""
    ids = set()
    for path in (folder / "traces").glob("????-??-??.jsonl"):
        for line in path.read_text().splitlines():
            record = json.loads(line)
            if record.get("thread_id") == thread_id:
                ids.add(record["turn_id"])
    return ids


def picture_ids(db: Path, thread_id: str) -> set[str]:
    folder = db.parent / "attachments" / thread_id
    return {p.name for p in folder.iterdir()} if folder.exists() else set()


# ---------- a chat with something of it everywhere ----------


read_ahead = engine.read_ahead  # the app's tests put a stand-in in its place


def summary_due_after_the_next_turn(monkeypatch, *, quiet):
    """The builder's settings, with room made once the part before the next message
    passes a little more than the instructions and the menu: from now on a summary is
    written while nobody waits, at the end of a turn or, `quiet`, a moment later by
    the worker that reads ahead."""
    fixed = builder.build(
        [],
        instructions=(top.TEXT,),
        tools=registry.menu(),
        settings=engine.context_settings(),
    ).sizes.before_current_turn
    real = engine.context_settings()
    due = replace(
        real,
        make_room_above=fixed + 500,
        make_room_down_to=fixed + 150,
        summary_allowance=60,
    )
    if quiet:
        monkeypatch.setattr(reading, "QUIET_SECONDS", 0.05)
        monkeypatch.setattr(engine, "read_ahead", read_ahead)
    else:  # the next turn would not have its working room
        needed = due.make_room_above + due.working_room + due.answer_reserve
        due = replace(due, window=needed)
    monkeypatch.setattr(engine, "context_settings", lambda: due)


class Answers:
    """Answers every call by its purpose: the answering calls from `queue`, in order; a
    summary with a reply that never comes (`stalled`, one per summary call); a
    read-ahead with its one token."""

    def __init__(self, *queue: bytes) -> None:
        self.queue = list(queue)
        self.stalled: list[Stalled] = []

    def __call__(self, seen):
        if seen.purpose == "summary":
            self.stalled.append(Stalled())
            return self.stalled[-1]
        if seen.purpose == "read_ahead":
            return READ_AHEAD
        return self.queue.pop(0)


def planted(
    client, db, model_server, names, tools, *, before_last=None, after_done=None
):
    """A chat holding every kind of thing a chat holds, each with a token of its own:
    a turn that says a sentence of the model's own and asks for a picture (its
    description) and is answered yes, named by the model after it (its name); a picture
    uploaded and sent, and one uploaded and never sent; a turn with a tool result, the
    passage it read (its source), and a reply; then a short last turn. `before_last` is
    called before that one, `after_done` from inside its stream as soon as its ``done``
    arrives. The chat's id and its tokens."""
    tokens = {
        what: token(what)
        for what in (
            "message",
            "second",
            "third",
            "reply",
            "result",
            "passage",
            "name",
            "picture",
        )
    }
    thread_id = new_thread(client)
    # the passage is kept as the turn's source, not in what the model read
    passage = Evidence(id="memory:7", text=f"the {tokens['passage']} fact", score=1.0)
    tools["calculate"] = ToolResult(
        f"{tokens['result']} " + "x" * LONG, {"evidence": [passage]}
    )
    answers = Answers(
        # the chat is named from its first reply with text: the model's words here, as
        # the picture tool writes none
        reply(
            "A fox, coming up.",
            tool_calls=[
                tool_call(
                    "make_picture", {"description": f"a fox, {tokens['picture']}"}
                )
            ],
        ),
        reply("A white square."),  # the picture they sent
        final(tool_calls=[tool_call("calculate", {"expression": "2+2"})]),
        reply(f"It is four, {tokens['reply']}. " + "y" * 4_000),
        reply("You are welcome."),
    )
    model_server.script(*[answers] * 20)
    names.script(named(f"Trip {tokens['name']}"))

    asked = whole_turn(client, thread_id, f"draw a fox {tokens['message']}")
    [decision] = [m["data"] for m in asked if m["event"] == "decision"]
    # a picture is drawn only after the yes to its card
    first = answered(client, thread_id, decision["request_id"], "yes")
    [job] = [m["data"] for m in first if m["event"] == "job"]
    until(
        lambda: media_jobs.get(job["id"], db_path=db).state == "done",
        "the picture",
        10,
    )
    until(
        lambda: conversations.get_thread(thread_id, db_path=db).title.startswith(
            "Trip"
        ),
        "the name",
    )
    until(lambda: not workers(), "the workers to end")

    sent = upload(client, thread_id, PNG).json()["id"]
    upload(client, thread_id, PNG)  # never sent
    with client.stream(
        "POST",
        f"/v0/threads/{thread_id}/messages",
        json={"text": "and this one", "client_id": "c2", "attachments": [sent]},
    ) as response:
        assert response.status_code == 200
        list(parse(response))
    until(lambda: not workers(), "the workers to end")

    whole_turn(client, thread_id, f"what is 2+2 {tokens['second']}", "c3")
    until(lambda: not workers(), "the workers to end")

    if before_last is not None:
        before_last()
    with send(client, thread_id, f"thanks {tokens['third']}", "c4") as response:
        for message in parse(response):
            if message.get("event") == "done" and after_done is not None:
                after_done(thread_id, tokens)
    return thread_id, tokens, answers


def needles(db, data, thread_id, tokens):
    """What must not be left of the chat: its tokens, its id, its turn ids (from its
    record, its picture jobs and its turn records) and its pictures' ids."""
    return {
        **tokens,
        "thread_id": thread_id,
        **{
            f"turn {t}": t
            for t in turn_ids(db, thread_id) | traced_ids(data, thread_id)
        },
        **{f"picture {p}": p for p in picture_ids(db, thread_id)},
    }


def assert_kept_everywhere(db, data, wanted):
    """Before the delete: each location holds what it is meant to hold of the chat,
    so the scan after it can not pass for having looked in the wrong place."""
    texts = {
        k: wanted[k]
        for k in ("message", "second", "third", "reply", "result", "picture")
    }
    kept = {"name": wanted["name"], "passage": wanted["passage"]}
    in_database = found(database_files(data), {**texts, **kept})
    assert set(in_database) == {*texts, *kept}, in_database
    in_traces = found([data / "traces"], {**texts, "thread_id": wanted["thread_id"]})
    assert set(in_traces) == {*texts, "thread_id"}, in_traces
    turns = {k: v for k, v in wanted.items() if k.startswith("turn ")}
    assert found(under(data / "traces" / "model_calls"), turns), "no call record"
    pictures = {k: v for k, v in wanted.items() if k.startswith("picture ")}
    # two uploaded, each with the copy the model gets, and one drawn
    assert len(pictures) == 5
    assert sum(name.endswith(attachments.SEEN) for name in pictures) == 2
    assert set(found([data / "attachments"], pictures)) == set(pictures)


def app_log(caplog, since: int = 0) -> str:
    """What the app's own loggers wrote, from record `since` on."""
    return "\n".join(
        record.getMessage()
        for record in caplog.records[since:]
        if record.name.startswith("assistant")
    )


def assert_nothing_left(data, wanted, caplog, deleted_at):
    """Nothing of the chat under the data folder; nothing it said in the app's log,
    and nothing of it at all in what the app logged from the delete on."""
    assert found(everything(data), wanted) == {}
    assert not (data / "attachments" / wanted["thread_id"]).exists()
    said = {k: v for k, v in wanted.items() if not k.startswith(("turn ", "picture "))}
    said.pop("thread_id")
    assert [k for k, v in said.items() if v in app_log(caplog)] == []
    assert [k for k, v in wanted.items() if v in app_log(caplog, deleted_at)] == []


# ---------- the user's delete, and the long-TTL delete ----------


THE_CHATS = {
    "conversations",
    "thread_entries",
    "conversation_cursor",
    "media_jobs",
    "erased_memories",
    "first_meeting",
    "meeting_openings",
    "meeting_lines",
    "notes_read",
}


def memory(db: Path) -> dict[str, list]:
    """Every row of every table but the chats' own: what was saved to memory, and the
    rest of the assistant's state, which a delete leaves as it is. A reminder and a
    draft are planted first, so there is something to keep."""
    with conversations.connect(db) as con:
        con.execute(
            "CREATE TABLE IF NOT EXISTS reminders (id INTEGER PRIMARY KEY "
            "AUTOINCREMENT, text TEXT, date TEXT, time TEXT, done INTEGER DEFAULT 0)"
        )
        con.execute(
            "CREATE TABLE IF NOT EXISTS drafts (id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "recipient TEXT, subject TEXT, body TEXT, reply_to TEXT, changed TEXT, "
            "asked INTEGER DEFAULT 0)"
        )
        if not con.execute("SELECT 1 FROM reminders").fetchone():
            con.execute("INSERT INTO reminders (text) VALUES ('call the dentist')")
            con.execute("INSERT INTO drafts (subject) VALUES ('the dentist')")
        tables = [
            row[0]
            for row in con.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
            if row[0] not in THE_CHATS
        ]
        return {
            table: sorted(
                repr(tuple(row)) for row in con.execute(f'SELECT * FROM "{table}"')
            )
            for table in tables
        }


def harvested(db, thread_id):
    """The chat saved to memory (by a stub: memory is not written here)."""
    stamp = datetime.now(UTC).isoformat()
    assert conversations.retire_chat(thread_id, stamp, db_path=db)
    assert conversations.claim_for_extraction(thread_id, db_path=db)
    conversations.mark_extracted(thread_id, db_path=db)


@pytest.mark.parametrize("how", ["saved", "discard", "save", "expired", "scheduled"])
def test_a_deleted_chat_leaves_nothing(
    app,
    db,
    data,
    model_server,
    names,
    tools,
    caplog,
    how,
):
    caplog.set_level(logging.INFO)
    client, saved = app
    thread_id, tokens, _ = planted(client, db, model_server, names, tools)
    wanted = needles(db, data, thread_id, tokens)
    assert_kept_everywhere(db, data, wanted)
    kept = memory(db)
    assert kept["reminders"] and kept["drafts"]

    deleted_at = len(caplog.records)
    if how == "saved":  # nothing unsaved
        harvested(db, thread_id)
        assert delete(client, thread_id).status_code == 204
    elif how == "discard":
        assert delete(client, thread_id, "discard").status_code == 204
    elif how == "save":
        assert delete(client, thread_id, "save").status_code == 202
        until(lambda: client.get(f"/v0/threads/{thread_id}").status_code == 404, "it")
        assert saved == [thread_id]
    else:  # its time is up
        harvested(db, thread_id)
        with conversations.connect(db) as con:
            con.execute(
                "UPDATE conversations SET last_message_at = '2020-01-01' "
                "WHERE thread_id = ?",
                (thread_id,),
            )
        if how == "scheduled":
            sweep = client.app.state.sweeps.get_job("conversation-expiry")
            assert sweep.func(*sweep.args) == [thread_id]
        else:
            assert harvest.delete_expired(datetime.now(UTC), db_path=db) == [thread_id]
    until(lambda: not workers(), "the workers to end")

    assert gone(client, db, thread_id)
    assert_nothing_left(data, wanted, caplog, deleted_at)
    assert memory(db) == kept


@pytest.mark.parametrize(
    ("kept", "quiet"),
    [("joinable", False), ("past its keep time", False), ("joinable", True)],
    ids=["joinable", "past its keep time", "once it is quiet"],
)
def test_a_chat_deleted_as_soon_as_its_turn_is_done_leaves_nothing(
    kept,
    quiet,
    app,
    db,
    data,
    model_server,
    names,
    tools,
    caplog,
    monkeypatch,
):
    # A summary is written after the last turn, while nobody waits; the delete comes in
    # while its call is still out. The turn's record is on disk before `done` is sent,
    # and the delete stops the summary and waits for it before it erases, also when
    # the run's time to be joined is over.
    caplog.set_level(logging.INFO)
    client, _ = app
    if kept == "past its keep time":
        monkeypatch.setattr(runs, "KEEP_SECONDS", 0.0)

    def late(record):
        # the stopped summary's record is written a moment after the stop, so only a
        # delete that waits for it erases it
        if record["purpose"] == "summary":
            time.sleep(0.3)
        gateway.log_call(record)

    monkeypatch.setattr(gateway, "_listeners", [late])
    seen = {}

    def delete_now(thread_id, tokens):
        # the last turn's record is on disk already, with the rest of the chat
        seen["wanted"] = needles(db, data, thread_id, tokens)
        assert_kept_everywhere(db, data, seen["wanted"])
        if quiet:
            until(lambda: model_server.chats[-1].purpose == "summary", "the summary")
        seen["deleted_at"] = len(caplog.records)
        seen["answer"] = delete(client, thread_id, "discard")

    thread_id, _, answers = planted(
        client,
        db,
        model_server,
        names,
        tools,
        before_last=lambda: summary_due_after_the_next_turn(monkeypatch, quiet=quiet),
        after_done=delete_now,
    )

    assert seen["answer"].status_code == 204
    assert answers.stalled and all(s.closed.is_set() for s in answers.stalled)
    until(lambda: not workers(), "the workers to end")
    assert gone(client, db, thread_id)
    assert_nothing_left(data, seen["wanted"], caplog, seen["deleted_at"])


def test_a_delete_waits_for_the_work_it_stopped_in_the_chat(app):
    # What was about to be written when the stop came would land after the erase.
    client, _ = app
    thread_id = new_thread(client)
    began, ended = threading.Event(), threading.Event()

    def make_room():
        with engine._background_slot(thread_id, engine.parts_started()) as slot:
            began.set()
            until(slot.interruption, "the stop")
            time.sleep(0.2)
            ended.set()

    threading.Thread(target=make_room, daemon=True).start()
    assert began.wait(5)

    assert delete(client, thread_id, "discard").status_code == 204
    assert ended.is_set()


# ---------- a database that keeps a write-ahead log ----------


@pytest.fixture
def logged_db(tmp_path):
    """A database in write-ahead-log mode, and a second connection kept open on it, as
    another part of the app keeps one: the log is not removed when a connection of the
    delete closes, so what it holds stays on disk."""
    db = tmp_path / "app.db"
    with closing(sqlite3.connect(db)) as con:
        con.execute("PRAGMA journal_mode = WAL")
    other = sqlite3.connect(db)
    other.execute("SELECT 1").fetchall()
    yield db, other
    other.close()


def chat_saying(db, words):
    thread_id = conversations.create_thread(db_path=db)
    turn = record.new_turn_id()
    record.append_user(thread_id, turn, words, surface="web", db_path=db)
    record.append_assistant(
        thread_id, turn, "noted " + "y" * LONG, stop_reason="stop", db_path=db
    )
    return thread_id


def test_a_write_ahead_log_keeps_no_page_of_a_deleted_chat(logged_db, caplog):
    db, _ = logged_db
    words = token("message")
    thread_id = chat_saying(db, words)
    assert (db.parent / "app.db-wal").stat().st_size > 0
    assert found(database_files(db.parent), {"message": words})

    assert conversations.delete_chat(thread_id, discard=True, db_path=db) == "deleted"

    assert found(database_files(db.parent), {"message": words, "id": thread_id}) == {}


@pytest.mark.parametrize("how", ["by hand", "expired"])
def test_a_deleted_chat_takes_the_marks_of_what_was_erased_from_it(
    logged_db, monkeypatch, how
):
    # The mark a memory erased by the person leaves on its chat (its vector, no words)
    # goes with the chat, overwritten; another chat's mark stays.
    db, _ = logged_db
    vectors = {
        "This chat's fact": np.full(8, 0.123456, dtype="float32"),
        "The other chat's fact": np.full(8, 0.654321, dtype="float32"),
    }
    monkeypatch.setattr(
        memory_store,
        "embed",
        lambda texts, prefix, **_: np.array([vectors[t] for t in texts]),
    )
    thread_id, other = chat_saying(db, "hi"), chat_saying(db, "hello")
    for chat, fact in zip((thread_id, other), vectors):
        mid = memory_store.add_entry(
            fact,
            observed_at=datetime.now(UTC),
            source_trace_id=f"thread:{chat}",
            path=db,
        )
        assert memory_store.erase_memory(mid, path=db)
    marked = vectors["This chat's fact"].tobytes()
    assert any(marked in path.read_bytes() for path in database_files(db.parent))

    if how == "by hand":
        assert conversations.delete_chat(thread_id, discard=True, db_path=db) == (
            "deleted"
        )
    else:
        harvested(db, thread_id)
        with conversations.connect(db) as con:
            con.execute(
                "UPDATE conversations SET last_message_at = '2020-01-01' "
                "WHERE thread_id = ?",
                (thread_id,),
            )
        assert harvest.delete_expired(datetime.now(UTC), db_path=db) == [thread_id]

    with closing(sqlite3.connect(db)) as con:
        left = con.execute("SELECT thread_id FROM erased_memories").fetchall()
    assert left == [(other,)]
    assert not any(marked in path.read_bytes() for path in database_files(db.parent))
    assert not memory_store.has_erased(thread_id, path=db)
    assert memory_store.has_erased(other, path=db)


@pytest.fixture
def fake_embed(monkeypatch):
    monkeypatch.setattr(
        memory_store,
        "embed",
        lambda texts, prefix, **_: np.ones((len(texts), 8), dtype="float32"),
    )


def test_a_deleted_space_leaves_no_word_of_it(logged_db, fake_embed):
    # A space deleted by hand (no chat on the screen, so no quiet line names it): its
    # name and description, the person's own words, are overwritten in the database
    # file and its write-ahead log, with its links; what was filed in it stays.
    db, _ = logged_db
    name, about = token("space"), token("about")
    knowledge = knowledge_view.Knowledge(db)
    ref = knowledge.make(name, f"What {about} is for")
    mid = memory_store.add_entry(
        "The user runs on Sundays",
        observed_at=datetime.now(UTC),
        source_trace_id="turn-1",
        path=db,
    )
    knowledge.act(f"memory-{mid}", "file", ref.id)
    words = {"name": name, "about": about}
    assert set(found(database_files(db.parent), words)) == {"name", "about"}

    assert knowledge.act(ref.id, "delete") == [ref]

    assert found(database_files(db.parent), words) == {}
    assert spaces.every(path=db) == [] and spaces.links(path=db) == []
    assert [r.id for r in memory_store.list_memories(path=db)] == [mid]


@pytest.mark.parametrize("how", ["by hand", "expired"])
def test_a_deleted_chat_leaves_its_memory_filed_and_no_link_to_the_chat(
    logged_db, fake_embed, how
):
    # What a chat saved to memory stays when the chat is deleted, and so does its
    # filing: the link names the memory alone, so nothing of the chat is in it.
    db, _ = logged_db
    thread_id = chat_saying(db, "hi")
    mid = memory_store.add_entry(
        "The user's knee hurts after 3 km",
        observed_at=datetime.now(UTC),
        source_trace_id=f"thread:{thread_id}",
        path=db,
    )
    space = spaces.make("Health", "", path=db)
    spaces.file(space.id, "memory", str(mid), by="person", path=db)

    if how == "by hand":
        assert conversations.delete_chat(thread_id, discard=True, db_path=db) == (
            "deleted"
        )
    else:
        harvested(db, thread_id)
        with conversations.connect(db) as con:
            con.execute(
                "UPDATE conversations SET last_message_at = '2020-01-01' "
                "WHERE thread_id = ?",
                (thread_id,),
            )
        assert harvest.delete_expired(datetime.now(UTC), db_path=db) == [thread_id]

    assert spaces.links(path=db) == [(space.id, "memory", str(mid))]
    with closing(sqlite3.connect(db)) as con:
        kept = con.execute("SELECT * FROM spaces").fetchall()
        kept += con.execute("SELECT * FROM space_links").fetchall()
    assert thread_id not in repr(kept)
    [item] = knowledge_view.Knowledge(db).list("spaces", None, None).items
    assert item.fields["line"] == "1 thing"


def test_a_write_ahead_log_another_reader_holds_is_a_leftover(logged_db, caplog):
    db, other = logged_db
    thread_id = chat_saying(db, token("message"))
    other.execute("BEGIN")
    other.execute("SELECT COUNT(*) FROM conversations").fetchall()  # a read under way

    assert conversations.delete_chat(thread_id, discard=True, db_path=db) == "leftovers"

    assert conversations.get_thread(thread_id, db_path=db) is None
    assert "the write-ahead log of deleted thread" in caplog.text
    other.rollback()
    assert conversations.delete_chat(thread_id, discard=True, db_path=db) == "missing"


# ---------- a job thread's delete ----------


def test_a_deleted_job_thread_leaves_nothing(
    db,
    data,
    model_server,
    tools,
    caplog,
):
    caplog.set_level(logging.INFO)
    tokens = {what: token(what) for what in ("message", "reply", "result")}
    tools["calculate"] = f"{tokens['result']} " + "x" * LONG
    model_server.script(reply(f"Your day, {tokens['reply']}."))
    job = Job(
        id="canary",
        title="Brief",
        prompt=f"write the brief {tokens['message']}",
        requests=lambda: [{"name": "calculate", "arguments": {"expression": "1+1"}}],
    )
    thread_id = run_job(job, db_path=db)
    wanted = {
        **tokens,
        "thread_id": thread_id,
        **{f"turn {t}": t for t in turn_ids(db, thread_id)},
    }
    database = found(database_files(data), tokens)
    assert set(database) == set(tokens)
    assert set(found([data / "traces"], {**tokens, "thread_id": thread_id})) == {
        *tokens,
        "thread_id",
    }
    assert found(under(data / "traces" / "model_calls"), wanted)

    deleted_at = len(caplog.records)
    later = datetime.now(UTC) + timedelta(days=400)
    assert harvest.expire_job_threads(later, db_path=db) == [thread_id]

    assert conversations.get_thread(thread_id, db_path=db) is None
    assert found(everything(data), wanted) == {}
    assert [k for k, v in tokens.items() if v in app_log(caplog)] == []
    assert [k for k, v in wanted.items() if v in app_log(caplog, deleted_at)] == []


def test_a_deleted_chat_with_a_finished_video_leaves_nothing(
    app, db, data, caplog, video_engine, ffmpeg
):
    caplog.set_level(logging.INFO)
    client, _ = app
    thread_id = new_thread(client)
    description, turn = token("video"), token("turn")
    worker = media_jobs.Worker(None, video_engine.video, db_path=db)
    worker.ffmpeg = ffmpeg.path
    worker.start()
    try:
        job, _ = worker.add_video(thread_id, turn, f"an otter, {description}", 4)
        until(lambda: media_jobs.get(job.id, db_path=db).state == "done", "the video")
    finally:
        worker.stop()
    video = media_jobs.get(job.id, db_path=db).attachment_id
    wanted = {
        "video": description,
        "thread_id": thread_id,
        f"turn {turn}": turn,
        f"turn {job.id}": job.id,
        f"picture {video}": video,
    }
    # before the delete: the description in the database, the video beside it, and
    # nothing of the pieces left
    assert set(found(database_files(data), {"video": description})) == {"video"}
    assert found([data / "attachments"], {"video": video}) == {
        "video": [str(data / "attachments" / thread_id / video)]
    }
    assert list((data / media_jobs.SCRATCH).iterdir()) == []

    deleted_at = len(caplog.records)
    assert delete(client, thread_id, "discard").status_code == 204
    until(lambda: not workers(), "the workers to end")

    assert gone(client, db, thread_id)
    assert media_jobs.of_thread(thread_id, db_path=db) == []
    assert_nothing_left(data, wanted, caplog, deleted_at)
