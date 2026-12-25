"""What the web app reads from the turn engine: each turn of a thread with how it
stopped (`engine.turns`), and the closing sentence of a turn that did not end normally
tagged on its ``delta``, so the screen can say it in its own words.

The model is scripted (tests/fake_model_server.py); every test has its own database.
"""

from types import SimpleNamespace

import httpx
import pytest
from fake_model_server import Stalled, final, overflow, piece, reply, tool_call

from assistant.agent import between_turns, engine, honesty, security
from assistant.conversations import record
from assistant.models import gateway
from assistant.tools import registry, store
from assistant.tools.tool import ToolResult

THREAD = "thread-web"
SEP = engine.SHOWN_SEPARATOR
ADD = tool_call("calculate", {"expression": "2+2"})

# How each sentence of ENDINGS is reached, after a first step that asked for a tool.
ENDING_SCRIPTS = {
    "repeat": lambda: [final(tool_calls=[ADD])] * 2,
    "time": lambda: [Stalled()],
    "cut_off": lambda: [reply("Four, and then", done_reason="length")],
    "empty": lambda: [reply(""), reply("")],
    "context_overflow": lambda: [overflow(17_000, 16_384)],
    "model_error": lambda: [httpx.ReadTimeout("slow")],
    "model_in_use": lambda: [gateway.NotRunning("in_use", "another Splash")],
    "model_missing": lambda: [gateway.NotRunning("missing", "no file")],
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


def text_of(each):
    """The text a turn read back showed: its text parts, one after another."""
    return SEP.join(part["text"] for part in each["parts"] if part["type"] == "text")


def history_from_turns(db):
    """`history` rebuilt from `turns` by the engine's own rule for the closing
    sentence: the two must always agree."""
    messages = []
    for each in engine.turns(THREAD, db_path=db):
        messages.append({"role": "user", "content": each["user"]})
        text = text_of(each)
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
        "user_attachments": [],
        "parts": [{"type": "text", "text": "Hello there."}],
        "reply_attachments": [],
        "stopped": None,
        "ending": None,
        "sources": [],
    }
    assert second["user"] == "2+2?" and second["stopped"] == "cut_off"
    assert second["ending"] is None  # a sentence of `ENDINGS` is the screen's own
    # replies that follow one another, a look-up between them, are one text part
    assert second["parts"] == [
        {"type": "text", "text": f"Let me work it out.{SEP}Four, and then"}
    ]
    assert second["turn_id"] != first["turn_id"]
    # the deltas the screen keeps, glued, are exactly the answer read back
    assert shown(plain) == text_of(first)
    assert shown(cut) == text_of(second)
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
    assert (text_of(only), only["stopped"]) == ("Rain until noon, ", "cancelled")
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
    assert text_of(only) == shown(events)
    assert engine.ENDINGS[stopped] not in text_of(only)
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
    held = between_turns.thread_lock(THREAD)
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
    assert text_of(only) == f"Done! Reminder set.{SEP}{honesty.CORRECTION}"
    assert text_of(only) == shown(events)
    assert only["stopped"] is None


# ---------- a question read back, and what became of it ----------


def add(time):
    return tool_call(
        "add_reminder",
        {"text": "Submit the receipt", "date": "2024-05-16", "time": time},
    )


def decisions(db):
    """Each question of the thread read back, in order, as (its outcome, its
    request id)."""
    return [
        (part["outcome"], part["decision"]["request_id"])
        for each in engine.turns(THREAD, db_path=db)
        for part in each["parts"]
        if part["type"] == "decision"
    ]


def outcomes(db):
    return [outcome for outcome, _ in decisions(db)]


def answer(db, approved):
    request_id = engine.pending_approval(THREAD, db_path=db)["request_id"]
    return list(engine.resolve_approval(THREAD, request_id, approved, db_path=db))


def test_a_question_reads_back_in_place_between_the_texts_around_it(model_server, db):
    model_server.script(
        piece("Let me add it.") + final(tool_calls=[add("16:00")]),
        reply("Added it."),  # the reply after the yes: held back, then dropped
    )
    paused = turn(db, "Remind me Thursday at four to submit the receipt.")
    decision = paused[-1].data["decision"]

    [waiting] = engine.turns(THREAD, db_path=db)
    assert waiting["parts"] == [
        {"type": "text", "text": "Let me add it."},
        {
            "type": "decision",
            "decision": decision,
            "outcome": "waiting",
            "undo": None,
        },
    ]
    assert waiting["stopped"] is None  # the app reads it as needs_decision

    answer(db, True)

    # the receipt is the confirmation: no text after the card, never the fact line
    [done_turn] = engine.turns(THREAD, db_path=db)
    assert done_turn["parts"] == [
        {"type": "text", "text": "Let me add it."},
        {"type": "decision", "decision": decision, "outcome": "done", "undo": None},
    ]
    assert len(model_server.chats) == 2
    assert decision["rows"] == [
        {"label": "Reminder", "value": "Submit the receipt", "was": None},
        {
            "label": "When",
            "value": "Thursday, May 16 at 4:00 PM",
            "was": None,
            "said": "tomorrow at 4 PM",
        },
    ]


def test_a_no_reads_back_declined(model_server, db):
    model_server.script(final(tool_calls=[add("16:00")]), reply("Okay."))
    turn(db, "Remind me Thursday at four.")

    answer(db, False)

    assert outcomes(db) == ["declined"]


def test_a_change_that_failed_reads_back_failed(model_server, db, monkeypatch):
    monkeypatch.setattr(
        registry, "run", lambda name, args: ToolResult("Error: disk full", failed=True)
    )
    model_server.script(final(tool_calls=[add("16:00")]), reply("It failed."))
    turn(db, "Remind me Thursday at four.")

    answer(db, True)

    assert outcomes(db) == ["failed"]


def test_a_yes_with_no_result_is_doing_then_uncertain_once_the_chat_moves_on(
    model_server, db
):
    model_server.script(final(tool_calls=[add("16:00")]), reply("Hello."))
    turn(db, "Remind me Thursday at four.")
    waiting = engine.pending_approval(THREAD, db_path=db)
    # the process stopped between the yes and the change's result
    record.append_note(
        THREAD,
        waiting["request_id"].split(":")[0],
        "approval_granted",
        {"request_id": waiting["request_id"]},
        db_path=db,
    )
    assert outcomes(db) == ["doing"]

    turn(db, "hello")

    assert outcomes(db) == ["uncertain"]


def test_a_message_instead_of_an_answer_leaves_it_or_replaces_it(model_server, db):
    model_server.script(
        final(tool_calls=[add("16:00")]),
        reply("Your day is free."),  # a message about something else
        final(tool_calls=[add("16:00")]),
        final(tool_calls=[add("17:00")]),  # a correction: asked again
    )
    turn(db, "Remind me Thursday at four to submit the receipt.")
    turn(db, "what's on today?")
    assert outcomes(db) == ["left"]

    turn(db, "Remind me Thursday at four to submit the receipt.")
    turn(db, "Actually, make it five.")

    (_, left), (replaced, first), (waiting, second) = decisions(db)
    assert (replaced, waiting) == ("replaced", "waiting")
    [latest] = [
        part["decision"]
        for part in engine.turns(THREAD, db_path=db)[-1]["parts"]
        if part["type"] == "decision"
    ]
    assert latest["replaces"] == first and latest["request_id"] == second
    assert left != first


def test_a_question_reads_back_as_it_was_asked_when_what_it_names_has_gone(
    model_server, db
):
    with store.temporary_database() as conn:
        conn.execute(
            "INSERT INTO reminders (text,date,time) VALUES ('Pay rent','2024-05-20',NULL)"
        )
        model_server.script(
            final(tool_calls=[tool_call("delete_reminder", {"reminder_id": 1})])
        )
        asked = turn(db, "delete my rent reminder")[-1].data["decision"]
        conn.execute("DELETE FROM reminders")

        [only] = engine.turns(THREAD, db_path=db)

    assert asked["rows"] == [
        {"label": "Reminder", "value": "Pay rent", "was": None},
        {"label": "When", "value": "Monday, May 20", "was": None, "said": "Monday"},
    ]
    assert only["parts"] == [
        {"type": "decision", "decision": asked, "outcome": "waiting", "undo": None}
    ]
    assert engine.pending_approval(THREAD, db_path=db)["decision"] == asked


def test_a_question_kept_without_its_words_reads_back_with_them(db):
    turn_id = record.new_turn_id()
    record.append_user(THREAD, turn_id, "remind me", surface="web", db_path=db)
    reply_entry = record.append_assistant(
        THREAD,
        turn_id,
        "",
        requests=[
            {
                "name": "add_reminder",
                "arguments": {"text": "Pay rent", "date": "2024-05-20"},
            }
        ],
        stop_reason="stop",
        db_path=db,
    )
    request_id = reply_entry.payload["requests"][0]["id"]
    record.append_note(
        THREAD, turn_id, "approval_requested", {"request_id": request_id}, db_path=db
    )

    [only] = engine.turns(THREAD, db_path=db)

    [part] = only["parts"]
    assert part["outcome"] == "waiting"
    assert part["decision"]["request_id"] == request_id
    assert part["decision"]["title"] == "Add this reminder?"
    assert part["decision"]["rows"][1] == {
        "label": "When",
        "value": "Monday, May 20",
        "was": None,
        "said": "Monday",
    }
    assert engine.pending_approval(THREAD, db_path=db)["decision"] == part["decision"]


# ---------- reading ahead what a web turn sends ----------


@pytest.mark.parametrize("thread_id", [None, THREAD])
def test_a_read_ahead_with_limited_tools_leads_a_turn_with_the_same_limit(
    model_server, db, thread_id
):
    """A surface whose turns are limited to some tools reads ahead with the same
    limit: both send the menu of every turn, so what was read ahead serves the turn."""
    web = engine.Settings(tools=("list_events", "calculate", "list_reminders"))
    model_server.script(*[reply("Hello.")] * 3)
    if thread_id:  # and another chat after it, so the model no longer holds this one
        for chat, text in [(THREAD, "hi"), ("another", "hello")]:
            list(engine.run_turn(chat, text, surface="web", settings=web, db_path=db))

    assert engine.read_ahead(thread_id, settings=web, db_path=db) is True

    ahead = model_server.chats[-1]
    list(engine.run_turn(THREAD, "2+2?", surface="web", settings=web, db_path=db))
    answering = model_server.chats[-1]
    assert (ahead.purpose, answering.purpose) == ("read_ahead", "agent_step")
    assert ahead.json["tools"] == answering.json["tools"] == registry.menu()
    read, sent = ahead.json["messages"], answering.json["messages"]
    assert len(sent) == len(read) + 1 and sent[: len(read)] == read
