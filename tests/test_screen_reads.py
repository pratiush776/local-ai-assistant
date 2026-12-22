"""How many times a turn calls a read function of the chat's record
(`assistant.conversations.record`), for three kinds of turn: an ordinary turn in a
chat that was shown nothing, up to its first model call; a turn in a chat with a list on its
screen, up to its first model call; a turn whose first reply asks for a list, to its
end. Each count is pinned exactly: a change that reads the record more often on the
way to the first word of a reply shows up here.

Reminders is the list (`list_reminders`, a store of the test's); the model is scripted.
"""

from collections import Counter

import pytest
from fake_model_server import final, reply, tool_call

from assistant.agent import engine
from assistant.conversations import record
from assistant.conversations import store as conversations
from assistant.tools import store

TODAY = "2026-12-04"
READS = (
    "entries",
    "turn_entries",
    "latest_note",
    "unanswered_requests",
    "messages",
    "stats",
)


@pytest.fixture(autouse=True)
def reminders(tmp_path, monkeypatch):
    """Today is `TODAY`; the reminders are a store of the test's, with two due today."""
    monkeypatch.setenv("ASSISTANT_TODAY", TODAY)
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "assistant.db")
    monkeypatch.setattr(store, "CALENDAR_SEED", tmp_path / "no-seed.json")
    monkeypatch.setattr(store, "_db_ready", False)
    store.ensure_ready()
    with store.connect() as conn:
        for text in ("Pay rent", "Call the bank"):
            conn.execute(
                "INSERT INTO reminders (text,date,time,done) VALUES (?,?,?,?)",
                (text, TODAY, None, 0),
            )


@pytest.fixture
def db(tmp_path):
    return tmp_path / "app.db"


@pytest.fixture
def thread(db):
    return conversations.create_thread(db_path=db)


@pytest.fixture
def reads(monkeypatch):
    """Every call into a read function of the record, counted by name."""
    counted: Counter = Counter()
    for name in READS:
        real = getattr(record, name)

        def counting(*args, _name=name, _real=real, **kwargs):
            counted[_name] += 1
            return _real(*args, **kwargs)

        monkeypatch.setattr(record, name, counting)
    return counted


def turn(thread, db, text):
    return list(engine.run_turn(thread, text, surface="web", db_path=db))


def until_the_first_call(model_server, reads):
    """The script of a turn's first call: the reads so far are kept, then it answers."""
    kept: list[Counter] = []

    def first(seen):
        kept.append(Counter(reads))
        return reply("Hello.")

    model_server.script(first)
    return kept


def list_shown(model_server, thread, db):
    """A turn that shows today's reminders, and the model's answer after it."""
    model_server.script(
        final(tool_calls=[tool_call("list_reminders", {"date": TODAY})]),
        reply("The bank comes first."),
    )
    events = turn(thread, db, "what are my reminders today?")
    assert [e.data["app"] for e in events if e.kind == "show"] == ["reminders"]


def test_an_ordinary_turn_in_a_chat_that_was_shown_nothing(
    model_server, thread, db, reads
):
    kept = until_the_first_call(model_server, reads)
    turn(thread, db, "hello")
    [counted] = kept
    assert sum(counted.values()) == 8, counted


def test_a_turn_in_a_chat_with_a_list_on_its_screen(model_server, thread, db, reads):
    list_shown(model_server, thread, db)
    reads.clear()
    kept = until_the_first_call(model_server, reads)
    turn(thread, db, "thanks")
    [counted] = kept
    assert sum(counted.values()) == 8, counted


def test_a_turn_whose_first_reply_asks_for_a_list(model_server, thread, db, reads):
    list_shown(model_server, thread, db)
    # two answering calls: the one that asks for the list, and the one after it; one read
    # of what its request is settled against; and two for the turn's sources (the numbers
    # the chat has given, and what it kept)
    assert sum(reads.values()) == 25, reads
