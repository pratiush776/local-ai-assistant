"""What the web app reads from the turn engine: each turn of a thread with how it
stopped (`engine.turns`), and the closing sentence of a turn that did not end normally
tagged on its ``delta``, so the screen can say it in its own words.

The model is scripted (tests/fake_model_server.py); every test has its own database.
"""

from types import SimpleNamespace

import httpx
import pytest
from fake_model_server import Stalled, final, overflow, piece, reply, tool_call

from assistant.agent import engine, honesty, security
from assistant.conversations import record
from assistant.tools import registry
from assistant.tools.tool import ToolResult

THREAD = "thread-web"
SEP = engine.SHOWN_SEPARATOR
ADD = tool_call("calculate", {"expression": "2+2"})

# How each sentence of ENDINGS is reached, after a first step that asked for a tool.
ENDING_SCRIPTS = {
    "repeat": lambda: [final(tool_calls=[ADD])],
    "time": lambda: [Stalled()],
    "cut_off": lambda: [reply("Four, and then", done_reason="length")],
    "empty": lambda: [reply(""), reply("")],
    "context_overflow": lambda: [overflow(17_000, 16_384)],
    "model_error": lambda: [httpx.ReadTimeout("slow")],
}


@pytest.fixture
def db(tmp_path):
    return tmp_path / "app.db"


@pytest.fixture(autouse=True)
def ran(monkeypatch):
    """Every tool returns "<name> ok"; nobody is a contact."""
    state = SimpleNamespace(calls=[])

    def execute(name, args):
        state.calls.append((name, args))
        return ToolResult(f"{name} ok")

    monkeypatch.setattr(registry, "run", execute)
    monkeypatch.setattr(security, "known_contacts", lambda: frozenset())
    return state


def turn(db, text, **settings):
    return list(
        engine.run_turn(
            THREAD,
            text,
            surface="web",
            settings=engine.Settings(**settings),
            db_path=db,
        )
    )


def deltas(events):
    return [e for e in events if e.kind == "delta"]


def shown(events):
    """What the screen draws: the deltas without the closing sentence."""
    return "".join(e.text for e in deltas(events) if not e.data.get("ending"))


def done(events):
    [ending] = [e for e in events if e.kind == "done"]
    return ending


def history_from_turns(db):
    """`history` rebuilt from `turns` by the engine's own rule for the closing
    sentence: the two must always agree."""
    messages = []
    for each in engine.turns(THREAD, db_path=db):
        messages.append({"role": "user", "content": each["user"]})
        text = each["answer"]
        sentence = engine.ENDINGS.get(each["stopped"] or "")
        if sentence:
            text += engine._ending(sentence, shown=bool(text))
        if text:
            messages.append({"role": "assistant", "content": text})
    return messages


# ---------- engine.turns ----------


def test_turns_reads_each_turn_with_its_answer_and_how_it_stopped(model_server, db):
    model_server.script(
        reply(pieces=["Hello ", "there."]),
        piece("Let me work it out.") + final(tool_calls=[ADD]),
        reply("Four, and then", done_reason="length"),
    )

    plain = turn(db, "hi")
    cut = turn(db, "2+2?")

    first, second = engine.turns(THREAD, db_path=db)
    entries = record.entries(THREAD, db_path=db)
    assert first == {
        "turn_id": entries[0].turn_id,
        "user": "hi",
        "answer": "Hello there.",
        "stopped": None,
    }
    assert second["user"] == "2+2?" and second["stopped"] == "cut_off"
    assert second["answer"] == f"Let me work it out.{SEP}Four, and then"
    assert second["turn_id"] != first["turn_id"]
    # the deltas the screen keeps, glued, are exactly the answer read back
    assert shown(plain) == first["answer"]
    assert shown(cut) == second["answer"]
    # history is unchanged: the sentence is still in it
    assert engine.history(THREAD, db_path=db) == [
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": "Hello there."},
        {"role": "user", "content": "2+2?"},
        {
            "role": "assistant",
            "content": f"Let me work it out.{SEP}Four, and then"
            f"{SEP}⚠️ {engine.ENDINGS['cut_off']}",
        },
    ]
    assert history_from_turns(db) == engine.history(THREAD, db_path=db)


def test_turns_of_an_unknown_thread_is_empty(db):
    assert engine.turns("no-such-thread", db_path=db) == []


def test_a_turn_stopped_by_the_user_reads_back_as_cancelled(model_server, db):
    stalled = Stalled(before=piece("Rain until noon, "))
    model_server.script(stalled)
    events = engine.run_turn(THREAD, "the forecast?", surface="web", db_path=db)
    assert next(events).text == "Rain until noon, "
    assert engine.cancel(THREAD)
    rest = list(events)

    assert done(rest).data["stopped"] == "cancelled"
    [only] = engine.turns(THREAD, db_path=db)
    assert (only["answer"], only["stopped"]) == ("Rain until noon, ", "cancelled")
    assert history_from_turns(db) == engine.history(THREAD, db_path=db)


@pytest.mark.parametrize("lead", ["Let me work it out.", ""])
@pytest.mark.parametrize("stopped", sorted(ENDING_SCRIPTS))
def test_turns_and_history_agree_for_every_ending(model_server, db, stopped, lead):
    first = (piece(lead) if lead else b"") + final(tool_calls=[ADD])
    model_server.script(first, *ENDING_SCRIPTS[stopped]())

    events = turn(db, "2+2?", turn_seconds=0.5)

    assert done(events).data["stopped"] == stopped
    [only] = engine.turns(THREAD, db_path=db)
    assert only["stopped"] == stopped
    assert only["answer"] == shown(events)
    assert engine.ENDINGS[stopped] not in only["answer"]
    assert history_from_turns(db) == engine.history(THREAD, db_path=db)


# ---------- the closing sentence is tagged ----------


@pytest.mark.parametrize("stopped", sorted(ENDING_SCRIPTS))
def test_every_closing_sentence_the_engine_emits_is_tagged(model_server, db, stopped):
    model_server.script(
        piece("Let me work it out.") + final(tool_calls=[ADD]),
        *ENDING_SCRIPTS[stopped](),
    )

    events = turn(db, "2+2?", turn_seconds=0.5)

    sentence = engine.ENDINGS[stopped]
    tagged = [e for e in deltas(events) if e.data.get("ending")]
    assert [e.text for e in tagged] == [f"{SEP}⚠️ {sentence}"]
    assert tagged[0].data == {"ending": True}
    # every other delta is the answer, untagged, and the text and order are unchanged
    assert all(e.data == {} for e in deltas(events) if e not in tagged)
    assert deltas(events)[-1] is tagged[0]
    assert (
        "".join(e.text for e in deltas(events))
        == engine.history(THREAD, db_path=db)[-1]["content"]
    )


def test_the_busy_sentence_is_tagged_and_nothing_is_recorded(db):
    held = engine._thread_lock(THREAD)
    held.acquire()
    try:
        events = turn(db, "and my calendar?", turn_seconds=0.1)
    finally:
        held.release()

    assert [(e.text, e.data) for e in deltas(events)] == [
        (engine.ENDINGS["busy"], {"ending": True})
    ]
    assert done(events).data["stopped"] == "busy"
    assert engine.turns(THREAD, db_path=db) == []


def test_the_honesty_correction_is_part_of_the_answer_not_a_closing_sentence(
    model_server, db
):
    model_server.script(reply("Done! Reminder set."))

    events = turn(db, "remind me to buy milk")

    correction = deltas(events)[-1]
    assert correction.text == SEP + honesty.CORRECTION
    assert correction.data == {}
    [only] = engine.turns(THREAD, db_path=db)
    assert only["answer"] == f"Done! Reminder set.{SEP}{honesty.CORRECTION}"
    assert only["answer"] == shown(events)
    assert only["stopped"] is None


# ---------- reading ahead what a web turn sends ----------


@pytest.mark.parametrize("thread_id", [None, THREAD])
def test_a_read_ahead_with_limited_tools_leads_a_turn_with_the_same_limit(
    model_server, db, thread_id
):
    """A surface whose turns are limited to some tools reads ahead with the same
    limit. A read-ahead that sent the whole menu would share only the top of the
    request with its turns: the model would read the rest again at the user's
    message."""
    web = engine.Settings(tools=("list_events", "calculate", "list_reminders"))
    model_server.script(reply("Hello."), reply("Ok", done_reason="length"), reply("4."))
    if thread_id:
        list(engine.run_turn(THREAD, "hi", surface="web", settings=web, db_path=db))

    assert engine.read_ahead(thread_id, settings=web, db_path=db) is True

    ahead = model_server.chats[-1]
    list(engine.run_turn(THREAD, "2+2?", surface="web", settings=web, db_path=db))
    answering = model_server.chats[-1]
    assert (ahead.purpose, answering.purpose) == ("read_ahead", "agent_step")
    assert ahead.json["tools"] == answering.json["tools"] == registry.menu(web.tools)
    read, sent = ahead.json["messages"], answering.json["messages"]
    assert len(sent) == len(read) + 1 and sent[: len(read)] == read
