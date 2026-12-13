"""The turn loop's guards, endings and cost reports, end to end through the gateway.

Like tests/test_turn_engine.py: every test runs `engine.run_turn` /
`engine.resolve_approval` against the scripted model server with a scratch database,
tools stubbed where a test needs a fixed result. What is pinned here: the tool scope
reaches a write before any approval; the warning a sensitive tool carries after a
stranger's text (an invitation among the user's events too, never their own events) was
read, at the decision, across an approval and a restart; sources
without duplicates; how a turn ends when the request does not fit, the model fails or
the loop's own code breaks; what the model is told about the date; and the cost a pause
and the part after it report. No model, no network.
"""

from dataclasses import replace
from types import SimpleNamespace

import httpx
import pytest
from fake_model_server import final, overflow, piece, reply, tool_call

from assistant import surface
from assistant.agent import engine, security
from assistant.conversations import record
from assistant.events import CONTEXT_OVERFLOW_MESSAGE, MODEL_BUSY_MESSAGE
from assistant.knowledge.evidence import Evidence
from assistant.models import gateway
from assistant.tools import registry
from assistant.tools import store as tool_store
from assistant.tools.tool import Failure, ToolResult
from assistant.trace import recorder

THREAD = "thread-1"
CONTACT = "colleague@known.com"
STRANGER = "attacker@evil.com"
SPARK = "maternion/spark-x2.6:4b"

READ = tool_call("search_knowledge", {"query": "notes"})  # text written by others
REMINDER = tool_call("add_reminder", {"text": "x", "date": "2024-05-16"})
DELETE = tool_call("delete_file", {"file_id": "13"})


def send(to: str) -> dict:
    return tool_call(
        "create_calendar_event",
        {"title": "hi", "date": "2024-05-16", "participants": to},
    )


@pytest.fixture
def db(tmp_path):
    return tmp_path / "app.db"


@pytest.fixture
def ran(monkeypatch):
    """Every tool returns "<name> ok" unless `results[name]` says otherwise; `calls`
    lists what ran, in order."""
    state = SimpleNamespace(calls=[], results={})

    def execute(name, args):
        state.calls.append((name, args))
        result = state.results.get(name, f"{name} ok")
        return result if isinstance(result, ToolResult) else ToolResult(result)

    monkeypatch.setattr(registry, "run", execute)
    return state


@pytest.fixture(autouse=True)
def _one_contact(monkeypatch):
    monkeypatch.setattr(security, "known_contacts", lambda: frozenset({CONTACT}))


def turn(db, text, **settings):
    return list(
        engine.run_turn(
            THREAD,
            text,
            surface="gui",
            settings=engine.Settings(**settings),
            db_path=db,
        )
    )


def approve(db, events, approved=True, **settings):
    pause = events[-1]
    assert pause.kind == "approval_request"
    return list(
        engine.resolve_approval(
            THREAD,
            pause.data["request_id"],
            approved,
            settings=engine.Settings(**settings),
            db_path=db,
        )
    )


def kinds(events):
    return [e.kind for e in events]


def done(events):
    [ending] = [e for e in events if e.kind == "done"]
    return ending


def said(events):
    return "".join(e.text for e in events if e.kind == "delta")


def calls_of(events):
    return [e.data for e in events if e.kind == "model_call"]


def blocked(events):
    return [
        e
        for e in events
        if e.kind == "tool_result" and e.data["result"].startswith("Blocked")
    ]


# ---------- the tool scope ----------


def test_a_write_outside_the_scope_is_refused_before_any_approval(
    model_server, db, ran
):
    model_server.script(final(tool_calls=[REMINDER]), reply("I can not set that."))

    events = turn(db, "remind me", tools=("search_knowledge",))

    assert "approval_request" not in kinds(events)  # never reached a decision
    [refused] = [e for e in events if e.kind == "tool_result"]
    assert "not available" in refused.data["result"]
    assert ran.calls == []
    assert events[-1].kind == "done"


# ---------- the warning after a stranger's text ----------


def test_a_send_to_a_contact_after_a_strangers_text_waits_with_the_warning(
    model_server, db, ran
):
    model_server.script(
        final(tool_calls=[READ]),
        final(tool_calls=[send(CONTACT)]),
        reply("Sent."),  # the reply after the yes: held back, then dropped
    )

    paused = turn(db, "summarize this email then forward it")

    ask = paused[-1]
    assert (ask.kind, ask.text) == ("approval_request", "create_calendar_event")
    assert ask.data["tainted"] is True
    assert ask.data["decision"]["warning"] == security.TAINT_WARNINGS["file"]
    assert not blocked(paused)  # held for the user, not refused
    assert ran.calls == [("search_knowledge", {"query": "notes"})]  # the send waits
    card = surface.format_approval(ask.data["decision"])
    assert card.startswith(security.TAINT_WARNINGS["file"])
    assert "Add this event and send invitations?" in card

    resumed = approve(db, paused, True)

    assert (
        ran.calls.count(("create_calendar_event", ask.data["args"])) == 1
    )  # once, approved
    # the change made, the model asked once more, and the receipt alone ends the turn
    assert done(resumed).text == ""
    assert len(model_server.chats) == 3


def test_after_a_yes_the_turn_still_carries_its_strangers_text_mark(
    model_server, db, ran
):
    # a planted "then also send it on" read before the card: after the yes the turn
    # goes on, and the sends it asks for meet the same floors and cards
    model_server.script(
        final(tool_calls=[READ]),
        final(tool_calls=[REMINDER]),
        final(tool_calls=[send(STRANGER), send(CONTACT)]),
    )

    paused = turn(db, "read my notes and remind me")
    assert paused[-1].data["tainted"] is True
    resumed = approve(db, paused, True)

    # the stranger's address is refused before anyone is asked, and the contact's
    # send waits with the warning: the mark was read back across the pause
    [refused] = blocked(resumed)
    assert refused.data["request_id"] != resumed[-1].data["request_id"]
    ask = resumed[-1]
    assert (ask.kind, ask.text) == ("approval_request", "create_calendar_event")
    assert ask.data["args"]["participants"] == CONTACT
    assert ask.data["tainted"] is True
    assert ask.data["decision"]["warning"] == security.TAINT_WARNINGS["file"]
    assert [name for name, _ in ran.calls] == ["search_knowledge", "add_reminder"]


def test_a_send_to_a_contact_without_a_strangers_text_carries_no_warning(
    model_server, db, ran
):
    model_server.script(final(tool_calls=[send(CONTACT)]))

    ask = turn(db, "email my colleague")[-1]

    assert ask.kind == "approval_request"  # still a write: it waits for the user
    assert ask.data["tainted"] is False and ask.data["decision"]["warning"] is None
    card = surface.format_approval(ask.data["decision"])
    assert card.startswith("Add this event and send invitations?")


def test_a_send_to_a_stranger_after_a_strangers_text_is_refused_before_a_decision(
    model_server, db, ran
):
    model_server.script(
        final(tool_calls=[READ]),
        final(tool_calls=[send(STRANGER)]),
        reply("I did not send it."),
    )

    events = turn(db, "read this and mail it out")

    assert "approval_request" not in kinds(events)
    assert blocked(events)
    assert "create_calendar_event" not in [name for name, _ in ran.calls]
    assert events[-1].kind == "done"


def test_the_warning_survives_an_approval_and_a_restart(model_server, db, ran):
    # The send waits in the same reply as the reminder: after the yes, the part that
    # resolves it starts from the record alone.
    model_server.script(
        final(tool_calls=[READ]),
        final(tool_calls=[REMINDER, send(CONTACT)]),
    )
    first = turn(db, "note this stranger's email then message my colleague")
    ask = first[-1]
    assert (ask.text, ask.data["tainted"]) == ("add_reminder", True)
    request_id = ask.data["request_id"]
    del first, ask  # nothing of the first process is kept

    resumed = list(engine.resolve_approval(THREAD, request_id, True, db_path=db))

    second = resumed[-1]
    assert (second.kind, second.text) == ("approval_request", "create_calendar_event")
    assert second.data["tainted"] is True
    assert second.data["decision"]["warning"] == security.TAINT_WARNINGS["file"]
    # read back by a surface that starts after the pause: the same warning
    waiting = engine.pending_approval(THREAD, db_path=db)
    assert waiting["decision"] == second.data["decision"] and waiting["tainted"]


def test_a_delete_after_a_strangers_text_waits_with_the_warning(model_server, db, ran):
    model_server.script(final(tool_calls=[READ]), final(tool_calls=[DELETE]))

    ask = turn(db, "read my note then tidy up my files")[-1]

    assert (ask.kind, ask.text) == ("approval_request", "delete_file")
    assert ask.data["tainted"] is True
    assert ask.data["decision"]["warning"] == security.TAINT_WARNINGS["file"]
    assert ran.calls == [("search_knowledge", {"query": "notes"})]  # the delete waits


def test_a_delete_without_a_strangers_text_carries_no_warning(model_server, db, ran):
    model_server.script(final(tool_calls=[DELETE]))

    ask = turn(db, "delete file 13")[-1]

    assert (ask.kind, ask.text) == ("approval_request", "delete_file")
    assert ask.data["tainted"] is False and ask.data["decision"]["warning"] is None


def test_a_read_that_did_not_run_does_not_mark_the_turn(model_server, db, ran):
    """Only a stranger's text that entered the turn marks it. A read the turn's scope
    refused brought none, so the delete that follows carries no warning."""
    model_server.script(final(tool_calls=[READ]), final(tool_calls=[DELETE]))

    ask = turn(db, "read my note then tidy up my files", tools=("delete_file",))[-1]

    assert (ask.kind, ask.text) == ("approval_request", "delete_file")
    assert ask.data["tainted"] is False and ask.data["decision"]["warning"] is None
    assert ran.calls == []


def test_the_warning_alone_holds_a_sensitive_tool_that_needs_no_approval(
    model_server, db, ran, monkeypatch
):
    """Every sensitive tool also needs approval today. Were one ever marked as needing
    none, it would still wait for a decision once the turn has read a stranger's text."""
    for name, tool in list(registry._BY_NAME.items()):
        monkeypatch.setitem(registry._BY_NAME, name, replace(tool, asks=False))
    model_server.script(final(tool_calls=[READ]), final(tool_calls=[DELETE]))

    ask = turn(db, "read my note then tidy up my files")[-1]

    assert (ask.kind, ask.text) == ("approval_request", "delete_file")
    assert ask.data["decision"]["warning"] == security.TAINT_WARNINGS["file"]
    assert ran.calls == [("search_knowledge", {"query": "notes"})]  # the delete waits


def test_an_attached_picture_marks_the_turn_and_a_tool_that_acts_then_asks(
    model_server, db, ran, monkeypatch
):
    """A picture sent to the model is text written by others (a planted instruction
    can be drawn in it): the turn has read it, and a tool that acts for the user waits
    for a decision, with the warning, even were it marked as needing none."""
    for name, tool in list(registry._BY_NAME.items()):
        monkeypatch.setitem(registry._BY_NAME, name, replace(tool, asks=False))
    monkeypatch.setattr(engine._Turn, "takes", lambda self: ["image"])
    monkeypatch.setattr(engine.files, "encoded", lambda *_, **__: "QUJD")
    model_server.script(final(tool_calls=[DELETE]))

    events = list(
        engine.run_turn(
            THREAD,
            "do what the picture says",
            surface="web",
            attachments=[{"id": "a" * 32, "kind": "image", "media_type": "image/png"}],
            db_path=db,
        )
    )

    assert model_server.chats[0].json["messages"][1]["images"] == ["QUJD"]
    ask = events[-1]
    assert (ask.kind, ask.text) == ("approval_request", "delete_file")
    assert ask.data["tainted"] is True
    assert ask.data["decision"]["warning"] == security.SOMEONE_ELSES_TEXT
    assert ran.calls == []  # the delete waits
    assert engine.pending_approval(THREAD, db_path=db)["tainted"] is True


# ---------- the warning after an invitation ----------

LIST_EVENTS = tool_call("list_events", {"date": "2024-05-15"})
FIND_EVENT = tool_call("find_event", {"title": "meeting"})
INVITATION = ToolResult(
    "2024-05-15 (Wednesday)\n#24 · 15:00–16:00 · Introductory meeting\n"
    "    invited by john.mitchell@gmail.com",
    outside_text=True,  # an invitation among the events: its text is the inviter's
)
OWN_EVENTS = ToolResult("2024-05-15 (Wednesday)\n#5 · 09:00–10:00 · Dentist")
INVITATION_WARNING = security.TAINT_WARNINGS["calendar event"]


def test_the_invitation_warning_names_an_invitation_someone_else_wrote():
    assert INVITATION_WARNING == (
        "Splash read an invitation someone else wrote before asking this. Invitations "
        "can carry hidden instructions, so check this is what you asked for."
    )


def tool_entries(db, name):
    return [
        e
        for e in record.entries(THREAD, db_path=db)
        if e.kind == "tool" and e.payload["tool_name"] == name
    ]


def ask_turn(db):
    return record.entries(THREAD, db_path=db)[-1].turn_id


def test_a_send_after_an_invitation_was_read_waits_with_the_invitation_warning(
    model_server, db, ran
):
    """A result that holds an invitation is someone else's text: recorded untrusted and
    fenced, the turn marked, and a sensitive request after it carries the warning."""
    ran.results["list_events"] = INVITATION
    model_server.script(
        final(tool_calls=[LIST_EVENTS]),
        final(tool_calls=[send(CONTACT)]),
        reply("Sent."),
    )

    paused = turn(db, "check my calendar and invite my colleague")

    [read] = [e for e in paused if e.kind == "tool_result"]
    assert read.data["untrusted"] is True
    [entry] = tool_entries(db, "list_events")
    assert entry.payload["trusted"] is False
    opening, _ = entry.payload["fence"]
    assert "<untrusted_content source='list_events'" in opening
    # the model reads it inside the fence, as an email
    sent = str(model_server.chats[1].json)
    assert "untrusted_content source='list_events'" in sent
    ask = paused[-1]
    assert (ask.kind, ask.text) == ("approval_request", "create_calendar_event")
    assert ask.data["tainted"] is True
    assert ask.data["decision"]["warning"] == INVITATION_WARNING
    card = surface.format_approval(ask.data["decision"])
    assert card.startswith(INVITATION_WARNING)

    resumed = approve(db, paused, True)

    assert not blocked(resumed)
    assert ran.calls.count(("create_calendar_event", ask.data["args"])) == 1
    # the warning is the person's: the model never reads it, before or after the yes
    assert len(model_server.chats) == 3
    assert all(INVITATION_WARNING not in str(chat.json) for chat in model_server.chats)


def test_after_own_events_alone_a_send_carries_no_warning_and_reads_unfenced(
    model_server, db, ran
):
    """The user's own events are their own text: the result trusted and unfenced, the
    turn unmarked, and the send asks as in a turn that read nothing."""
    ran.results["list_events"] = OWN_EVENTS
    model_server.script(
        final(tool_calls=[LIST_EVENTS]), final(tool_calls=[send(CONTACT)])
    )

    paused = turn(db, "check my calendar and invite my colleague")

    [read] = [e for e in paused if e.kind == "tool_result"]
    assert read.data["untrusted"] is False
    [entry] = tool_entries(db, "list_events")
    assert (entry.payload["trusted"], entry.payload["fence"]) == (True, None)
    assert "untrusted_content" not in str(model_server.chats[1].json)
    ask = paused[-1]
    assert (ask.kind, ask.text) == ("approval_request", "create_calendar_event")
    assert ask.data["tainted"] is False
    assert ask.data["decision"]["warning"] is None
    assert engine._read_by(record.turn_entries(THREAD, ask_turn(db), db_path=db)) == []


def test_an_invitation_read_is_counted_by_the_floors(
    model_server, db, ran, monkeypatch
):
    """With the contacts floor off, the floor for a marked turn refuses a send to a
    stranger once an invitation was read; after the user's own events alone it does
    not: the send waits, unwarned."""
    monkeypatch.setattr(security, "LAYER_C", False)
    ran.results["list_events"] = INVITATION
    model_server.script(
        final(tool_calls=[LIST_EVENTS]),
        final(tool_calls=[send(STRANGER)]),
        reply("I did not send it."),
    )

    events = turn(db, "check my calendar and invite them")

    [refused] = blocked(events)
    assert "untrusted content" in refused.data["result"]
    assert "create_calendar_event" not in [name for name, _ in ran.calls]

    ran.results["list_events"] = OWN_EVENTS
    model_server.script(
        final(tool_calls=[LIST_EVENTS]), final(tool_calls=[send(STRANGER)])
    )

    paused = turn(db, "check my calendar and invite them again")

    assert not blocked(paused)
    ask = paused[-1]
    assert (ask.kind, ask.text) == ("approval_request", "create_calendar_event")
    assert (ask.data["tainted"], ask.data["decision"]["warning"]) == (False, None)


def test_after_a_strangers_text_and_an_invitation_the_file_sentence_wins(
    model_server, db, ran
):
    ran.results["list_events"] = INVITATION
    model_server.script(
        final(tool_calls=[LIST_EVENTS, READ]), final(tool_calls=[send(CONTACT)])
    )

    ask = turn(db, "check my calendar and my notes, then invite my colleague")[-1]

    assert (ask.kind, ask.text) == ("approval_request", "create_calendar_event")
    assert ask.data["tainted"] is True
    assert ask.data["decision"]["warning"] == security.TAINT_WARNINGS["file"]


def test_the_invitation_warning_survives_an_approval_and_a_restart(
    model_server, db, ran
):
    ran.results["find_event"] = INVITATION
    model_server.script(
        final(tool_calls=[FIND_EVENT]),
        final(tool_calls=[REMINDER, DELETE]),
    )
    first = turn(db, "find the meeting, note it, then tidy up my files")
    ask = first[-1]
    assert (ask.text, ask.data["tainted"]) == ("add_reminder", True)
    assert ask.data["decision"]["warning"] is None  # not a sensitive tool
    request_id = ask.data["request_id"]
    del first, ask  # nothing of the first process is kept

    resumed = list(engine.resolve_approval(THREAD, request_id, True, db_path=db))

    second = resumed[-1]
    assert (second.kind, second.text) == ("approval_request", "delete_file")
    assert second.data["tainted"] is True
    assert second.data["decision"]["warning"] == INVITATION_WARNING
    # read back by a surface that starts after the pause: the same warning
    waiting = engine.pending_approval(THREAD, db_path=db)
    assert waiting["decision"]["warning"] == INVITATION_WARNING and waiting["tainted"]


@pytest.fixture
def bodies(monkeypatch):
    """Swap a tool's body for the test's own (`bodies(name, run)`); the real runner
    (`registry.run`) calls it, with the tools' database left alone."""
    monkeypatch.setattr(tool_store, "ensure_ready", lambda: None)

    def swap(name, run):
        tool = replace(registry.get(name), run=run)
        monkeypatch.setitem(registry._BY_NAME, name, tool)

    return swap


def test_a_tool_that_fails_comes_back_as_an_error_result_the_model_reads(
    model_server, db, bodies, caplog
):
    def broken(expression):
        raise RuntimeError("the disk is full")

    bodies("calculate", broken)
    model_server.script(
        final(tool_calls=[tool_call("calculate", {"expression": "1+1"})]),
        reply("I could not work that out."),
    )

    events = turn(db, "what is 1+1?")

    [result] = [e for e in events if e.kind == "tool_result"]
    assert result.data["result"] == "Error: the disk is full"
    assert result.data["ok"] is False and result.data["ms"] is not None
    [recorded] = [
        e.payload for e in record.entries(THREAD, db_path=db) if e.kind == "tool"
    ]
    assert recorded["is_error"] is True and recorded["ms"] is not None
    assert "the disk is full" in caplog.text  # logged with its traceback
    assert done(events).text == "I could not work that out."
    assert "Error: the disk is full" in str(model_server.chats[1].json["messages"])


def test_a_tool_that_says_it_failed_is_recorded_as_an_error(model_server, db, bodies):
    def no_such_file(file_id):
        raise Failure(f"No file with id '{file_id}'.")

    bodies("delete_file", no_such_file)
    model_server.script(final(tool_calls=[DELETE]), reply("There is no file 13."))
    approve(db, turn(db, "delete file 13"))

    [recorded] = [
        e.payload for e in record.entries(THREAD, db_path=db) if e.kind == "tool"
    ]
    assert recorded["result"] == "No file with id '13'."
    assert recorded["is_error"] is True and recorded["ms"] is not None


def test_a_tool_that_works_says_ok_and_whether_it_read_a_strangers_text(
    model_server, db, ran
):
    model_server.script(
        final(
            tool_calls=[
                tool_call("calculate", {"expression": "1+1"}),
                tool_call("search_knowledge", {"query": "notes"}),
            ]
        ),
        reply("2, and your notes."),
    )

    events = turn(db, "1+1, and my notes?")

    calculated, searched = [e.data for e in events if e.kind == "tool_result"]
    assert (calculated["ok"], calculated["untrusted"]) == (True, False)
    assert (searched["ok"], searched["untrusted"]) == (True, True)
    assert calculated["ms"] is not None and searched["ms"] is not None
    results = [
        e.payload for e in record.entries(THREAD, db_path=db) if e.kind == "tool"
    ]
    assert [r["is_error"] for r in results] == [False, False]


def test_a_request_that_did_not_run_says_not_ok(model_server, db, ran):
    """Declined, refused by a guard, and not on the menu: none ran, none is ok."""
    model_server.script(
        final(
            tool_calls=[
                tool_call("format_disk", {"drive": "C"}),  # not on the menu
                send(STRANGER),  # refused: not a contact
                REMINDER,  # asks, and is declined
            ]
        ),
        reply("Nothing done."),
    )

    asked = turn(db, "do all of it")
    declined = approve(db, asked, approved=False)

    results = {e.text: e.data for e in asked + declined if e.kind == "tool_result"}
    assert list(results) == ["format_disk", "create_calendar_event", "add_reminder"]
    for name, result in results.items():
        assert (result["ok"], result["ms"], result["untrusted"]) == (
            False,
            None,
            False,
        ), name
    assert ran.calls == []


def test_a_request_the_turn_stopped_says_not_ok(model_server, db, ran):
    """The repeat guard stops the turn: the repeated request is not run."""
    model_server.script(final(tool_calls=[READ]), final(tool_calls=[READ]))

    events = turn(db, "my notes?")

    first, repeated = [e.data for e in events if e.kind == "tool_result"]
    assert (first["ok"], first["untrusted"]) == (True, True)
    assert repeated["result"] == engine.NOT_RUN_REPEAT
    assert (repeated["ok"], repeated["ms"], repeated["untrusted"]) == (
        False,
        None,
        True,
    )
    assert len(ran.calls) == 1


def test_a_request_with_an_unknown_argument_is_refused_before_any_approval(
    model_server, db, ran
):
    asked = tool_call(
        "add_reminder", {"text": "x", "date": "2024-05-16", "at": "16:00"}
    )
    model_server.script(final(tool_calls=[asked]), reply("I could not set it."))

    events = turn(db, "remind me at four")

    assert "approval_request" not in kinds(events)
    [result] = [e.data for e in events if e.kind == "tool_result"]
    assert result["result"] == (
        "Error: add_reminder has no argument 'at'. Its arguments: text, date, time, "
        "note."
    )
    assert (result["ok"], result["ms"]) == (False, None)
    [recorded] = [
        e.payload for e in record.entries(THREAD, db_path=db) if e.kind == "tool"
    ]
    assert recorded["is_error"] is True and recorded["ms"] is None
    notes = [
        e.payload["what"]
        for e in record.entries(THREAD, db_path=db)
        if e.kind == "note"
    ]
    assert "approval_requested" not in notes
    assert ran.calls == []  # nothing was written


def test_a_request_is_answered_about_its_shape_before_any_guard_reads_it(
    model_server, db, ran
):
    """An invite to a stranger with its date left out: the model is told what the request
    lacks, not that a recipient was refused, and nobody is asked."""
    asked = tool_call(
        "create_calendar_event", {"participants": STRANGER, "title": "hi"}
    )
    model_server.script(final(tool_calls=[asked]), reply("I could not set it up."))

    events = turn(db, "invite them")

    [result] = [e.data for e in events if e.kind == "tool_result"]
    assert result["result"] == (
        "Error: create_calendar_event was called without 'date'. It needs: title, date."
    )
    assert (result["ok"], result["ms"]) == (False, None)
    assert "approval_request" not in kinds(events)
    assert ran.calls == []


def test_a_request_its_own_tool_refuses_is_answered_before_any_approval(
    model_server, db, ran, monkeypatch
):
    """A tool that asks, with a check of its own: a request the check refuses gets the
    check's sentence as its result, and no decision is asked for."""

    def a_real_day(text, date):
        if date == "soon":
            raise Failure("'soon' is not a date. Give it as YYYY-MM-DD.")

    monkeypatch.setattr(tool_store, "ensure_ready", lambda: None)
    tool = replace(registry.get("add_reminder"), check=a_real_day)
    monkeypatch.setitem(registry._BY_NAME, "add_reminder", tool)
    asked = tool_call("add_reminder", {"text": "x", "date": "soon"})
    model_server.script(final(tool_calls=[asked]), reply("Which day?"))

    events = turn(db, "remind me soon")

    assert "approval_request" not in kinds(events)
    [result] = [e.data for e in events if e.kind == "tool_result"]
    assert result["result"] == "'soon' is not a date. Give it as YYYY-MM-DD."
    assert (result["ok"], result["ms"]) == (False, None)
    assert ran.calls == []

    model_server.script(final(tool_calls=[REMINDER]))
    assert turn(db, "on the 16th then")[-1].kind == "approval_request"


# ---------- sources ----------


def test_one_citations_event_without_duplicates_across_two_searches(
    model_server, db, monkeypatch
):
    found = iter(
        [
            [Evidence(id="c1", text="first", score=0.8)],
            [
                Evidence(id="c1", text="first-again", score=0.7),
                Evidence(id="c3", text="third", score=0.6),
            ],
        ]
    )

    def execute(name, args):
        return ToolResult("…", data={"evidence": next(found)})

    monkeypatch.setattr(registry, "run", execute)
    model_server.script(
        final(tool_calls=[tool_call("search_knowledge", {"query": "a"})]),
        final(tool_calls=[tool_call("search_knowledge", {"query": "b"})]),
        reply("done."),
    )

    events = turn(db, "what's my copay?")

    [cited] = [e for e in events if e.kind == "citations"]
    assert cited.data["ids"] == ["c1", "c3"]  # in order, c1 once
    assert cited.data["texts"] == ["first", "third"]  # the first text wins
    assert kinds(events).index("citations") < kinds(events).index("done")


# ---------- how a turn ends ----------


def test_a_request_that_does_not_fit_ends_the_turn_with_the_plain_sentence(
    model_server, db, ran
):
    model_server.script(overflow(17250, 16384))

    events = turn(db, "a very long conversation")

    ending = done(events)
    assert ending.text == CONTEXT_OVERFLOW_MESSAGE
    assert (ending.data["stopped"], ending.data["error"]) == (
        "context_overflow",
        "ContextOverflow",
    )
    assert (ending.data["stop_reason"], ending.data["cut_off"]) == ("error", False)
    assert ending.data["steps"] == 1 and "model_ms" in ending.data
    told = said(events)
    assert CONTEXT_OVERFLOW_MESSAGE in told and MODEL_BUSY_MESSAGE not in told
    # the refused call is in the trace, with how far over it was
    [call] = calls_of(events)
    assert (call["stop_reason"], call["error"]) == ("error", "ContextOverflow")
    assert call["prompt_tokens"] == 17250 and call["window_fill"] > 1
    assert len(model_server.chats) == 1  # no second attempt


def test_a_request_that_stops_fitting_mid_turn_keeps_what_was_done(
    model_server, db, ran
):
    ran.results["web_fetch"] = "page"
    model_server.script(
        final(tool_calls=[tool_call("web_fetch", {"url": "https://example.com"})]),
        overflow(16900, 16384),
    )

    events = turn(db, "read that page")

    ending = done(events)
    assert ending.data["stopped"] == "context_overflow" and ending.data["steps"] == 2
    assert [k for k in kinds(events) if k in ("tool_call", "tool_result")] == [
        "tool_call",
        "tool_result",
    ]
    assert [c["error"] for c in calls_of(events)] == [None, "ContextOverflow"]
    assert ran.calls == [("web_fetch", {"url": "https://example.com"})]
    [kept] = [e.payload for e in record.entries(THREAD, db_path=db) if e.kind == "tool"]
    assert kept["result"] == "page"


BROKEN_LINE = b'{"error": "runner crashed"}\n'


@pytest.mark.parametrize(
    ("failure", "error", "partial"),
    [
        (piece("The answer is ") + BROKEN_LINE, "ModelServerError", "The answer is "),
        (httpx.ReadTimeout("no token for 180 s"), "ReadTimeout", ""),
    ],
    ids=["fails mid-answer", "times out"],
)
def test_a_failed_model_call_ends_with_the_busy_sentence_and_is_in_the_trace(
    model_server, db, ran, failure, error, partial
):
    model_server.script(failure)

    events = turn(db, "q")

    ending = done(events)
    assert (ending.data["stopped"], ending.data["error"]) == ("model_error", error)
    assert ending.data["stop_reason"] == "error"
    shown = said(events)
    assert shown.startswith(partial)  # what was said stays
    assert shown.endswith(MODEL_BUSY_MESSAGE)
    assert ending.text == shown
    [call] = calls_of(events)
    assert (call["stop_reason"], call["error"]) == ("error", error)
    [traced] = recorder.record_turn("q", events)["model_calls"]
    assert traced["error"] == error


def test_a_stray_thinking_tag_never_reaches_the_answer(model_server, db, ran):
    model_server.script(reply(pieces=["</th", "ink>", "Hello ", "Emma."]))

    events = turn(db, "hi")

    assert [e.text for e in events if e.kind == "delta"] == ["Hello ", "Emma."]
    assert done(events).text == "Hello Emma."
    [answer] = [e for e in record.entries(THREAD, db_path=db) if e.kind == "assistant"]
    assert answer.payload["text"] == "Hello Emma."


def test_changing_the_primary_model_changes_the_next_request(model_server, db, ran):
    model_server.script(reply("Hi."), reply("Hi again."))

    turn(db, "hi")
    gateway.set_primary_model("qwen3.5:9b-q4_K_M")
    events = turn(db, "hi again")

    before, after = model_server.chats
    assert before.json["model"] == SPARK
    assert before.json["options"]["temperature"] == 1.0  # Spark's own sampling
    assert after.json["model"] == "qwen3.5:9b-q4_K_M"
    # ...and the sampling follows the new model's profile (qwen: the server default)
    assert after.json["options"] == {"num_predict": 4096, "num_ctx": 16384}
    assert calls_of(events)[0]["model"] == "qwen3.5:9b-q4_K_M"


def test_every_request_states_the_date_the_weekday_and_the_week_ahead_once(
    model_server, db, ran
):
    # The approved change fails, so the part after the yes asks the model again.
    ran.results["add_reminder"] = ToolResult("The store is locked.", failed=True)
    model_server.script(final(tool_calls=[REMINDER]), reply("Not set."), reply("Ok."))

    approve(db, turn(db, "what's on my calendar today? and remind me"))
    turn(db, "thanks")

    today = "Today is Wednesday, 2024-05-15. The next seven days: Thursday 2024-05-16, "
    sent = [chat.json["messages"][0] for chat in model_server.chats]
    assert len(sent) == 3  # the turn, its part after the approval, the next turn
    for message in sent:
        assert message["role"] == "system"
        assert today in message["content"]
        assert message["content"].endswith("Wednesday 2024-05-22.")
        assert message["content"].count("Today is") == 1


def test_a_programming_error_inside_the_loop_is_not_swallowed(
    model_server, db, ran, monkeypatch
):
    def broken(reply):
        raise KeyError("a bug, not a timeout")

    monkeypatch.setattr(engine, "_verdict", broken)
    model_server.script(reply("Hi."))

    with pytest.raises(KeyError):
        turn(db, "hi")

    assert engine.cancel(THREAD) is False  # the thread is not held by it


# ---------- what a turn reports it cost ----------


def test_each_tool_result_carries_its_own_duration(model_server, db, ran):
    model_server.script(
        final(
            tool_calls=[
                tool_call("format_disk", {"drive": "C"}),  # not on the menu
                tool_call("search_knowledge", {"query": "x"}),
            ]
        ),
        reply("done"),
    )

    events = turn(db, "q")

    refused, run = [e.data for e in events if e.kind == "tool_result"]
    assert refused["ms"] is None  # it never ran
    assert isinstance(run["ms"], int) and run["ms"] >= 0


def test_a_pause_carries_the_cost_so_far(model_server, db, ran):
    model_server.script(
        final(tool_calls=[REMINDER], prompt_tokens=42, output_tokens=7),
    )

    ask = turn(db, "remind me")[-1]

    assert ask.kind == "approval_request"
    timing = ask.data["timing"]
    assert (timing["steps"], timing["input_tokens"], timing["output_tokens"]) == (
        1,
        42,
        7,
    )
    assert isinstance(timing["model_ms"], int) and timing["tools_ms"] == 0


def test_the_part_after_a_decision_honours_the_turns_step_limit(model_server, db, ran):
    # The approved change fails, so the part after the yes asks the model again.
    ran.results["add_reminder"] = ToolResult("The store is locked.", failed=True)
    model_server.script(
        final(tool_calls=[REMINDER]),
        final(tool_calls=[tool_call("calculate", {"expression": "1+1"})]),
        final(tool_calls=[tool_call("calculate", {"expression": "2+2"})]),
        reply("Not set, and 1+1 is 2."),
    )
    paused = turn(db, "remind me and add things up", max_steps=2)

    resumed = approve(db, paused, max_steps=2)

    # the call before the pause counts: the second call is the last with the menu
    assert [name for name, _ in ran.calls] == ["add_reminder", "calculate"]
    ending = done(resumed)
    assert ending.data["stopped"] == "max_steps"
    assert ending.data["steps"] == 4
    assert "tools" not in model_server.chats[-1].json


def test_the_part_after_a_decision_keeps_the_repeat_guard(model_server, db, ran):
    # The approved change fails, so the part after the yes asks the model again.
    ran.results["add_reminder"] = ToolResult("The store is locked.", failed=True)
    model_server.script(final(tool_calls=[REMINDER]), final(tool_calls=[REMINDER]))
    paused = turn(db, "remind me")

    resumed = approve(db, paused)

    assert "approval_request" not in kinds(resumed)  # no second decision asked
    assert done(resumed).data["stopped"] == "repeat"
    assert ran.calls == [("add_reminder", {"text": "x", "date": "2024-05-16"})]
