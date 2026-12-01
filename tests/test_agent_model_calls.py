"""The agent loop's model calls, end to end through the gateway.

Most agent tests script `_chat` itself. These run the REAL `_chat` against a scripted
model server, so they cover what only the wire shows: which model was asked, how each call
was labelled, the per-call records that land in the turn's trace, and what the loop does
when the gateway reports an overflow, a cut-off reply or a failure.
"""

import httpx
from fake_model_server import Stalled, final, overflow, piece, reply, tool_call

from assistant import agent, respond
from assistant.agent import tools
from assistant.jobs import Job, runner
from assistant.models import gateway
from assistant.router.decide import Decision
from assistant.trace import recorder

SPARK = "maternion/spark-x2.6:4b"
NEW_FIELDS = {
    "think",
    "stop_reason",
    "prompt_tokens",
    "cached_tokens",
    "output_tokens",
    "queue_ms",
    "load_ms",
    "read_ms",
    "write_ms",
    "first_token_ms",
    "first_content_ms",
    "total_ms",
    "window",
    "window_fill",
    "cut_off",
}


def _schemas(*names):
    return [{"type": "function", "function": {"name": n}} for n in names]


def _done(events):
    return next(e for e in events if e.kind == "done")


def _calls(events):
    return [e.data for e in events if e.kind == "model_call"]


# ---- 10. a traced agent turn carries one record per model call ----


def test_a_traced_agent_turn_records_every_model_call(model_server, monkeypatch):
    search = tool_call("search_knowledge", {"query": "copay"})
    model_server.script(
        final(
            tool_calls=[search], prompt_tokens=1200, cached_tokens=0, output_tokens=18
        ),
        reply(
            pieces=["Your copay ", "is $20."],
            prompt_tokens=1500,
            cached_tokens=1218,
            output_tokens=9,
        ),
    )
    monkeypatch.setattr(agent.loop, "_execute", lambda n, a: tools.ToolResult("ok"))
    schemas = _schemas("search_knowledge")

    events = list(
        agent.run_agent(
            "what is my copay?", [], schemas, think="low", turn_id="turn-42"
        )
    )

    # the answer still streams, and the turn still ends with the whole answer
    assert [e.text for e in events if e.kind == "delta"] == ["Your copay ", "is $20."]
    done = _done(events)
    assert done.text == "Your copay is $20."
    assert done.data["steps"] == 2
    assert (done.data["input_tokens"], done.data["output_tokens"]) == (2700, 27)
    assert (done.data["stop_reason"], done.data["cut_off"]) == ("stop", False)

    # one model_call event per model call, each before the events that follow from it
    kinds = [e.kind for e in events]
    assert kinds == [
        "model_call",
        "tool_call",
        "tool_result",
        "delta",
        "delta",
        "model_call",
        "done",
    ]

    # ...folded into the turn's trace record, with the fields the old trace never had
    record = recorder.record_turn("what is my copay?", events)
    first, second = record["model_calls"]
    assert NEW_FIELDS <= set(first) and NEW_FIELDS <= set(second)
    assert record["turn_id"] == "turn-42" == first["turn_id"] == second["turn_id"]
    assert (first["purpose"], first["lane"], first["model"]) == (
        "agent_step",
        "foreground",
        SPARK,
    )
    assert first["think"] == "low" and first["window"] == 16384
    assert (first["prompt_tokens"], first["output_tokens"]) == (1200, 18)
    assert (second["prompt_tokens"], second["cached_tokens"]) == (1500, 1218)
    assert second["window_fill"] == round(1500 / 16384, 4)
    assert first["first_token_ms"] is not None and first["first_content_ms"] is None
    assert second["first_content_ms"] is not None
    assert second["stop_reason"] == "stop" and second["cut_off"] is False

    # on the wire: labelled, the loop's menu and effort, the profile's sampling
    step_one, step_two = model_server.chats
    for sent in (step_one, step_two):
        assert (sent.purpose, sent.lane, sent.turn) == (
            "agent_step",
            "foreground",
            "turn-42",
        )
        assert sent.json["tools"] == schemas and sent.json["think"] == "low"
        assert sent.json["options"] == {
            "temperature": 1.0,
            "top_p": 0.95,
            "top_k": 0,
            "num_ctx": 16384,
        }
    # the assistant's tool-call turn went back whole, and nothing private rode with it
    resent = step_two.json["messages"][-2]
    assert resent == {"role": "assistant", "content": "", "tool_calls": [search]}


def test_a_run_without_a_turn_id_still_labels_its_calls_as_one_turn(
    model_server, monkeypatch
):
    model_server.script(
        final(tool_calls=[tool_call("search_knowledge", {"query": "x"})]), reply("done")
    )
    monkeypatch.setattr(agent.loop, "_execute", lambda n, a: tools.ToolResult("ok"))

    events = list(agent.run_agent("q", [], _schemas("search_knowledge")))

    first, second = model_server.chats
    assert first.turn and first.turn == second.turn
    assert recorder.record_turn("q", events)["turn_id"] == first.turn


# ---- 6. overflow ends the turn; a cut-off reply is flagged, never silent ----


def test_overflow_ends_the_turn_with_a_clear_message(model_server):
    model_server.script(overflow(17250, 16384))

    events = list(agent.run_agent("a very long conversation", [], _schemas()))

    done = _done(events)
    assert done.text == respond.CONTEXT_OVERFLOW_MESSAGE
    assert done.data["stopped"] == "context_overflow"
    assert done.data["error"] == "ContextOverflow"
    assert (done.data["stop_reason"], done.data["cut_off"]) == ("error", False)
    assert done.data["steps"] == 1 and "model_ms" in done.data  # cost still reported
    # the user is told live, in words that are not the busy-model apology
    told = "".join(e.text for e in events if e.kind == "delta")
    assert respond.CONTEXT_OVERFLOW_MESSAGE in told
    assert respond.MODEL_BUSY_MESSAGE not in told and "too long" in told
    # the refused call is in the trace, with how far over it was
    [call] = _calls(events)
    assert (call["stop_reason"], call["error"]) == ("error", "ContextOverflow")
    assert call["prompt_tokens"] == 17250 and call["window_fill"] > 1
    assert len(model_server.chats) == 1  # no retry, no trimming, no second attempt


def test_overflow_in_the_middle_of_a_turn_keeps_what_was_done(
    model_server, monkeypatch
):
    # A tool result pushes the conversation past the window on the NEXT call.
    model_server.script(
        final(tool_calls=[tool_call("web_fetch", {"url": "https://example.com"})]),
        overflow(16900, 16384),
    )
    monkeypatch.setattr(agent.loop, "_execute", lambda n, a: tools.ToolResult("page"))

    events = list(agent.run_agent("read that page", [], _schemas("web_fetch")))

    done = _done(events)
    assert done.data["stopped"] == "context_overflow" and done.data["steps"] == 2
    assert [e.kind for e in events if e.kind in ("tool_call", "tool_result")] == [
        "tool_call",
        "tool_result",
    ]
    assert [c["error"] for c in _calls(events)] == [None, "ContextOverflow"]


def test_overflow_reaches_the_user_through_the_turn_handler(model_server, monkeypatch):
    monkeypatch.setattr(
        respond, "decide", lambda *_a, **_k: Decision(route="local", label="chat")
    )
    model_server.script(overflow(17250, 16384))

    events = list(respond.respond("hello again", []))

    assert events[-1].kind == "done"
    assert events[-1].text == respond.CONTEXT_OVERFLOW_MESSAGE
    record = recorder.record_turn("hello again", events)
    assert record["answer"] == respond.CONTEXT_OVERFLOW_MESSAGE
    assert record["tokens"]["stopped"] == "context_overflow"
    assert record["model_calls"][0]["error"] == "ContextOverflow"


def test_a_cut_off_answer_is_flagged_in_the_done_data(model_server):
    # W2 only REPORTS it: the loop still returns the truncated text as the answer (acting
    # on a cut-off reply belongs to the turn engine). But it can no longer pass unnoticed.
    model_server.script(
        reply("The three primary colours are red, yellow and", done_reason="length")
    )

    events = list(agent.run_agent("q", [], _schemas()))

    done = _done(events)
    assert done.text == "The three primary colours are red, yellow and"
    assert (done.data["stop_reason"], done.data["cut_off"]) == ("length", True)
    assert "stopped" not in done.data  # the loop's own behaviour is unchanged
    assert _calls(events)[0]["cut_off"] is True


def test_a_failed_model_call_is_in_the_trace_and_ends_the_turn_gracefully(
    model_server,
):
    model_server.script(piece("The answer is ") + b'{"error": "runner crashed"}\n')

    events = list(agent.run_agent("q", [], _schemas()))

    done = _done(events)
    assert done.text == respond.MODEL_BUSY_MESSAGE
    assert (done.data["stopped"], done.data["error"]) == (
        "model_error",
        "ModelServerError",
    )
    assert done.data["stop_reason"] == "error"
    deltas = [e.text for e in events if e.kind == "delta"]
    assert deltas[0] == "The answer is "  # the partial survives, visibly cut off
    assert respond.MODEL_BUSY_MESSAGE in deltas[-1]
    [call] = _calls(events)
    assert (call["stop_reason"], call["error"]) == ("error", "ModelServerError")


def test_a_timeout_is_still_the_busy_model_ending(model_server):
    model_server.script(httpx.ReadTimeout("no token for 180 s"))
    events = list(agent.run_agent("q", [], _schemas()))
    done = _done(events)
    assert (done.data["stopped"], done.data["error"]) == ("model_error", "ReadTimeout")
    assert _calls(events)[0]["error"] == "ReadTimeout"


# ---- 7 (at the loop). a stray think tag never reaches the answer ----


def test_a_stray_think_tag_never_reaches_the_answer(model_server):
    model_server.script(reply(pieces=["</th", "ink>", "Hello ", "Emma."]))
    events = list(agent.run_agent("hi", [], _schemas()))
    assert [e.text for e in events if e.kind == "delta"] == ["Hello ", "Emma."]
    assert _done(events).text == "Hello Emma."


# ---- 9. the model that answers is read at every call ----


def test_changing_the_primary_model_changes_the_next_agent_request(model_server):
    list(agent.run_agent("hi", [], _schemas()))
    gateway.set_primary_model("qwen3.5:9b-q4_K_M")
    events = list(agent.run_agent("hi again", [], _schemas()))

    before, after = model_server.chats
    assert before.json["model"] == SPARK
    assert after.json["model"] == "qwen3.5:9b-q4_K_M"
    # ...and the sampling follows the new model's profile (qwen: the server default)
    assert after.json["options"] == {"num_ctx": 16384}
    assert _calls(events)[0]["model"] == "qwen3.5:9b-q4_K_M"


def test_the_turn_handler_reports_the_model_that_answered(model_server, monkeypatch):
    monkeypatch.setattr(
        respond, "decide", lambda *_a, **_k: Decision(route="local", label="chat")
    )
    gateway.set_primary_model("another-model:2b")

    events = list(respond.respond("hello", []))

    assert model_server.chats[-1].json["model"] == "another-model:2b"
    assert (
        events[-1].data["model"] == "another-model:2b"
    )  # the trace agrees with the wire
    # the turn's trace also carries how the final call stopped
    record = recorder.record_turn("hello", events)
    assert record["model"] == "another-model:2b"
    assert record["tokens"]["stop_reason"] == "stop"
    assert record["tokens"]["cut_off"] is False


# ---- lanes and turn ids ----


def test_a_headless_job_runs_in_the_background_lane(model_server, monkeypatch):
    written = []
    monkeypatch.setattr(runner, "write_trace", written.append)

    runner.run_job(Job(id="j", title="J", prompt="say hi", tools=[]))

    assert [sent.lane for sent in model_server.chats] == ["background"]
    [record] = written
    assert record["model_calls"][0]["lane"] == "background"
    assert record["turn_id"] == model_server.chats[0].turn


def test_a_resumed_turn_is_the_same_turn(model_server, monkeypatch):
    write = tool_call("add_reminder", {"text": "x", "date": "2024-05-16"})
    model_server.script(final(tool_calls=[write]), reply("Reminder set."))
    monkeypatch.setattr(agent.loop, "_execute", lambda n, a: tools.ToolResult("ok"))
    schemas = _schemas("add_reminder")

    paused = list(agent.run_agent("remind me", [], schemas, turn_id="turn-7"))
    ask = paused[-1]
    assert ask.kind == "approval_request" and ask.data["resume"]["turn_id"] == "turn-7"

    resumed = list(
        agent.resume_agent(
            ask.data["state"],
            ask.text,
            ask.data["args"],
            True,
            schemas,
            resume=ask.data["resume"],
        )
    )

    assert _done(resumed).text == "Reminder set."
    assert [sent.turn for sent in model_server.chats] == ["turn-7", "turn-7"]
    whole_turn = recorder.record_turn("remind me", paused + resumed)
    assert whole_turn["turn_id"] == "turn-7" and len(whole_turn["model_calls"]) == 2


# ---- both surfaces ignore the new event kind ----


def test_the_gui_ignores_a_model_call_event(monkeypatch):
    import copy

    from assistant.gui import chat

    traced = []
    monkeypatch.setattr(chat, "capture", lambda text, events: traced.append(events))
    monkeypatch.setattr(chat.surface, "finish_in_background", lambda stream: None)
    display = [
        {"role": "user", "content": "q"},
        {"role": "assistant", "content": "partial answer"},
    ]
    ctx = chat._context(
        display, {"ids": [], "texts": []}, "q", "t-model-call", answer="partial answer"
    )
    before = copy.deepcopy(ctx)

    chat._fold(respond.Event("model_call", data={"id": "c1"}), ctx)
    assert ctx == before  # nothing rendered, nothing lost

    stream = iter(
        [
            respond.Event("model_call", data={"id": "c1"}),
            respond.Event("done", text="partial answer"),
        ]
    )
    frames = list(chat._drive(stream, ctx, {}))
    assert frames and frames[-1][1][-1]["content"].startswith("partial answer")
    assert "c1" not in frames[-1][3]  # not in the Flow tab either
    assert [[e.kind for e in events] for events in traced] == [
        ["model_call", "done"]
    ]  # kept for the trace


def test_the_cli_ignores_a_model_call_event(capsys):
    import assistant

    state, events = {"answer": "", "started": False}, []
    stream = iter(
        [
            respond.Event("model_call", data={"id": "c1", "purpose": "agent_step"}),
            respond.Event("delta", text="hi"),
            respond.Event("model_call", data={"id": "c2", "purpose": "agent_step"}),
            respond.Event("done", text="hi"),
        ]
    )

    assert assistant._consume(stream, events, state) is None
    printed = capsys.readouterr().out
    assert (
        state["answer"] == "hi" and "agent_step" not in printed and "c1" not in printed
    )
    assert len(events) == 4  # still collected, so the trace gets them


# ---- abandoning a turn stops the model ----


def test_dropping_a_turn_mid_answer_stops_the_model_and_frees_it(model_server):
    body = Stalled(piece("Once upon a time"))
    model_server.script(body)
    turn = agent.run_agent("tell me a story", [], _schemas())
    first = next(turn)
    assert (first.kind, first.text) == ("delta", "Once upon a time")

    turn.close()  # the surface went away mid-answer

    assert body.closed.is_set()  # the connection was closed: the server stops writing
    assert (
        gateway.chat(
            [{"role": "user", "content": "next"}], purpose="eval", timeout=1
        ).content
        == "ok"
    )


# ---- the model is told what day it is, whatever the instructions ----


def test_every_system_prompt_states_the_date_the_weekday_and_the_week_ahead(
    model_server,
):
    """Only the action prompt used to state the date, and none stated the weekday. A
    look-up turn sent down another route asked the calendar about an invented year, and
    "friday" was booked on a Thursday. The date is now added in the one place every
    route's instructions pass through."""
    model_server.script(reply("ok"), reply("ok"), reply("ok"))
    schemas = _schemas("list_events")
    list(agent.run_agent("what's on my calendar today?", [], schemas))
    for system in (respond.FACT_SYSTEM, respond.CHAT_SYSTEM):
        list(
            agent.run_agent("what's on my calendar today?", [], schemas, system=system)
        )

    said = [chat.json["messages"][0] for chat in model_server.chats]
    assert [message["role"] for message in said] == ["system"] * 3
    today = "Today is Wednesday, 2024-05-15. The next seven days: Thursday 2024-05-16, "
    for message in said:
        assert today in message["content"]
        assert message["content"].endswith("Wednesday 2024-05-22.")
        assert message["content"].count("Today is") == 1  # said once, not twice
    assert said[1]["content"].startswith(respond.FACT_SYSTEM)
    assert said[2]["content"].startswith(respond.CHAT_SYSTEM)
