"""What is still open, brought up in front of the first message of a chat
(`assistant.still_open`): when, which, in what words, and what becomes of the line. The
vectors are the test's, and the model is scripted."""

import threading
from datetime import UTC, date, datetime, timedelta

import numpy as np
import pytest
from fake_model_server import reply
from kept_note import keep

from assistant import knowledge_view, meeting, owner, still_open, volatile
from assistant.agent import engine, security
from assistant.api import profile
from assistant.context import builder
from assistant.conversations import record, store
from assistant.memory import store as memory
from assistant.owner import store as owner_store
from assistant.spaces import store as spaces
from assistant.today import chat_context
from assistant.tools import registry
from assistant.tools.tool import ToolResult

FREE, BUSY = "I have nothing to do.", "How do I poach an egg?"
PICKED = "Let's talk about this: Redo the CV."


def direction(text):
    """What is said with nothing in mind lies one way, everything else the other."""
    if text in (*still_open.ROOM, FREE):
        return [2.0, 0.0]
    return [0.0, 3.0]


@pytest.fixture(autouse=True)
def asked(monkeypatch):
    """The texts that were given a vector, call by call."""
    calls = []

    def embed(texts, task_prefix, **_):
        calls.append((task_prefix, texts))
        if task_prefix == "classification":
            return np.array([direction(text) for text in texts])
        return np.ones((len(texts), 768))

    still_open._examples.cache_clear()
    monkeypatch.setattr(still_open.rag, "embed", embed)
    monkeypatch.setattr(memory, "embed", embed)
    monkeypatch.setattr(security, "known_contacts", lambda: frozenset())
    yield calls
    still_open._examples.cache_clear()


def compared(asked):
    return [texts for prefix, texts in asked if prefix == "classification"]


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "app.db"
    profile.prepare(path)
    yield path
    owner.close(path)


@pytest.fixture
def open_note(monkeypatch, db):
    """`open_note(text, days=)`: something left open that many days ago."""
    now = record._now

    def make(text, *, days=0, kind="open"):
        at = (datetime.now(UTC) - timedelta(days=days)).isoformat()
        monkeypatch.setattr(record, "_now", lambda: at)
        note = keep(db, text, kind)
        monkeypatch.setattr(record, "_now", now)
        return note

    return make


def was_offered(db, note, *, days):
    """A chat that began with it that many days ago."""
    thread_id = store.create_thread(db_path=db)
    at = (datetime.now(UTC) - timedelta(days=days)).isoformat()
    data = {"text": f"… {note['text']} …", "closing": False, "offered": note["id"]}
    where = {"now": at, "db_path": db}
    turn_id = record.new_turn_id()
    record.append_user(thread_id, turn_id, "Hi.", surface="web", **where)
    record.append_note(thread_id, turn_id, builder.NOTEPAD, data, **where)
    return thread_id


def offered(db, said=FREE, thread_id=None):
    found = still_open.offer(thread_id, said, db_path=db)
    return found and found["offered"]


# ---------- whether there is room ----------


def test_it_is_offered_where_there_is_room_and_nowhere_else(db, open_note, asked):
    note = open_note("Redo\nthe CV.")
    asked.clear()
    assert still_open.offer(None, f" {FREE} ", db_path=db) == {
        "text": "They have time now. Earlier today they said this is still open: "
        "Redo the CV. Offer it in one sentence",
        "closing": False,
        "offered": note["id"],
    }
    assert offered(db, BUSY) is None
    # the examples once, and each message
    examples = [*still_open.ROOM, *still_open.ELSE]
    assert compared(asked) == [[FREE], examples, [BUSY]]


@pytest.mark.parametrize(("lead", "room"), [(0.039, False), (0.041, True)])
def test_the_lead_has_to_be_above_the_mark(monkeypatch, lead, room):
    monkeypatch.setattr(still_open, "_lead", lambda _said: lead)
    assert still_open._room("…") is room


def test_the_lead_is_of_the_two_nearest_on_each_side(monkeypatch):
    """The message lies along the first axis: a text's own first number is its cosine."""
    near = dict.fromkeys((*still_open.ROOM, *still_open.ELSE), -1.0)
    near |= {still_open.ROOM[3]: 0.9, still_open.ROOM[5]: 0.7}
    near |= {still_open.ELSE[0]: 0.6, still_open.ELSE[17]: 0.4, FREE: 1.0}

    def embed(texts, _prefix):
        return np.array([[5 * near[t], 5 * (1 - near[t] ** 2) ** 0.5] for t in texts])

    monkeypatch.setattr(still_open.rag, "embed", embed)
    assert still_open._lead(FREE) == pytest.approx(0.8 - 0.5)


def test_when_it_can_not_be_told_there_is_no_line_and_it_is_logged(
    db, open_note, monkeypatch, caplog
):
    note = open_note("Redo the CV")
    embed = still_open.rag.embed
    monkeypatch.setattr(still_open.rag, "embed", lambda *_, **__: 1 / 0)
    assert offered(db) is None
    assert "could not be told" in caplog.text and FREE not in caplog.text
    monkeypatch.setattr(still_open.rag, "embed", embed)
    assert offered(db) == note["id"]


def test_the_message_does_not_wait_for_a_model_that_hangs(db, open_note, monkeypatch):
    open_note("Redo the CV")
    late = threading.Event()
    monkeypatch.setattr(still_open, "WAIT_SECONDS", 0.05)
    monkeypatch.setattr(still_open, "_lead", lambda _said: late.wait(5) and 1.0)
    try:
        assert offered(db) is None
        assert not late.is_set()
    finally:
        late.set()


# ---------- when it is not asked for ----------


@pytest.mark.parametrize(
    "said",
    ["", "  ", "x" * 201, "Let's talk about this: Call the bank."],
)
def test_not_for_a_message_with_something_in_it(db, open_note, asked, said):
    open_note("Redo the CV")
    assert offered(db, said) is None
    assert compared(asked) == []


def test_a_message_of_the_most_characters_is_still_looked_at(db, open_note, asked):
    open_note("Redo the CV")
    offered(db, "x" * 200)
    assert ["x" * 200] in compared(asked)


@pytest.mark.parametrize("case", ["later", "meeting", "private", "nothing open"])
def test_only_at_the_beginning_of_an_ordinary_chat(
    db, open_note, asked, tmp_path, case
):
    note = open_note("Redo the CV", kind="mind" if case == "nothing open" else "open")
    thread_id = store.create_thread(db_path=db)
    if case == "meeting":
        thread_id, _ = meeting.begin(db)
    if case == "later":
        assert offered(db, thread_id=thread_id) == note["id"]
        asked.clear()
        turn_id = record.new_turn_id()
        record.append_user(thread_id, turn_id, "Hi.", surface="web", db_path=db)
    if case == "private":
        token = volatile.current.set(volatile.Privacy(tmp_path))
    try:
        assert offered(db, thread_id=thread_id) is None
        assert offered(db, PICKED, thread_id) is None
    finally:
        if case == "private":
            volatile.current.reset(token)
    assert compared(asked) == []


def test_without_a_personal_app_nothing_is_open(tmp_path, asked):
    path = tmp_path / "other.db"
    assert offered(path, thread_id=store.create_thread(db_path=path)) is None
    assert compared(asked) == []


# ---------- which one ----------


def test_one_that_never_was_comes_first_and_of_those_the_newest(db, open_note):
    old, new = open_note("Redo the CV", days=9), open_note("Call the bank", days=1)
    last_week = open_note("Whittle")
    was_offered(db, last_week, days=7)
    assert offered(db) == new["id"]
    was_offered(db, new, days=1)
    assert offered(db) == old["id"]
    was_offered(db, old, days=2.9)
    assert offered(db) == last_week["id"]


def test_else_the_one_that_was_the_longest_ago(db, open_note):
    one, other = open_note("Redo the CV"), open_note("Call the bank")
    was_offered(db, one, days=9)
    was_offered(db, one, days=4)
    was_offered(db, other, days=5)
    assert offered(db) == other["id"]


def test_none_that_was_offered_in_the_last_three_days(db, open_note, asked):
    note = open_note("Redo the CV")
    was_offered(db, note, days=2.9)
    assert offered(db) is None
    assert compared(asked) == []


# ---------- one they picked themselves ----------


@pytest.mark.parametrize("words", ["Redo the CV", "Redo\nthe CV.", "y" * 250])
def test_one_they_picked_is_begun_with_a_question(db, open_note, asked, words):
    open_note("Call the bank")
    note = open_note(words)
    asked.clear()
    # as the page writes it (`web/src/core/stillOpen.ts`)
    said = f"Let's talk about this: {words.rstrip('.')}."
    assert still_open.offer(None, said, db_path=db) == {
        "text": still_open.PICKED,
        "closing": False,
        "offered": note["id"],
    }
    assert asked == []


def test_one_they_picked_is_left_alone_for_a_while_after(db, open_note, model_server):
    old, new = open_note("Call the bank", days=2), open_note("Redo the CV")
    model_server.script(reply("What job is it for?"))
    assert lines(db, turn(db, PICKED))[0]["offered"] == new["id"]
    read = model_server.chats[-1].json["messages"][-1]["content"]
    assert read.endswith(f"typed. {still_open.PICKED}]\n{PICKED}")
    assert offered(db) == old["id"]


# ---------- its words ----------


@pytest.mark.parametrize(
    ("day", "words"),
    [
        ("2026-12-23", "Earlier today"),
        ("2026-12-22", "Yesterday"),
        ("2026-12-21", "On Monday"),
        ("2026-12-17", "On Thursday"),
        ("2026-12-16", "On December 16"),
        ("2025-12-12", "On December 12, 2025"),
    ],
)
def test_the_day_they_said_it(monkeypatch, day, words):
    monkeypatch.setenv("ASSISTANT_TODAY", "2026-12-23")
    assert still_open._when(date.fromisoformat(day)) == words


# ---------- in a turn ----------


def turn(db, text=FREE, **how):
    """The first message of a chat, answered; the chat."""
    thread_id = how.pop("thread_id", None) or store.create_thread(db_path=db)
    list(engine.run_turn(thread_id, text, db_path=db, **{"surface": "web", **how}))
    return thread_id


def lines(db, thread_id):
    return [
        entry.payload["data"]
        for entry in record.entries(thread_id, db_path=db)
        if entry.kind == record.NOTE and entry.payload["what"] == builder.NOTEPAD
    ]


def test_the_model_reads_it_in_front_of_the_message(db, open_note, model_server):
    note = open_note("Redo the CV")
    model_server.script(reply("How about that CV?"), reply("Fine."))
    thread_id = turn(db)
    read = model_server.chats[-1].json["messages"][-1]["content"]
    line = "They have time now. Earlier today they said this is still open: Redo the CV"
    assert read.endswith(f"typed. {line}. Offer it in one sentence]\n{FREE}")
    assert [each["offered"] for each in lines(db, thread_id)] == [note["id"]]

    turn(db, thread_id=thread_id)
    assert len(lines(db, thread_id)) == 1


@pytest.mark.parametrize("case", ["a job", "a first step", "selected", "code answers"])
def test_a_turn_with_something_beside_the_words_does_not_ask(
    db, open_note, model_server, monkeypatch, case
):
    open_note("Redo the CV")
    monkeypatch.setattr(still_open, "_room", lambda _said: True)
    monkeypatch.setattr(registry, "run", lambda *_: ToolResult("Nothing."))
    text, how = FREE, {}
    if case == "a job":
        how = {"surface": "job:morning"}
    elif case == "a first step":
        how = {
            "requests": [{"name": "list_events", "arguments": {"date": "2024-05-16"}}]
        }
    elif case == "selected":
        how = {
            "screen": chat_context.Selection(
                app="today", view="a" * 64, kind="finding", indices=[0]
            )
        }
    else:
        text = "forget that memory"
        how = {"settings": engine.Settings(personal=True)}
    model_server.script(*[reply("Fine.")] * 2)
    assert lines(db, turn(db, text, **how)) == []


# ---------- erased is erased ----------


@pytest.mark.parametrize(
    ("how", "stays"),
    [
        ("forget", False),
        ("edit", False),
        ("undo", False),
        ("Knowledge erases", False),
        ("Knowledge corrects", False),
        ("ticked off", True),
        ("settled", True),
        ("filed", True),
    ],
)
def test_the_line_goes_with_the_words_but_not_when_it_is_settled(
    db, open_note, how, stays
):
    note, other = open_note("Redo the CV"), open_note("Call the bank")
    one, two = was_offered(db, note, days=5), was_offered(db, note, days=1)
    kept = was_offered(db, other, days=1)

    def act(action, **more):
        body = {"revision": note["revision"], "action": action, **more}
        owner.act(db, note["id"], body)

    if how == "forget":
        act("forget")
    elif how == "edit":
        act("edit", text="Redo the CV and the letter")
    elif how == "undo":
        owner.untell(db, note["thread_id"], {note["turn_id"]}, mark=True)
    elif how == "Knowledge erases":
        knowledge_view.Knowledge(db).act(note["memory_id"], "erase")
    elif how == "Knowledge corrects":
        knowledge_view.Knowledge(db).act(note["memory_id"], "correct", "Redo it all")
    elif how == "ticked off":
        act("done")
    elif how == "filed":
        space = spaces.make("Work", "", path=db)
        act("link", space_id=f"space-{space.id}")
    else:
        with owner_store.write(db) as con:
            owner_store.remove(con, note)

    assert [bool(lines(db, chat)) for chat in (one, two)] == [stays] * 2
    assert len(lines(db, kept)) == 1


def test_it_is_one_transaction(db, open_note, monkeypatch):
    note = open_note("Redo the CV")
    chat = was_offered(db, note, days=1)
    monkeypatch.setattr(owner_store, "remove", lambda *_: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        owner.act(db, note["id"], {"revision": note["revision"], "action": "forget"})
    assert len(lines(db, chat)) == 1
