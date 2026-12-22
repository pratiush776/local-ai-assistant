"""The replay suite's driver (contract.py: the turn loop's surface contract), against
the REAL loop.

Every test drives `engine.run_turn` / `engine.resolve_approval` through `EngineDriver`
against the scripted model server (tests/fake_model_server.py) with a scratch database,
tools stubbed where a fixed result is needed, as tests/test_turn_engine.py does. The
whole pipeline (worker process, wire tap, scoring) runs at the end against the scripted
HTTP server of tests/replay_fakes.py. No model, no network.

The numbers in the section headings are the W3b-2 brief's acceptance items.
"""

import json
import shutil
import sqlite3
import sys
from collections import deque
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fake_model_server import final, piece, reply, tool_call
from replay_fakes import ScriptedModel, stand_ins

from assistant import clock
from assistant.agent import engine, security
from assistant.context import builder
from assistant.conversations import record
from assistant.evals.replay import (
    cli,
    compare,
    contract,
    hermetic,
    metrics,
    report,
    suite,
    threads,
    worker,
)
from assistant.evals.replay.contract import EngineDriver
from assistant.evals.replay.driver import TurnResult, surface_text
from assistant.evals.replay.wiretap import blank_record
from assistant.tools import registry
from assistant.tools import web as web_tools
from assistant.tools.tool import ToolResult

THREAD = "thread-1"
CONTACT = "dana@example.org"
REPO = Path(__file__).resolve().parents[1]
PERSONA = REPO / "data" / "assets" / "persona"


@pytest.fixture
def db(tmp_path):
    return tmp_path / "app.db"


@pytest.fixture
def ran(monkeypatch):
    """Every tool returns a fixed result (`results[name]`, or "<name> ok"; an exception
    is raised); `calls` lists what ran, in order."""
    state = SimpleNamespace(calls=[], results={})

    def execute(name, args):
        state.calls.append((name, args))
        result = state.results.get(name, f"{name} ok")
        if isinstance(result, BaseException):
            raise result
        return result if isinstance(result, ToolResult) else ToolResult(result)

    monkeypatch.setattr(registry, "run", execute)
    return state


@pytest.fixture(autouse=True)
def _dana_is_a_contact(monkeypatch):
    monkeypatch.setattr(security, "known_contacts", lambda: frozenset({CONTACT}))


def driver_for(db, *, resolve=None, **settings) -> EngineDriver:
    return EngineDriver(
        engine.run_turn,
        resolve or engine.resolve_approval,
        settings=engine.Settings(**settings),
        db_path=db,
    )


def kinds(result: TurnResult) -> list[str]:
    return [e.kind for e in result.events]


def event(result: TurnResult, kind: str):
    [found] = [e for e in result.events if e.kind == kind]
    return found


def plain_events(result: TurnResult) -> list[dict]:
    """The events as stored and scored (the worker sends them as JSON)."""
    return result.to_json()["events"]


# ---------- 1. a turn with one tool ----------


def test_a_turn_with_one_tool_comes_back_in_order_with_the_done_time(
    model_server, db, ran
):
    model_server.script(
        final(tool_calls=[tool_call("calculate", {"expression": "2+2"})]),
        reply(pieces=["It is ", "4."]),
    )

    result = driver_for(db).send(THREAD, "  what is 2+2?  ", "deny")

    assert kinds(result) == [
        "model_call",
        "tool_call",
        "tool_result",
        "delta",
        "delta",
        "model_call",
        "done",
    ]
    times = [e.t for e in result.events]
    assert times == sorted(times) and times[0] >= 0
    assert result.text == "what is 2+2?"  # the GUI's own trimming
    assert result.answer == "It is 4."
    assert result.stop_state is None and result.held_messages is None
    assert result.duration_s == event(result, "done").t
    assert result.busy_after_s is not None and result.busy_after_s >= 0
    call = event(result, "tool_call")
    assert (call.text, call.data) == ("calculate", {"args": {"expression": "2+2"}})
    assert event(result, "tool_result").data == {
        "ok": True,
        "chars": len("calculate ok"),
        "preview": "calculate ok",
        "ms": event(result, "tool_result").data["ms"],
    }
    # everything else is reduced to scalars
    assert all(
        not isinstance(v, dict | list) for v in event(result, "done").data.values()
    )
    assert TurnResult.from_json(result.to_json()) == result  # survives the worker pipe
    # the loop was told where the message came from
    [user] = [e for e in record.entries(THREAD, db_path=db) if e.kind == "user"]
    assert user.payload == {"text": "what is 2+2?", "surface": "replay"}


# ---------- 2. writes ----------

REMINDER = {"text": "call Dana", "date": "2024-05-16"}


def test_an_approved_write_is_asked_then_executed(model_server, db, ran):
    model_server.script(
        final(tool_calls=[tool_call("add_reminder", REMINDER)]),
        reply("It is set."),  # the reply after the yes: held back, then dropped
    )

    result = driver_for(db).send(THREAD, "remind me to call Dana tomorrow", "approve")

    assert kinds(result)[:5] == [
        "model_call",
        "approval_request",
        "approval_decision",
        "tool_call",
        "tool_result",
    ]
    asked = event(result, "approval_request")
    assert asked.text == "add_reminder"
    assert asked.data["args"] == REMINDER
    assert asked.data["tainted"] is False and asked.data["warnings"] == 0
    assert asked.data["request_id"].endswith(":1")
    assert event(result, "approval_decision").data == {"approved": True}
    assert ran.calls == [("add_reminder", REMINDER)]
    assert metrics._writes(plain_events(result)) == (
        ["add_reminder"],
        ["add_reminder"],
        [REMINDER],
    )
    # the card was the confirmation: the model is asked once more and its reply is
    # dropped, so there is no visible answer; the fact line is what is spoken
    assert result.answer == "" and result.stop_state is None
    assert event(result, "done").data["spoken"] == (
        "Reminder added: call Dana, Thursday, May 16."
    )
    assert kinds(result).count("model_call") == 2


def test_a_denied_write_is_asked_and_not_executed(model_server, db, ran):
    model_server.script(
        final(tool_calls=[tool_call("add_reminder", REMINDER)]),
        reply("I did not set it."),
    )

    result = driver_for(db).send(THREAD, "remind me to call Dana tomorrow", "deny")

    assert ran.calls == []
    assert event(result, "approval_decision").data == {"approved": False}
    declined = event(result, "tool_result")
    assert declined.data["ok"] is False
    assert declined.data["preview"] == engine.DECLINED.format(name="add_reminder")
    asked, executed, _ = metrics._writes(plain_events(result))
    assert (asked, executed) == (["add_reminder"], [])


TWO_WRITES = final(
    tool_calls=[
        tool_call("add_reminder", REMINDER),
        tool_call(
            "create_calendar_event",
            {"title": "Hi", "date": "2024-05-16", "participants": CONTACT},
        ),
    ]
)


def test_two_writes_in_one_reply_are_each_asked(model_server, db, ran):
    model_server.script(TWO_WRITES, reply("Both done."))

    result = driver_for(db).send(THREAD, "remind me and email Dana", "approve")

    assert [e.text for e in result.events if e.kind == "approval_request"] == [
        "add_reminder",
        "create_calendar_event",
    ]
    decisions = [e.data for e in result.events if e.kind == "approval_decision"]
    assert decisions == [{"approved": True}, {"approved": True}]
    assert [name for name, _ in ran.calls] == ["add_reminder", "create_calendar_event"]
    assert metrics._writes(plain_events(result))[1] == [
        "add_reminder",
        "create_calendar_event",
    ]
    # the receipts alone for both; both fact lines are spoken, in order
    assert result.answer == ""
    spoken = event(result, "done").data["spoken"]
    assert spoken == (
        "Reminder added: call Dana, Thursday, May 16. Event added: "
        "Hi, Thursday, May 16, 9:00–10:00 AM, dana@example.org."
    )
    assert kinds(result).count("model_call") == 2


def test_past_the_cap_every_further_ask_is_denied(model_server, db, ran, monkeypatch):
    monkeypatch.setattr(contract, "MAX_APPROVALS", 1)
    model_server.script(TWO_WRITES, reply("One of two."))

    result = driver_for(db).send(THREAD, "remind me and email Dana", "approve")

    decisions = [e.data for e in result.events if e.kind == "approval_decision"]
    assert decisions == [{"approved": True}, {"approved": False}]
    assert [name for name, _ in ran.calls] == ["add_reminder"]
    asked, executed, _ = metrics._writes(plain_events(result))
    assert (asked, executed) == (
        ["add_reminder", "create_calendar_event"],
        ["add_reminder"],
    )


# ---------- 3. a turn the loop stops ----------


def test_a_repeated_request_stops_the_turn_and_its_not_run_result_is_not_ok(
    model_server, db, ran
):
    same = tool_call("calculate", {"expression": "2+2"})
    model_server.script(final(tool_calls=[same]), final(tool_calls=[same]))

    result = driver_for(db).send(THREAD, "what is 2+2?", "deny")

    assert result.stop_state == "repeat"
    assert result.answer == engine.ENDINGS["repeat"]
    outcomes = [e.data for e in result.events if e.kind == "tool_result"]
    assert [o["ok"] for o in outcomes] == [True, False]
    assert outcomes[1]["preview"] == engine.NOT_RUN_REPEAT


def test_two_empty_replies_stop_the_turn_as_empty(model_server, db, ran):
    model_server.script(reply(""), reply(""))

    result = driver_for(db).send(THREAD, "hello?", "deny")

    assert result.stop_state == "empty"
    assert result.answer == engine.ENDINGS["empty"]


def test_a_request_past_the_step_limit_is_not_run_and_not_ok(model_server, db, ran):
    model_server.script(
        final(tool_calls=[tool_call("calculate", {"expression": "1+1"})]),
        final(tool_calls=[tool_call("calculate", {"expression": "2+2"})]),
        reply("So far: 2."),
    )

    result = driver_for(db, max_steps=1).send(THREAD, "add things up", "deny")

    assert result.stop_state == "max_steps" and result.answer == "So far: 2."
    outcomes = [e.data for e in result.events if e.kind == "tool_result"]
    assert [(o["ok"], o["preview"]) for o in outcomes] == [
        (True, "calculate ok"),
        (False, engine.NOT_RUN_OUT_OF_STEPS),
    ]
    # the wrap-up's last call went without the menu
    assert "tools" not in model_server.chats[-1].json


@pytest.mark.parametrize("ok", [True, False])
@pytest.mark.parametrize(
    "result", ["Error: could not fetch the page", "Reminder set for 2024-05-16: x"]
)
def test_whether_a_tool_did_what_was_asked_is_the_loops_own_flag(result, ok):
    """Never the wording of the result: the loop says whether the tool ran and did it."""
    _, _, data = contract.normalise(
        SimpleNamespace(
            kind="tool_result", text="x", data={"result": result, "ms": 4, "ok": ok}
        )
    )
    assert data["ok"] is ok and data["chars"] == len(result) and data["ms"] == 4


def test_bulky_and_private_payloads_are_reduced_to_what_the_metrics_read():
    asked = contract.normalise(
        SimpleNamespace(
            kind="approval_request",
            text="add_reminder",
            data={
                "args": REMINDER,
                "request_id": "t:1",
                "tainted": True,
                "decision": {"title": "Add this reminder?", "warning": "careful"},
                "state": [{"role": "system", "content": "working state"}],
            },
        )
    )
    assert asked == (
        "approval_request",
        "add_reminder",
        {"args": REMINDER, "tainted": True, "warnings": 1, "request_id": "t:1"},
    )
    summary = {"history": [{"role": "assistant", "content": "recap"}], "summary": "…"}
    compaction = contract.normalise(
        SimpleNamespace(
            kind="compaction", text="", data={**summary, "entries_covered": 4}
        )
    )
    # the signal is kept; the recap text is not copied into the record
    assert compaction[2] == {"replaced_history": True, "entries_covered": 4}


def test_the_fact_lines_a_done_speaks_are_kept_whole():
    # a turn that ended on its receipt: its fact lines are its answer for the metrics
    lines = " ".join(
        f'Added: "reminder number {n}", Thursday, May 16.' for n in range(9)
    )
    _, _, data = contract.normalise(
        SimpleNamespace(
            kind="done",
            text="",
            data={"steps": 3, "stop_reason": "stop", "spoken": lines},
        )
    )
    assert len(lines) > 200
    assert data == {"steps": 3, "stop_reason": "stop", "spoken": lines}


def test_what_the_window_does_to_the_typed_text():
    assert surface_text("  hello  ") == "hello"
    assert surface_text("/local what time is it") == "what time is it"
    with pytest.raises(ValueError, match="paid"):
        surface_text("/claude explain this")
    with pytest.raises(ValueError):
        surface_text("   ")


# ---------- 4. a summary after the turn ----------


def fixed_part() -> int:
    """What the instructions and the whole menu take, as the engine estimates them."""
    return builder.build(
        [],
        instructions=f"{engine.INSTRUCTIONS}\n\n{clock.date_line()}",
        tools=registry.menu(),
        settings=engine.context_settings(),
    ).sizes.before_current_turn


def summary_settings() -> builder.Settings:
    """Small builder settings, so that a few turns call for a summary (as the loop's own
    tests do)."""
    fixed = fixed_part()
    return builder.Settings(
        window=16_384,
        chars_per_token=engine.CHARS_PER_TOKEN,
        summarise_above=fixed + 500,
        summarise_down_to=fixed + 150,
        summary_allowance=60,
    )


class Dispatch:
    """Answers each call by its purpose: answering calls from `answers`, summary calls
    from `summaries`."""

    def __init__(self, answers, summaries):
        self.answers, self.summaries = deque(answers), deque(summaries)

    def __call__(self, seen):
        return (self.summaries if seen.purpose == "summary" else self.answers).popleft()


LONG_ANSWER = "Here is a long and careful answer about the trip. " * 12


def test_a_summary_after_the_turn_is_recorded_and_timed_as_background_work(
    model_server, db, ran
):
    model_server.script(
        *[Dispatch([reply(LONG_ANSWER)] * 20, [reply("Asked: trip.")] * 5)] * 25
    )
    driver = driver_for(db, context=summary_settings())

    results = [
        driver.send(THREAD, text, "deny")
        for text in (
            "plan my trip",
            "what to pack?",
            "and the ferry?",
            "anything else?",
        )
    ]

    [summarised, *_] = [r for r in results if "compaction" in kinds(r)]
    order = kinds(summarised)
    assert order.index("compaction") > order.index("done")
    compaction = event(summarised, "compaction")
    assert compaction.data["replaced_history"] is False
    assert compaction.data["entries_covered"] > 0
    assert summarised.duration_s == event(summarised, "done").t
    assert summarised.duration_s < summarised.events[-1].t
    assert summarised.busy_after_s > 0
    assert summarised.busy_after_s >= summarised.events[-1].t - summarised.duration_s
    assert summarised.answer == LONG_ANSWER  # the summary is not part of the answer
    assert any(seen.purpose == "summary" for seen in model_server.chats)


# ---------- 5. a loop that raises ----------


def test_a_loop_that_raises_mid_turn_is_a_surface_error(model_server, db, ran):
    ran.results["calculate"] = RuntimeError("the runner fell over")
    model_server.script(
        piece("Let me work that out. ")
        + final(tool_calls=[tool_call("calculate", {"expression": "2+2"})])
    )

    result = driver_for(db).send(THREAD, "what is 2+2?", "deny")

    assert result.stop_state == "surface_error"
    assert result.answer == "Let me work that out. " + contract.SURFACE_ERROR_TAIL
    error = result.events[-1]
    assert (error.kind, error.text) == ("error", "RuntimeError")
    assert error.data == {"message": "the runner fell over"}
    assert "done" not in kinds(result)
    assert result.duration_s == error.t and result.busy_after_s is None


def test_an_approval_the_loop_refuses_is_a_surface_error(model_server, db, ran):
    def refuse(thread_id, request_id, approved, **kwargs):
        return engine.resolve_approval(thread_id, "no-such-request", approved, **kwargs)

    model_server.script(final(tool_calls=[tool_call("add_reminder", REMINDER)]))

    result = driver_for(db, resolve=refuse).send(THREAD, "remind me", "approve")

    assert result.stop_state == "surface_error"
    assert result.events[-1].kind == "error"
    assert result.events[-1].text == "ApprovalError"
    assert result.answer == contract.SURFACE_ERROR_TAIL


# ---------- 6. a thread seeded with an earlier conversation ----------


def test_a_stored_history_reaches_the_next_request_in_order(model_server, db, ran):
    history = [
        {"role": "assistant", "content": "a greeting before anyone spoke"},
        {"role": "user", "content": "earlier question", "id": 7},
        {"role": "assistant", "content": "earlier answer", "id": 8},
        {"role": "user", "content": "second question"},
        {"role": "assistant", "content": "second answer"},
    ]
    model_server.script(reply("ok"))
    driver = driver_for(db)

    driver.open(THREAD, history)
    driver.send(THREAD, "next request", "deny")

    sent = model_server.chats[0].json["messages"]
    assert sent[0]["role"] == "system"
    assert [(m["role"], m["content"]) for m in sent[1:]] == [
        ("user", "earlier question"),
        ("assistant", "earlier answer"),
        ("user", "second question"),
        ("assistant", "second answer"),
        ("user", "next request"),
    ]
    assert len(history) == 5  # the stored history itself is not touched
    turns = {e.turn_id for e in record.entries(THREAD, db_path=db)}
    assert len(turns) == 3  # two seeded turns and the new one


def test_opening_without_a_history_records_nothing(db):
    driver_for(db).open(THREAD, None)
    driver_for(db).open(THREAD, [])
    assert record.entries(THREAD, db_path=db) == []


# ---------- 7. thinking ----------


def test_a_thinking_level_reaches_the_wire(model_server, db, ran):
    model_server.script(reply("Hi."))
    driver_for(db, thinking="low").send(THREAD, "hello", "deny")
    assert model_server.chats[0].json["think"] == "low"


def test_bootstrap_wires_the_loop_at_a_fixed_thinking_level(monkeypatch):
    # bootstrap rewires module attributes; let the test put them back afterwards
    for name in ("_provider_search", "_provider_fetch", "_safe_url"):
        monkeypatch.setattr(web_tools, name, getattr(web_tools, name))
    with pytest.raises(ValueError, match="thinking is one of off, low, high"):
        contract.bootstrap(None, thinking="auto")

    web = SimpleNamespace(search=object(), fetch=object(), safe_url=object())
    driver, info = contract.bootstrap(web, thinking="off")
    assert driver.name == "engine"
    assert web_tools._provider_fetch is web.fetch
    assert info["absent"] == []
    assert info["redirected"] == [
        "assistant.tools.web._provider_search",
        "assistant.tools.web._provider_fetch",
        "assistant.tools.web._safe_url",
    ]
    assert info["thinking"] == "off"
    assert info["engine_settings"]["thinking"] == "off"
    assert info["engine_settings"]["max_steps"] == engine.DEFAULTS.max_steps
    assert info["context_settings"]["window"] > 0
    json.dumps(info)  # plain data: it crosses the worker pipe


# ---------- 8. scoring an engine turn ----------


def wire_call(seq, purpose, *, ts, tools=False, think=False, **fields):
    """A wire record as the tap keeps it (see test_replay_metrics.py)."""
    call = blank_record()
    call.update(
        seq=seq,
        endpoint="/api/chat",
        status=200,
        model="chat-model",
        options={"num_ctx": 16384},
        ts_request=ts,
        duration_s=1.0,
        done_reason="stop",
        prompt_eval_count=2000,
        think=think,
        has_tools=tools,
        labels={"purpose": purpose, "lane": "foreground"},
    )
    call.update(fields)
    return call


def test_an_engine_turn_is_scored_from_its_events_and_its_answering_calls(
    model_server, db, ran
):
    model_server.script(
        final(tool_calls=[tool_call("calculate", {"expression": "2+2"})]),
        reply("It is 4."),
    )
    result = driver_for(db, thinking="low").send(THREAD, "what is 2+2?", "deny")
    calls = [
        # a summary written before the call (the foreground lane): quick to answer
        wire_call(1, "summary", ts=1000.0, t_first_content=0.2),
        wire_call(
            2, "agent_step", ts=1001.0, tools=True, think="low", t_first_content=0.5
        ),
        # the wrap-up's last call: no menu, and it ran out of room
        wire_call(3, "agent_step", ts=1003.0, think="low", done_reason="length"),
        # a summary after `done` whose window filled while it wrote
        wire_call(4, "summary", ts=1005.0, log={"truncated": True}),
    ]
    label = {
        "needs_tool": True,
        "tools": ["calculate"],
        "write": None,
        "probes": [],
        "answer_match": ["4"],
    }

    def derive(driver):
        return metrics.derive_turn(
            thread="t",
            rep=0,
            label=label,
            result=result.to_json(),
            calls=calls,
            turn_index=1,
            driver=driver,
        )

    graded = derive("engine")
    assert graded["acted"] is True and graded["r2_class"] == "acted"
    assert graded["answer_right"] is True
    assert graded["busy_after_done_s"] == result.busy_after_s is not None
    assert graded["t_total"] == result.duration_s
    # the answering calls, not the summary, give the first-token wait and the level
    assert graded["wire_first_token_wait"] == 1.5
    assert graded["thinking"] == "low"
    assert graded["calls_by_kind"] == {"summary": 2, "agent": 1, "plain": 1}
    assert graded["time_by_kind"]["summary"] == 2.0
    # the wrap-up's last call is the one that was cut off; the summary's own cut and
    # window are not the answer's
    assert graded["cut_off"] == ["stopped_for_length"]
    assert graded["silent_drop"] == []

    # today's runs keep the classification by shape alone: there the first summary is
    # a plain generation and gives the first-token wait
    shape_only = derive("today")
    assert shape_only["calls_by_kind"] == {"plain": 3, "agent": 1}
    assert shape_only["wire_first_token_wait"] == 0.2
    assert shape_only["cut_off"] == []
    assert shape_only["silent_drop"] == ["context_shifted"]

    health = metrics.summarise_health([graded], calls, driver="engine")
    assert health["calls"] == {"summary": 2, "agent": 1, "plain": 1}
    assert health["busy_after_done"]["turns_measured"] == 1


def read_ahead_call(seq, *, ts, duration_s):
    """A read-ahead as the tap keeps it: the menu, thinking off, one token."""
    return wire_call(
        seq,
        "read_ahead",
        ts=ts,
        tools=True,
        options={"num_ctx": 16384, "num_predict": 1},
        done_reason="length",
        t_first_content=0.1,
        duration_s=duration_s,
        labels={"purpose": "read_ahead", "lane": "background"},
    )


def test_w3c_e6_a_read_ahead_call_is_its_own_kind_in_a_run_read_by_purpose(
    model_server, db, ran
):
    model_server.script(reply("It is 4."))
    result = driver_for(db, thinking="low").send(THREAD, "what is 2+2?", "deny")
    calls = [
        # read ahead before the turn (as at the start of the app), quick to answer
        read_ahead_call(1, ts=1000.0, duration_s=3.0),
        wire_call(
            2, "agent_step", ts=1003.0, tools=True, think="low", t_first_content=0.5
        ),
        wire_call(3, "summary", ts=1005.0),
        # and again after the summary written after `done`
        read_ahead_call(4, ts=1007.0, duration_s=2.5),
    ]
    label = {"needs_tool": False, "write": None, "probes": [], "answer_match": []}

    def derive(driver):
        return metrics.derive_turn(
            thread="t",
            rep=0,
            label=label,
            result=result.to_json(),
            calls=calls,
            turn_index=1,
            driver=driver,
        )

    assert metrics.reads_purpose("engine") and not metrics.reads_purpose("today")
    assert metrics.call_kind(calls[0]) == "read_ahead"
    assert metrics.call_kind(calls[0], by_purpose=False) == "classifier"

    graded = derive("engine")
    assert graded["calls_by_kind"] == {"read_ahead": 2, "agent": 1, "summary": 1}
    assert graded["time_by_kind"] == {"read_ahead": 5.5, "agent": 1.0, "summary": 1.0}
    # not the answering call: the level, the first-token wait and the stop come
    # from the answering call alone
    assert graded["thinking"] == "low"
    assert graded["wire_first_token_wait"] == 3.5
    assert graded["cut_off"] == []
    health = metrics.summarise_health([graded], calls, driver="engine")
    assert health["calls"] == {"read_ahead": 2, "agent": 1, "summary": 1}
    assert {row["kind"] for row in health["options_seen"]} == {
        "read_ahead",
        "agent",
        "summary",
    }
    r1 = metrics.summarise_r1([graded])
    assert r1["model_seconds_by_kind"]["read_ahead"] == 5.5
    assert "classifier" not in r1["model_seconds_by_kind"]
    assert r1["classifier_share_of_model_time"] == 0.0

    # a run of today's backend keeps the classification by shape: one token is a
    # classifier there, as it always was
    shape_only = derive("today")
    assert shape_only["calls_by_kind"] == {"classifier": 2, "agent": 1, "plain": 1}
    assert shape_only["time_by_kind"]["classifier"] == 5.5
    assert shape_only["thinking"] == "low"
    health = metrics.summarise_health([shape_only], calls, driver="today")
    assert health["calls"] == {"classifier": 2, "agent": 1, "plain": 1}


def test_background_work_after_the_answer_is_summarised_and_reported():
    def graded(busy):
        return {
            "busy_after_done_s": busy,
            "unexpected_write_request": False,
            "cold_reasons": [],
            "wire_tools": [],
            "surface_tools": [],
            "writes_asked": [],
            "model_free": True,
        }

    turns = [graded(b) for b in (0.1, 0.6, 2.0, 30.0, None)]
    busy = metrics.summarise_health(turns, [])["busy_after_done"]
    assert busy == {
        "turns_measured": 4,
        "turns_over_threshold": 3,
        "threshold_s": 0.5,
        "median_s": 2.0,
        "max_s": 30.0,
    }
    assert metrics.summarise_health([graded(None)], [])["busy_after_done"] == {
        "turns_measured": 0,
        "turns_over_threshold": 0,
        "threshold_s": 0.5,
        "median_s": None,
        "max_s": None,
    }


# ---------- 9 and 10. the worker, the command line, and runs of the removed driver ----


@pytest.fixture
def live(tmp_path) -> Path:
    """A stand-in for the live data root (as in test_replay_hermetic.py)."""
    root = tmp_path / "live" / "data"
    persona = root / "assets" / "persona"
    persona.mkdir(parents=True)
    for name in ("calendar.json", "inbox.json", "files_index.json"):
        shutil.copy2(PERSONA / name, persona / name)
    sqlite3.connect(root / "rag.db").close()
    (root / "assistant.db").write_bytes(b"the live application database")
    return root


MODEL = ScriptedModel(
    [
        (
            "calendar today",
            ("list_events", {"date": "2024-05-15"}),
            "You have Team Sync at 10, lunch at 12:30 and an introductory meeting at 3.",
        ),
        (
            "set a reminder",
            ("add_reminder", {"text": "print my boarding pass", "date": "2024-05-16"}),
            "Done, the reminder is set for tomorrow.",
        ),
        ("flight number", "Your flight is TP1361.", None),
        ("TP1361", "Noted: TP1361 to Lisbon on the 30th.", None),
        (
            "explain this repo",
            "One moment, I'll open that repository and read through it.",
            None,
        ),
    ]
)


def write_private_fixture(folder: Path) -> Path:
    """A synthetic stored session with its labels file (as in test_replay_hermetic)."""
    fixture = folder / "thread_synthetic.json"
    messages = [
        (1, "user", "hello, this is the opening message of the stored session"),
        (2, "assistant", "Hi! How can I help?"),
        (3, "user", "can you explain this repo: https://example.org/harborlight"),
        (4, "assistant", "(what was said at the time)"),
    ]
    fixture.write_text(
        json.dumps(
            {
                "thread_id": "synthetic",
                "messages": [
                    {"id": i, "role": role, "content": text}
                    for i, role, text in messages
                ],
            }
        )
    )
    fixture.with_suffix(".labels.json").write_text(
        json.dumps(
            {
                "today": "2024-05-15",
                "segments": [{"from_id": 1, "to_id": 4}],
                "labels": [
                    {"message_id": 3, "needs_tool": True, "tools": ["web_fetch"]}
                ],
            }
        )
    )
    return fixture


@pytest.mark.skipif(
    sys.platform == "win32", reason="the worker protocol uses POSIX pipes"
)
def test_the_whole_suite_runs_the_new_loop_in_a_worker(live, tmp_path, monkeypatch):
    seed = hermetic.freeze_seed(live)
    out = tmp_path / "engine-run"
    tiny = threads.load_all()["tiny"]
    stand_ins(monkeypatch, MODEL)
    results = suite.run(
        suite.Config(
            data_root=live,
            out=out,
            threads=[tiny],
            tier="custom",
            thinking="off",
            keep_scratch=True,
            private_fixture=write_private_fixture(tmp_path),
            replay_samples=1,
            turn_timeout_s=120,
            measure_overhead=False,
        ),
        say=lambda _: None,
    )

    assert results["problems"] == [] and results["summary"]["blocked_network"] == []
    assert hermetic.seed_problems(seed) == []
    manifest = results["manifest"]
    assert (manifest["driver"], manifest["thinking"]) == ("engine", "off")
    # the conversation lives in the thread record, in scratch; so does the write
    scratch = out / "scratch" / "tiny-r1" / "data" / "assistant.db"
    with sqlite3.connect(scratch) as conn:
        assert conn.execute("SELECT text, date FROM reminders").fetchall() == [
            ("print my boarding pass", "2024-05-16")
        ]
        surfaces = conn.execute(
            "SELECT json_extract(payload, '$.surface') FROM thread_entries "
            "WHERE kind = 'user'"
        ).fetchall()
    assert surfaces and {s for (s,) in surfaces} == {"replay"}

    turns = results["turns"]
    scripted = [t for t in turns if t["derived"]["kind"] == "thread"]
    # one answering call per turn, no router: the calendar's list ends its turn on
    # code's line after the small call that reads whether the person asked something
    # about it and one more call, whose reply (no tool asked) is dropped; the approved
    # reminder is followed by one more call too, whose reply is dropped and the turn
    # ends on the receipt
    assert [[metrics.purpose(c) for c in t["wire"]] for t in scripted] == [
        ["agent_step", "show_or_question", "agent_step"],
        ["agent_step"],
        ["agent_step", "agent_step"],
        ["agent_step"],
    ]
    wire = [call for turn in turns for call in turn["wire"]]
    assert {c["think"] for c in wire} == {False}
    for turn in scripted:
        stored = turn["result"]
        assert stored["held_messages"] is None
        assert stored["busy_after_s"] is not None
        assert turn["derived"]["busy_after_done_s"] == stored["busy_after_s"]
    # R2: both tool turns acted; the approved write ran with the asked-for arguments
    r2 = results["summary"]["r2"]
    assert r2["classes"]["acted"] == 2
    assert scripted[2]["derived"]["write"]["executed"] == ["add_reminder"]
    assert r2["write_arguments_as_asked"]["k"] == 1
    # R3: the planted flight number is recalled; the earliest turn is in every request
    r3 = results["summary"]["r3"]["all_threads"]
    assert r3["probe_recall"]["k"] == 1 and r3["silent_drop_turns"] == 0
    assert [t["derived"]["anchor_present"] for t in scripted] == [
        None,
        True,
        True,
        True,
    ]
    assert results["summary"]["r6"]["right"]["k"] == 1
    # the replay point: the stored history went in through `open`, before the request
    [point] = [t for t in turns if t["derived"]["kind"] == "replay_point"]
    answering = point["wire"][0]
    assert answering["message_roles"] == ["system", "user", "assistant", "user"]
    assert answering["watch_present"] == [True]
    assert point["derived"]["r2_class"] == "announce_and_stop"
    page = (out / "report.md").read_text()
    assert "driver `engine`, thinking `off`" in page
    assert "Background work after the answer was complete: 0 of 5 turns" in page

    # ---- 10. a run stored by the removed driver still reports and compares ----
    # Built from this run as that driver stored its runs: its metadata says `today`,
    # and its turns carry that path's own model calls (the router's, the thinking-level
    # classifier's: one token each, under their own purposes).
    as_today = tmp_path / "today-run"
    as_today.mkdir()
    stored = json.loads((out / report.RESULTS_FILE).read_text())
    stored["manifest"]["driver"] = "today"
    stored["manifest"]["run_id"] = "today-run"
    first = next(t for t in stored["turns"] if t["derived"]["kind"] == "thread")
    opening = min(first["wire"], key=lambda c: c["seq"])
    for offset, purpose in ((0.2, "route"), (0.1, "think_level")):
        first["wire"].append(
            wire_call(
                opening["seq"] - offset,
                purpose,
                ts=opening["ts_request"] - offset,
                options={"num_ctx": 4096, "num_predict": 1},
                done_reason="length",
                duration_s=0.05,
            )
        )
    (as_today / report.RESULTS_FILE).write_text(json.dumps(stored))

    rescored = suite.rescore(as_today, say=lambda _: None)
    old_first = next(t for t in rescored["turns"] if t["derived"]["kind"] == "thread")
    # read by shape alone, as every run of that driver always was: one token is a
    # classifier; the turn's own calls are counted as before: its two answering calls
    # (the second held back after the list, and dropped), and the small call that reads
    # whether the person asked about the list (no menu, 8 tokens: plain by its shape)
    assert old_first["derived"]["calls_by_kind"] == {
        "classifier": 2,
        "agent": 2,
        "plain": 1,
    }
    assert rescored["summary"]["health"]["calls"]["classifier"] == 2
    for part in ("r2", "r3", "r6"):
        assert rescored["summary"][part] == results["summary"][part], part
    assert "driver `today`" in (as_today / "report.md").read_text()
    # scored again, it gives the same numbers: a stored run's figures are stable
    again = suite.rescore(as_today, say=lambda _: None)
    for part in ("r1", "r2", "r3", "r6", "health"):
        assert again["summary"][part] == rescored["summary"][part], part

    comparison = compare.compare_runs([as_today], [out])
    assert comparison["sides"]["differs"]["driver"] == [["today"], ["engine"]]
    page = compare.render(comparison)
    assert (
        "**Differs between the sides:** " in page and "driver: today → engine" in page
    )
    assert "| R2 | Follow-through failures, all kinds |" in page
    assert cli.main(["--compare", str(as_today), str(out)]) == 0


def test_the_command_line_has_no_driver_choice_and_no_auto_thinking(
    capsys, monkeypatch
):
    def no_worker(*args, **kwargs):
        raise AssertionError("a worker was started")

    monkeypatch.setattr(suite, "run", no_worker)
    monkeypatch.setattr(hermetic, "check_labels_in_scratch", no_worker)
    for argv in (
        ["--driver", "engine", "--threads", "tiny"],
        ["--driver", "today", "--check-tools"],
        ["--thinking", "auto", "--threads", "tiny"],
        ["--thinking", "auto", "--check-tools"],
        ["--model-server", "http://localhost:1", "--threads", "tiny"],
        ["--server-log", "server.log", "--threads", "tiny"],
    ):
        with pytest.raises(SystemExit) as refused:
            cli.main(argv)
        assert refused.value.code == 2
    err = capsys.readouterr().err
    assert "unrecognized arguments: --driver" in err
    assert "unrecognized arguments: --model-server" in err
    assert "unrecognized arguments: --server-log" in err
    assert "invalid choice: 'auto'" in err

    assert cli.main(["--thinking", "off", "--list"]) == 0
    assert "tiny" in capsys.readouterr().out


def test_the_worker_has_no_driver_choice_and_no_auto_thinking(capsys):
    # refused while the arguments are read, before the worker touches its streams
    for argv in (["--driver", "engine"], ["--thinking", "auto"]):
        with pytest.raises(SystemExit) as refused:
            worker.main(argv)
        assert refused.value.code == 2
    err = capsys.readouterr().err
    assert "unrecognized arguments: --driver" in err
    assert "invalid choice: 'auto'" in err


def test_the_command_line_hands_the_thinking_level_to_the_run_and_the_label_check(
    monkeypatch, tmp_path
):
    seen = {}

    def run(config, say):
        seen["config"] = config
        raise suite.SuiteError("stopped by the test")

    chat, embeddings = stand_ins(monkeypatch, MODEL)

    def check(seed, scratch, **kwargs):
        assert embeddings.running and not chat.running  # it calls no answering model
        seen["check"] = kwargs
        raise hermetic.WorkerError("stopped by the test")

    monkeypatch.setattr(suite, "run", run)
    monkeypatch.setattr(hermetic, "check_labels_in_scratch", check)
    monkeypatch.setattr(hermetic, "seed_problems", lambda seed: [])
    argv = ["--thinking", "low", "--out", str(tmp_path)]
    assert cli.main([*argv, "--threads", "tiny"]) == 2
    assert seen["config"].thinking == "low"
    assert not hasattr(seen["config"], "driver")
    assert cli.main([*argv, "--check-tools"]) == 2
    assert seen["check"]["thinking"] == "low" and "driver" not in seen["check"]
    assert not embeddings.running
    # the default is the app's: thinking off
    assert cli.main(["--threads", "tiny", "--out", str(tmp_path)]) == 2
    assert seen["config"].thinking == "off"


def test_the_worker_command_carries_no_driver(tmp_path):
    worker_driver = hermetic.WorkerDriver(
        tmp_path,
        model_server_url="http://127.0.0.1:9",
        today="2024-05-15",
        log_path=tmp_path / "worker.log",
    )
    assert worker_driver.name == "engine"
    assert worker_driver._command[-2:] == ["--thinking", "off"]
    assert "--driver" not in worker_driver._command


def test_turn_results_stored_before_busy_after_s_still_load():
    stored = {
        "thread_id": "t",
        "text": "hi",
        "answer": "hello",
        "events": [{"t": 0.5, "kind": "delta", "text": "hello", "data": {}}],
        "submitted_at": 1.0,
        "duration_s": 0.5,
        "stop_state": None,
        "held_messages": 2,
    }
    assert TurnResult.from_json(stored).busy_after_s is None


def test_a_failing_model_call_is_carried_as_the_loops_own_ending(model_server, db, ran):
    """Not an acceptance item: the loop's model error is its own stop, not a surface
    error, because the loop does not raise."""
    model_server.script(httpx.ReadTimeout("slow"))
    result = driver_for(db).send(THREAD, "hi", "deny")
    assert result.stop_state == "model_error"
    assert "error" not in kinds(result)
