"""The model gateway: the one door to the model server.

Model-free. Every test talks to a scripted server behind `httpx.MockTransport`
(fake_model_server.py), or — for the two that must prove something about real sockets —
to a bare listener the test opens on localhost. No test needs a model server.
"""

import importlib.util
import json
import re
import socket
import threading
import time
from datetime import date
from pathlib import Path

import httpx
import pytest
from fake_model_server import (
    Stalled,
    final,
    label_logprobs,
    overflow,
    piece,
    reply,
    tool_call,
)

from assistant import machine
from assistant.models import gateway

MSG = [{"role": "user", "content": "hi"}]
SPARK = "maternion/spark-x2.6:4b"
FIELDS = {
    "id",
    "ts",
    "purpose",
    "lane",
    "turn_id",
    "model",
    "think",
    "window",
    "prompt_tokens",
    "cached_tokens",
    "output_tokens",
    "stop_reason",
    "queue_ms",
    "load_ms",
    "read_ms",
    "write_ms",
    "first_token_ms",
    "first_content_ms",
    "total_ms",
    "window_fill",
    "cut_off",
    "error",
}


def _in_thread(fn):
    """Run `fn` on another thread; the returned box gets its `value` or its `error`."""
    box: dict = {}

    def run():
        try:
            box["value"] = fn()
        except BaseException as exc:  # noqa: BLE001 — handed to the asserting thread
            box["error"] = exc

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread, box


def _until(condition, seconds: float = 5.0) -> None:
    give_up = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < give_up, "the condition never became true"
        time.sleep(0.005)


def _hold_the_slot(model_server, purpose: str = "agent_step"):
    """Start a streamed call that has delivered one chunk and then gone quiet: it holds
    the gate until the test finishes it (`body.finish()`, then drain the stream)."""
    body = Stalled(piece("a"), final())
    model_server.script(body)
    stream = gateway.stream_chat(MSG, purpose=purpose)
    assert next(stream).content == "a"
    return stream, body


# ---------------------------------------------------------------------------
# 1. One window, one keep-alive, never trimmed — whatever the caller passes
# ---------------------------------------------------------------------------


def test_every_generation_request_carries_the_window_and_the_keep_alive(model_server):
    gateway.chat(MSG, purpose="eval")
    gateway.chat(
        MSG,
        purpose="distill",
        lane="background",
        options={"temperature": 0, "num_predict": 4000},
        format_schema={"type": "object"},
        timeout=600,
    )
    list(gateway.stream_chat(MSG, purpose="agent_step", tools=[], think="low"))
    gateway.chat(MSG, purpose="route", logprobs=True, top_logprobs=8)

    assert len(model_server.chats) == 4
    for seen in model_server.chats:
        assert seen.json["options"]["num_ctx"] == gateway.DEFAULT_WINDOW == 16384
        assert seen.json["keep_alive"] == "30m"
        assert seen.json["truncate"] is False and seen.json["shift"] is False
    # the caller's sampling rides next to the window, it does not replace it
    assert model_server.chats[1].json["options"] == {
        "temperature": 0,
        "num_predict": 4000,
        "num_ctx": 16384,
    }


def test_a_caller_cannot_choose_the_window(model_server):
    with pytest.raises(TypeError, match="num_ctx"):
        gateway.chat(MSG, purpose="eval", options={"num_ctx": 8192})
    with pytest.raises(TypeError, match="num_ctx"):  # not even the "right" value
        gateway.stream_chat(MSG, purpose="eval", options={"num_ctx": 16384})
    with pytest.raises(TypeError, match="num_batch"):  # nor any other load-time option
        gateway.chat(MSG, purpose="eval", options={"num_batch": 256})
    assert model_server.requests == []  # refused before anything was sent


def test_the_window_table_is_the_one_place_a_window_is_decided(
    model_server, monkeypatch
):
    assert gateway.window_for(SPARK) == 16384
    assert gateway.window_for("some-other-model:1b") == 16384
    small = machine.Model(window=4096)
    monkeypatch.setattr(gateway, "_chat", machine.Chat(models={"small:1b": small}))
    assert gateway.window_for("small:1b") == 4096  # a model's own entry

    gateway.chat(MSG, purpose="eval", model="small:1b")
    assert model_server.chats[-1].json["options"]["num_ctx"] == 4096


def test_every_request_about_a_model_carries_the_same_load_time_settings(
    model_server,
):
    # `num_ctx` and `shift` decide how the server LOADS the model; a request that says
    # anything else makes it restart. So the warm-up, every kind of generation call and
    # the unload must all say the same thing — or the warm-up itself would load a
    # configuration the first real call then has to restart.
    tool = {"type": "function", "function": {"name": "t", "parameters": {}}}
    gateway.warm()
    gateway.chat(MSG, purpose="route", logprobs=True, top_logprobs=8)  # classifier
    gateway.chat(MSG, purpose="distill", format_schema={"type": "object"})  # structured
    gateway.chat(MSG, purpose="suggest", tools=[tool], lane="background")
    list(gateway.stream_chat(MSG, purpose="agent_step", tools=[tool], think="low"))
    list(gateway.stream_chat(MSG, purpose="agent_step", think="high"))
    gateway.release()

    about_the_model = [r for r in model_server.requests if r.path == "/api/chat"]
    assert [r.purpose for r in about_the_model] == [
        "warm",
        "route",
        "distill",
        "suggest",
        "agent_step",
        "agent_step",
        "release",
    ]
    settings = {
        (r.json["options"]["num_ctx"], r.json["shift"]) for r in about_the_model
    }
    assert settings == {(16384, False)}
    assert all(r.json["truncate"] is False for r in about_the_model)


def test_keep_loaded_pins_the_model_warms_it_and_releases_it_at_exit(
    model_server, monkeypatch
):
    at_exit = []
    monkeypatch.setattr(gateway.atexit, "register", at_exit.append)

    gateway.keep_loaded().join(5)  # the warm-up runs on its own thread

    warm = model_server.requests[0]
    assert warm.purpose == "warm" and warm.json["messages"] == []
    assert warm.json["model"] == SPARK and warm.json["keep_alive"] == -1

    gateway.chat(MSG, purpose="eval")
    assert model_server.chats[-1].json["keep_alive"] == -1  # every request from now on

    assert at_exit == [gateway.release]
    at_exit[0]()  # what a clean exit runs
    unload = model_server.requests[-1]
    assert unload.purpose == "release"
    assert unload.json["model"] == SPARK and unload.json["keep_alive"] == 0
    assert unload.json["messages"] == []


def test_release_unloads_every_model_this_process_loaded_and_only_once(model_server):
    gateway.chat(MSG, purpose="eval", model="judge:9b")
    gateway.chat(MSG, purpose="eval")
    gateway.release()
    gateway.release()  # nothing left to unload
    unloaded = [
        r.json["model"] for r in model_server.requests if r.purpose == "release"
    ]
    assert sorted(unloaded) == ["judge:9b", SPARK]


def test_warm_up_and_release_never_raise_when_the_server_is_down():
    # The conftest transport refuses every connection, like a stopped model server.
    gateway._warm_quietly()
    gateway._loaded.add(SPARK)
    gateway.release()
    with pytest.raises(httpx.ConnectError):
        gateway.warm()  # the plain call still tells its caller


# ---------------------------------------------------------------------------
# 2. The address comes from the environment at call time; every request is labelled
# ---------------------------------------------------------------------------


def test_the_address_is_read_from_the_environment_at_call_time(
    model_server, monkeypatch
):
    monkeypatch.delenv(gateway.SERVER_URL_ENV, raising=False)
    gateway.chat(MSG, purpose="eval")
    monkeypatch.setenv("ASSISTANT_MODEL_SERVER_URL", "http://tap.test:9999/")
    gateway.chat(MSG, purpose="eval")
    gateway.embed(["x"], model="nomic-embed-text", purpose="embed")
    gateway.list_models(purpose="list_models")
    gateway.warm()

    assert [seen.url for seen in model_server.requests] == [
        "http://localhost:11434/api/chat",
        "http://tap.test:9999/api/chat",
        "http://tap.test:9999/api/embed",
        "http://tap.test:9999/api/tags",
        "http://tap.test:9999/api/chat",
    ]


def test_every_request_says_who_is_asking_and_why(model_server, model_calls):
    gateway.chat(MSG, purpose="summary", lane="background", turn_id="turn-1")
    list(gateway.stream_chat(MSG, purpose="agent_step", turn_id="turn-2"))
    gateway.chat(MSG, purpose="route")
    gateway.embed(["x"], model="nomic-embed-text", purpose="embed", lane="background")
    gateway.list_models(purpose="list_models")
    gateway.warm()

    labels = [(r.purpose, r.lane, r.turn) for r in model_server.requests]
    assert labels == [
        ("summary", "background", "turn-1"),
        ("agent_step", "foreground", "turn-2"),
        ("route", "foreground", None),  # no turn id supplied -> no turn header
        ("embed", "background", None),
        ("list_models", "foreground", None),
        ("warm", "background", None),
    ]
    assert "x-assistant-turn" not in model_server.requests[2].headers
    # each request also names its own record, so a wire tap can join the two exactly
    sent_ids = [r.headers["x-assistant-call"] for r in model_server.requests]
    assert sent_ids == [record["id"] for record in model_calls]


def test_purpose_and_lane_are_required_and_checked(model_server):
    with pytest.raises(TypeError):
        gateway.chat(MSG)  # no purpose
    with pytest.raises(TypeError):
        gateway.embed(["x"], model="nomic-embed-text")
    with pytest.raises(ValueError, match="purpose"):
        gateway.chat(MSG, purpose="Agent Step")
    with pytest.raises(ValueError, match="lane"):
        gateway.chat(MSG, purpose="eval", lane="urgent")
    assert model_server.requests == []


# ---------------------------------------------------------------------------
# 3. One record per call — success, error or cancel; listeners can never break a call
# ---------------------------------------------------------------------------


def test_one_record_per_call_with_every_field(model_server, model_calls):
    model_server.script(
        piece(thinking="let me think")
        + piece("REPLY-")
        + piece("TEXT")
        + final(
            prompt_tokens=4096,
            cached_tokens=4000,
            output_tokens=7,
            load_ms=6,
            read_ms=210,
            write_ms=54,
        )
    )
    result = gateway.chat(
        [{"role": "user", "content": "PROMPT-TEXT"}],
        purpose="summary",
        lane="background",
        turn_id="turn-9",
        think="low",
    )

    assert result.content == "REPLY-TEXT" and result.thinking == "let me think"
    [record] = model_calls
    assert record == result.record and set(record) == FIELDS
    assert len(record["id"]) == 12 and record["ts"].startswith(str(date.today()))
    assert (record["purpose"], record["lane"], record["turn_id"]) == (
        "summary",
        "background",
        "turn-9",
    )
    assert (record["model"], record["think"], record["window"]) == (SPARK, "low", 16384)
    assert (record["prompt_tokens"], record["cached_tokens"]) == (4096, 4000)
    assert record["output_tokens"] == 7 and record["window_fill"] == 0.25
    assert (record["load_ms"], record["read_ms"], record["write_ms"]) == (6, 210, 54)
    assert record["queue_ms"] >= 0
    assert 0 <= record["first_token_ms"] <= record["first_content_ms"]
    assert record["first_content_ms"] <= record["total_ms"]
    assert record["stop_reason"] == "stop" and record["cut_off"] is False
    assert record["error"] is None
    # privacy and size: neither the prompt nor the reply is in the record
    dumped = json.dumps(record)
    assert "PROMPT-TEXT" not in dumped and "REPLY-TEXT" not in dumped
    assert "let me think" not in dumped


def test_a_streamed_call_leaves_the_same_record(model_server, model_calls):
    model_server.script(
        reply(pieces=["one ", "two"], prompt_tokens=100, output_tokens=2)
    )
    stream = gateway.stream_chat(MSG, purpose="agent_step", turn_id="turn-3")
    assert stream.result is None and stream.record is None  # nothing sent yet

    assert [chunk.content for chunk in stream] == ["one ", "two"]

    [record] = model_calls
    assert record == stream.record == stream.result.record and set(record) == FIELDS
    assert stream.result.content == "one two"
    assert (record["purpose"], record["turn_id"]) == ("agent_step", "turn-3")
    assert (record["prompt_tokens"], record["output_tokens"]) == (100, 2)
    assert record["stop_reason"] == "stop" and record["first_content_ms"] is not None


def test_every_request_leaves_a_record_not_only_generation(model_server, model_calls):
    gateway.embed(["a", "b"], model="nomic-embed-text", purpose="embed")
    gateway.list_models(purpose="list_models")
    gateway.warm()
    gateway.release()

    assert [r["purpose"] for r in model_calls] == [
        "embed",
        "list_models",
        "warm",
        "release",
    ]
    assert all(set(r) == FIELDS for r in model_calls)
    embed, listing, warm, release = model_calls
    assert embed["model"] == "nomic-embed-text" and embed["prompt_tokens"] == 6
    assert embed["window"] is None and embed["queue_ms"] == 0  # not gated
    assert listing["model"] is None
    assert warm["stop_reason"] == "load" and release["stop_reason"] == "unload"


def test_a_failed_call_still_leaves_a_record(model_server, model_calls):
    model_server.script(
        httpx.Response(500, json={"error": "the runner fell over"}),
        httpx.ReadTimeout("no token for 180 s"),
    )
    with pytest.raises(httpx.HTTPStatusError, match="the runner fell over"):
        gateway.chat(MSG, purpose="eval")
    with pytest.raises(httpx.ReadTimeout):
        list(gateway.stream_chat(MSG, purpose="agent_step"))

    assert [(r["stop_reason"], r["error"]) for r in model_calls] == [
        ("error", "HTTPStatusError"),
        ("error", "ReadTimeout"),
    ]
    assert all(set(r) == FIELDS for r in model_calls)
    assert all(r["total_ms"] >= 0 and r["cut_off"] is False for r in model_calls)


def test_embedding_failures_are_recorded_too(model_calls):
    with pytest.raises(httpx.ConnectError):  # the offline conftest transport
        gateway.embed(["x"], model="nomic-embed-text", purpose="embed")
    [record] = model_calls
    assert (record["stop_reason"], record["error"]) == ("error", "ConnectError")


def test_an_error_inside_the_stream_is_raised_not_swallowed(model_server, model_calls):
    # The server can fail after it has started answering. Before the gateway this chunk
    # was skipped and the half-reply came back as a normal answer.
    model_server.script(piece("half a rep") + b'{"error": "runner crashed"}\n')
    stream = gateway.stream_chat(MSG, purpose="agent_step")
    delivered = []
    with pytest.raises(gateway.ModelServerError, match="runner crashed"):
        for chunk in stream:
            delivered.append(chunk.content)

    assert delivered == ["half a rep"]
    assert stream.result is None
    assert stream.record["error"] == "ModelServerError" == model_calls[-1]["error"]
    # ...and it is an httpx error, so the app's "model didn't respond" paths catch it
    assert issubclass(gateway.ModelServerError, httpx.HTTPError)


def test_a_stream_that_ends_without_its_final_chunk_is_an_error(model_server):
    model_server.script(piece("the model was restarted under u"))  # and then nothing
    with pytest.raises(gateway.ModelServerError, match="before finishing"):
        gateway.chat(MSG, purpose="eval")


def test_a_garbled_line_is_a_server_failure_not_a_malformed_answer(model_server):
    # It must not surface as a ValueError: callers treat THAT as "the model's output was
    # malformed, ask again" (structured output) or "no recap, fall back" (compaction).
    model_server.script(piece("fine so far") + b"<html>502 Bad Gateway</html>\n")
    with pytest.raises(gateway.ModelServerError, match="not JSON") as caught:
        gateway.chat(MSG, purpose="eval")
    assert not isinstance(caught.value, ValueError)


def test_a_failing_listener_never_fails_the_call(model_server):
    seen = []

    def broken(record):
        raise OSError("disk full")

    gateway.add_listener(broken)
    gateway.add_listener(seen.append)
    try:
        assert gateway.chat(MSG, purpose="eval").content == "ok"
        assert gateway.embed(["x"], model="nomic-embed-text", purpose="embed")
    finally:
        gateway.remove_listener(broken)
        gateway.remove_listener(seen.append)
    assert [r["purpose"] for r in seen] == [
        "eval",
        "embed",
    ]  # later listeners still ran

    gateway.chat(MSG, purpose="eval")
    assert len(seen) == 2  # removed listeners hear nothing more


def test_the_default_listener_appends_json_lines_per_day(
    model_server, tmp_path, monkeypatch
):
    monkeypatch.setattr(gateway, "CALL_LOG_DIR", tmp_path / "traces" / "model_calls")
    gateway.add_listener(gateway.log_call)
    try:
        gateway.chat(MSG, purpose="eval")
        gateway.embed(["x"], model="nomic-embed-text", purpose="embed")
    finally:
        gateway.remove_listener(gateway.log_call)

    [path] = (tmp_path / "traces" / "model_calls").iterdir()
    assert path.name == f"{date.today()}.jsonl"
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    assert [row["purpose"] for row in rows] == ["eval", "embed"]
    assert set(rows[0]) == FIELDS


def test_a_log_that_cannot_be_written_never_fails_a_call(
    model_server, tmp_path, monkeypatch
):
    blocker = tmp_path / "not-a-directory"
    blocker.write_text("")
    monkeypatch.setattr(gateway, "CALL_LOG_DIR", blocker / "model_calls")
    gateway.add_listener(gateway.log_call)
    try:
        assert gateway.chat(MSG, purpose="eval").content == "ok"
    finally:
        gateway.remove_listener(gateway.log_call)


def test_a_new_process_logs_calls_and_uses_the_finite_keep_alive():
    # conftest switches the file listener off for the suite; a fresh copy of the module
    # shows what a real process starts with.
    spec = importlib.util.spec_from_file_location("gateway_fresh", gateway.__file__)
    fresh = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fresh)
    assert fresh._listeners == [fresh.log_call]
    assert fresh.CALL_LOG_DIR == Path("data/traces/model_calls")
    assert fresh._keep_alive == "30m" and fresh.primary_model() == SPARK


# ---------------------------------------------------------------------------
# 4. The lane gate: one generation at a time, foreground first, always released
# ---------------------------------------------------------------------------


def test_foreground_is_served_before_background_when_the_slot_is_busy(
    model_server, model_calls
):
    first, body = _hold_the_slot(model_server)
    model_server.script(reply("second"), reply("third"))

    # The background call arrives FIRST, the foreground call after it.
    background, bg = _in_thread(
        lambda: gateway.chat(MSG, purpose="distill", lane="background")
    )
    _until(lambda: gateway.waiting()["background"] == 1)
    foreground, fg = _in_thread(lambda: gateway.chat(MSG, purpose="route"))
    _until(lambda: gateway.waiting() == {"foreground": 1, "background": 1})
    assert len(model_server.chats) == 1  # neither has reached the server
    time.sleep(0.06)

    body.finish()
    list(first)  # the running call ends: the gate opens
    foreground.join(5)
    background.join(5)

    assert [seen.purpose for seen in model_server.chats] == [
        "agent_step",
        "route",  # the foreground call overtook the background call that came first
        "distill",
    ]
    assert fg["value"].content == "second" and bg["value"].content == "third"
    waited = {record["purpose"]: record["queue_ms"] for record in model_calls}
    assert waited["agent_step"] < 50  # nobody ahead of it
    assert waited["route"] >= 50 and waited["distill"] >= waited["route"]
    assert gateway.waiting() == {"foreground": 0, "background": 0}


def test_calls_in_the_same_lane_are_served_in_arrival_order(model_server):
    first, body = _hold_the_slot(model_server)
    threads = []
    for position, purpose in enumerate(("summary", "distill", "suggest"), start=1):
        threads.append(
            _in_thread(
                lambda purpose=purpose: gateway.chat(
                    MSG, purpose=purpose, lane="background"
                )
            )[0]
        )
        _until(lambda position=position: gateway.waiting()["background"] == position)

    body.finish()
    list(first)
    for thread in threads:
        thread.join(5)

    assert [seen.purpose for seen in model_server.chats] == [
        "agent_step",
        "summary",
        "distill",
        "suggest",
    ]


def test_only_generation_for_the_same_model_queues(model_server):
    first, body = _hold_the_slot(model_server)
    # While the chat model's slot is held: embeddings (a different model), the model
    # list, and generation on another model all go straight through.
    assert gateway.embed(["x"], model="nomic-embed-text", purpose="embed") == [
        [0.0, 1.0, 0.0]
    ]
    assert SPARK in gateway.list_models(purpose="list_models")
    assert (
        gateway.chat(MSG, purpose="eval", model="judge:9b", timeout=2).content == "ok"
    )

    body.finish()
    list(first)


def test_a_call_that_waits_too_long_for_the_gate_fails_as_a_busy_model(
    model_server, model_calls
):
    first, body = _hold_the_slot(model_server)

    with pytest.raises(httpx.PoolTimeout, match="busy"):
        gateway.chat(MSG, purpose="route", timeout=0.05)

    record = model_calls[-1]
    assert (record["stop_reason"], record["error"]) == ("error", "PoolTimeout")
    assert record["queue_ms"] >= 50
    assert len(model_server.chats) == 1  # it never reached the server
    assert gateway.waiting() == {"foreground": 0, "background": 0}

    body.finish()
    list(first)
    assert gateway.chat(MSG, purpose="route", timeout=2).content == "ok"


def test_the_gate_is_released_on_error(model_server):
    model_server.script(
        httpx.Response(500, json={"error": "boom"}),
        httpx.ReadTimeout("stalled"),
        piece("half") + b'{"error": "died"}\n',
        overflow(20000, 16384),
    )
    with pytest.raises(httpx.HTTPStatusError):
        gateway.chat(MSG, purpose="eval")
    with pytest.raises(httpx.ReadTimeout):
        gateway.chat(MSG, purpose="eval")
    with pytest.raises(gateway.ModelServerError):
        list(gateway.stream_chat(MSG, purpose="agent_step"))
    with pytest.raises(gateway.ContextOverflow):
        gateway.chat(MSG, purpose="eval")

    # A stuck gate would make this wait out its timeout and raise PoolTimeout.
    assert gateway.chat(MSG, purpose="eval", timeout=1).content == "ok"


def test_the_gate_is_released_on_cancel(model_server, model_calls):
    body = Stalled(piece("so far"))
    model_server.script(body)
    stream = gateway.stream_chat(MSG, purpose="agent_step")
    reader, box = _in_thread(lambda: [chunk.content for chunk in stream])
    assert body.stalled.wait(5)

    stream.cancel()
    reader.join(5)

    assert box["value"] == ["so far"]
    assert model_calls[-1]["stop_reason"] == "cancelled"
    assert gateway.chat(MSG, purpose="eval", timeout=1).content == "ok"


def test_the_gate_is_released_when_a_stream_is_closed_early(model_server, model_calls):
    body = Stalled(piece("a"))
    model_server.script(body)
    stream = gateway.stream_chat(MSG, purpose="agent_step")
    next(stream)

    stream.close()  # the consumer walks away mid-reply

    assert (
        body.closed.is_set()
    )  # the connection was closed: the server stops generating
    record = model_calls[-1]
    assert (record["stop_reason"], record["error"]) == ("cancelled", None)
    assert gateway.chat(MSG, purpose="eval", timeout=1).content == "ok"


def test_the_gate_is_released_when_the_generator_around_a_stream_is_closed(
    model_server,
):
    # How the agent loop holds a stream: inside its own generator. When a surface drops
    # that generator mid-answer, the close has to travel all the way down.
    body = Stalled(piece("a"))
    model_server.script(body)

    def consumer():
        stream = gateway.stream_chat(MSG, purpose="agent_step")
        try:
            for chunk in stream:
                yield chunk.content
        finally:
            stream.close()

    turn = consumer()
    assert next(turn) == "a"
    turn.close()

    assert body.closed.is_set()
    assert gateway.chat(MSG, purpose="eval", timeout=1).content == "ok"


def test_the_gate_is_released_when_an_unfinished_stream_is_garbage_collected(
    model_server, model_calls
):
    body = Stalled(piece("a"))
    model_server.script(body)
    stream = gateway.stream_chat(MSG, purpose="agent_step")
    next(stream)

    del stream  # dropped unfinished and never closed; no gc.collect() on purpose

    assert body.closed.is_set()
    assert model_calls[-1]["stop_reason"] == "cancelled"
    assert gateway.chat(MSG, purpose="eval", timeout=1).content == "ok"


def test_a_stream_that_was_never_started_holds_nothing(model_server, model_calls):
    stream = gateway.stream_chat(MSG, purpose="agent_step")
    stream.close()
    del stream
    assert model_server.requests == [] and model_calls == []
    assert gateway.chat(MSG, purpose="eval", timeout=1).content == "ok"


# ---------------------------------------------------------------------------
# 5. Cancel from another thread — including before the first chunk
# ---------------------------------------------------------------------------


def test_cancel_stops_a_stream_blocked_waiting_for_its_first_chunk(
    model_server, model_calls
):
    silent = Stalled()  # the model is reading the prompt: not one chunk yet
    model_server.script(silent)
    stream = gateway.stream_chat(MSG, purpose="agent_step")
    reader, box = _in_thread(lambda: list(stream))
    assert silent.stalled.wait(5)

    started = time.perf_counter()
    stream.cancel()
    reader.join(5)

    assert not reader.is_alive() and time.perf_counter() - started < 0.3
    assert box["value"] == []
    assert stream.result.stop_reason == "cancelled" and stream.result.content == ""
    assert silent.closed.is_set()  # the server was told to stop
    record = model_calls[-1]
    assert (record["stop_reason"], record["error"]) == ("cancelled", None)
    assert record["first_token_ms"] is None and record["cut_off"] is False


def test_cancel_mid_reply_returns_what_was_delivered(model_server):
    body = Stalled(piece("The answer ") + piece("is forty"))
    model_server.script(body)
    stream = gateway.stream_chat(MSG, purpose="agent_step")
    reader, box = _in_thread(lambda: [chunk.content for chunk in stream])
    assert body.stalled.wait(5)

    stream.cancel()
    reader.join(5)

    assert box["value"] == ["The answer ", "is forty"]
    assert stream.result.content == "The answer is forty"  # exactly what was delivered
    assert stream.result.stop_reason == "cancelled" and stream.result.cut_off is False


def test_cancel_reaches_a_call_still_waiting_for_the_gate(model_server, model_calls):
    first, body = _hold_the_slot(model_server)
    queued = gateway.stream_chat(MSG, purpose="summary", lane="background")
    reader, box = _in_thread(lambda: list(queued))
    _until(lambda: gateway.waiting()["background"] == 1)

    queued.cancel()
    reader.join(5)

    assert not reader.is_alive() and box["value"] == []
    assert queued.result.stop_reason == "cancelled"
    assert len(model_server.chats) == 1  # it never reached the server
    assert gateway.waiting() == {"foreground": 0, "background": 0}
    assert model_calls[-1]["purpose"] == "summary"

    body.finish()
    list(first)


def test_cancel_after_the_reply_is_complete_changes_nothing(model_server):
    stream = gateway.stream_chat(MSG, purpose="agent_step")
    list(stream)
    stream.cancel()
    assert stream.result.stop_reason == "stop" and stream.result.content == "ok"


class _SilentServer:
    """A real listener on localhost that accepts one request and then says nothing — not
    even response headers. That is exactly what the model server looks like from the
    client while it reads a long prompt."""

    def __init__(self) -> None:
        self._listener = socket.socket()
        self._listener.bind(("127.0.0.1", 0))
        self._listener.listen(1)
        self.port = self._listener.getsockname()[1]
        self.got_request = threading.Event()
        self.client_gone = threading.Event()
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self) -> None:
        connection, _ = self._listener.accept()
        connection.settimeout(10)
        try:
            received = b""
            while b"\r\n\r\n" not in received:
                received += connection.recv(65536)
            self.got_request.set()
            while connection.recv(65536):  # b"" once the client shuts the socket down
                pass
            self.client_gone.set()
        except TimeoutError:
            pass  # the client never went away: client_gone stays unset
        except OSError:
            self.client_gone.set()  # a reset is the client going away too
        finally:
            connection.close()
            self._listener.close()


def test_cancel_works_on_a_real_socket_before_any_response_arrives(
    real_http, monkeypatch, model_calls
):
    server = _SilentServer()
    monkeypatch.setenv(gateway.SERVER_URL_ENV, f"http://127.0.0.1:{server.port}")
    stream = gateway.stream_chat(MSG, purpose="agent_step", timeout=30)
    reader, box = _in_thread(lambda: list(stream))
    assert server.got_request.wait(5)

    # Cancel relies on httpx telling us the connection's socket (its `trace` hook) before
    # any response exists. If a library upgrade ever stops doing that, fail HERE and
    # loudly — otherwise cancel would quietly do nothing until the first token.
    assert stream._call._socket is not None, (
        "the gateway did not capture the connection's socket: httpx/httpcore changed "
        "its trace hook, so cancel() can no longer interrupt the silent phase"
    )

    started = time.perf_counter()
    stream.cancel()
    reader.join(5)
    took = time.perf_counter() - started

    assert not reader.is_alive(), "cancel did not wake the blocked read"
    assert took < 0.3, f"cancel took {took:.3f}s to return"
    assert box["value"] == [] and stream.result.stop_reason == "cancelled"
    assert server.client_gone.wait(2), "the server never saw the client go away"
    assert model_calls[-1]["stop_reason"] == "cancelled"


def test_the_socket_hook_only_observes_and_never_breaks_a_request(model_server):
    # The hook runs inside httpx while it connects. Whatever a future version hands it —
    # another event, no return value, an object without sockets — the request goes on;
    # at worst cancel() falls back to closing what the call owns.
    stream = gateway.stream_chat(MSG, purpose="agent_step")
    call = stream._call
    call._on_trace("http11.send_request_headers.started", {"request": object()})
    call._on_trace("connection.connect_tcp.complete", {})
    call._on_trace("connection.connect_tcp.complete", {"return_value": object()})
    call._on_trace("connection.start_tls.complete", {"return_value": None})
    assert call._socket is None
    assert [chunk.content for chunk in stream] == ["ok"]


def test_without_a_socket_cancel_closes_what_the_call_owns(model_server):
    # The fallback for a transport that has no socket (or a library that stops telling
    # us): before any response exists, the only thing the call owns is its client.
    entered, let_go = threading.Event(), threading.Event()

    def slow_to_answer(_seen):
        entered.set()
        let_go.wait(5)  # "headers" have not been sent yet
        return reply("too late")

    model_server.script(slow_to_answer)
    stream = gateway.stream_chat(MSG, purpose="agent_step")
    reader, box = _in_thread(lambda: list(stream))
    assert entered.wait(5)
    client = stream._call._client
    assert stream._call._socket is None and not client.is_closed

    stream.cancel()

    assert client.is_closed
    let_go.set()
    reader.join(5)
    assert box["value"] == [] and stream.result.stop_reason == "cancelled"
    assert gateway.chat(MSG, purpose="eval", timeout=1).content == "ok"


# ---------------------------------------------------------------------------
# 5b. A person's call takes the model from a background call
# ---------------------------------------------------------------------------


def _background_holding_the_slot(model_server, body, purpose="distill"):
    """A background call that has taken the gate and is reading `body`, which has gone
    quiet (a `Stalled` that stays quiet until the connection is closed). Returns the
    stream, and the reader thread with its box."""
    model_server.script(body)
    stream = gateway.stream_chat(MSG, purpose=purpose, lane="background")
    reader, box = _in_thread(lambda: [chunk.content for chunk in stream])
    assert body.stalled.wait(5)
    return stream, reader, box


def _held_open(monkeypatch, purpose):
    """Hold the call of `purpose` at the start of its tear-down (`_Call._close`) until
    the returned event is set: it keeps the gate meanwhile, as a call does while its
    connection is being closed."""
    let_go = threading.Event()
    at_close = threading.Event()
    close = gateway._Call._close

    def held(call):
        if call.purpose == purpose:
            at_close.set()
            assert let_go.wait(5)
        close(call)

    monkeypatch.setattr(gateway._Call, "_close", held)
    return at_close, let_go


def test_a_person_s_call_takes_the_model_from_a_background_call_mid_reply(
    model_server, model_calls
):
    body = Stalled(piece('{"takeaways": [{"essence": "The us'))
    stream, reader, box = _background_holding_the_slot(model_server, body)

    # The background reply would stay quiet for 20 s: only stopping it lets this
    # call in within its 2 s.
    answer = gateway.chat(MSG, purpose="agent_step", timeout=2)
    reader.join(5)

    assert answer.content == "ok"
    assert isinstance(box["error"], gateway.Preempted)
    assert box["error"].purpose == "distill"
    assert body.closed.is_set()  # the server was told to stop generating
    assert stream.result is None  # the half-written reply is handed to nobody
    records = {record["purpose"]: record for record in model_calls}
    assert (records["distill"]["stop_reason"], records["distill"]["error"]) == (
        "preempted",
        None,
    )
    assert records["agent_step"]["stop_reason"] == "stop"
    assert [seen.purpose for seen in model_server.chats] == ["distill", "agent_step"]
    assert gateway.waiting() == {"foreground": 0, "background": 0}


def test_a_background_call_still_reading_the_prompt_is_stopped_too(
    model_server, model_calls
):
    silent = Stalled()  # not one chunk yet
    stream, reader, box = _background_holding_the_slot(model_server, silent)

    assert gateway.chat(MSG, purpose="agent_step", timeout=2).content == "ok"
    reader.join(5)

    assert isinstance(box["error"], gateway.Preempted) and stream.result is None
    assert silent.closed.is_set()
    assert model_calls[0]["stop_reason"] == "preempted"
    assert model_calls[0]["first_token_ms"] is None


def test_a_background_call_stopped_before_it_sends_sends_nothing(
    model_server, model_calls, monkeypatch
):
    # The foreground call comes right after the background call took the gate, before
    # it opened a connection: there is no socket and nothing to close yet.
    enter = gateway._Gate.enter

    def a_person_comes_at_once(gate, call, timeout):
        entered = enter(gate, call, timeout)
        call.preempt()
        return entered

    with monkeypatch.context() as patch:
        patch.setattr(gateway._Gate, "enter", a_person_comes_at_once)
        with pytest.raises(gateway.Preempted):
            gateway.chat(MSG, purpose="distill", lane="background")

    assert model_server.chats == []
    assert model_calls[-1]["stop_reason"] == "preempted"
    assert gateway.chat(MSG, purpose="eval", timeout=1).content == "ok"  # gate free


def test_a_foreground_call_is_never_stopped_for_another(model_server, model_calls):
    first, body = _hold_the_slot(model_server)  # a foreground call holds the gate
    second, box = _in_thread(lambda: gateway.chat(MSG, purpose="route", timeout=5))
    _until(lambda: gateway.waiting()["foreground"] == 1)

    assert not first._call.cancelled and not body.closed.is_set()
    body.finish()
    assert [chunk.content for chunk in first] == []  # the rest: the final chunk
    second.join(5)

    assert first.result.stop_reason == "stop" and first.result.content == "a"
    assert box["value"].content == "ok"
    assert [record["stop_reason"] for record in model_calls] == ["stop", "stop"]


def test_several_people_s_calls_stop_the_background_call_once(
    model_server, monkeypatch
):
    torn: list[tuple] = []
    tear_down = gateway._Call._tear_down

    def counted(*owned):
        torn.append(owned)
        tear_down(*owned)

    monkeypatch.setattr(gateway._Call, "_tear_down", staticmethod(counted))
    at_close, let_go = _held_open(monkeypatch, "distill")
    body = Stalled(piece("half"))
    stream, reader, box = _background_holding_the_slot(model_server, body)

    one, first = _in_thread(lambda: gateway.chat(MSG, purpose="agent_step"))
    assert at_close.wait(5)  # stopped, and still holding the gate
    two, second = _in_thread(lambda: gateway.chat(MSG, purpose="route"))
    _until(lambda: gateway.waiting()["foreground"] == 2)
    let_go.set()
    for thread in (reader, one, two):
        thread.join(5)

    assert len(torn) == 1
    assert isinstance(box["error"], gateway.Preempted) and stream.result is None
    assert first["value"].content == "ok" and second["value"].content == "ok"
    assert [seen.purpose for seen in model_server.chats] == [
        "distill",
        "agent_step",
        "route",
    ]


def test_background_calls_waiting_stay_in_line_behind_every_foreground_call(
    model_server, model_calls, monkeypatch
):
    at_close, let_go = _held_open(monkeypatch, "distill")
    body = Stalled(piece("half"))
    stream, reader, box = _background_holding_the_slot(model_server, body)
    behind, later = _in_thread(
        lambda: gateway.chat(MSG, purpose="summary", lane="background")
    )
    _until(lambda: gateway.waiting()["background"] == 1)

    one, first = _in_thread(lambda: gateway.chat(MSG, purpose="agent_step"))
    assert at_close.wait(5)
    two, second = _in_thread(lambda: gateway.chat(MSG, purpose="route"))
    _until(lambda: gateway.waiting() == {"foreground": 2, "background": 1})
    let_go.set()
    for thread in (reader, one, two, behind):
        thread.join(5)

    assert [seen.purpose for seen in model_server.chats] == [
        "distill",
        "agent_step",
        "route",
        "summary",  # waited, untouched, and went after both foreground calls
    ]
    assert isinstance(box["error"], gateway.Preempted) and stream.result is None
    assert first["value"].content == second["value"].content == "ok"
    assert later["value"].content == "ok"
    stopped = {record["purpose"]: record["stop_reason"] for record in model_calls}
    assert stopped == {
        "distill": "preempted",
        "agent_step": "stop",
        "route": "stop",
        "summary": "stop",
    }


def test_a_reply_complete_when_the_stop_comes_is_kept_whole(
    model_server, model_calls, monkeypatch
):
    # The race the other way: the background call has its whole reply and is closing
    # when the foreground call reaches it. Its reply is good, and it is kept.
    close = gateway._Call._close

    def a_person_comes_as_it_closes(call):
        call.preempt()
        close(call)

    monkeypatch.setattr(gateway._Call, "_close", a_person_comes_as_it_closes)
    model_server.script(reply('{"title": "Boiler"}'))
    result = gateway.chat(MSG, purpose="chat_title", lane="background")

    assert result.content == '{"title": "Boiler"}' and result.stop_reason == "stop"
    assert model_calls[-1]["stop_reason"] == "stop"


def test_a_person_s_call_refused_while_away_stops_nothing(model_server, monkeypatch):
    body = Stalled(piece("a"), final())
    stream, reader, box = _background_holding_the_slot(model_server, body)
    monkeypatch.setattr(gateway, "_away", True)

    with pytest.raises(gateway.Away):
        gateway.chat(MSG, purpose="agent_step")

    assert not stream._call.cancelled and not body.closed.is_set()
    body.finish()  # what was under way finishes, as `put_away` says
    reader.join(5)
    assert box["value"] == ["a"] and stream.result.stop_reason == "stop"


def test_a_person_s_call_cancelled_while_waiting_leaves_the_gate_to_the_next(
    model_server, model_calls, monkeypatch
):
    at_close, let_go = _held_open(monkeypatch, "distill")
    body = Stalled(piece("half"))
    stream, reader, box = _background_holding_the_slot(model_server, body)
    waiting_one = gateway.stream_chat(MSG, purpose="agent_step")
    one, first = _in_thread(lambda: list(waiting_one))
    assert at_close.wait(5)

    waiting_one.cancel()  # the person stops it before it got the model
    one.join(5)
    let_go.set()
    reader.join(5)

    # The background call was stopped all the same: its work waits for a later run.
    assert isinstance(box["error"], gateway.Preempted) and stream.result is None
    assert first["value"] == [] and waiting_one.result.stop_reason == "cancelled"
    assert [seen.purpose for seen in model_server.chats] == ["distill"]
    assert gateway.chat(MSG, purpose="eval", timeout=1).content == "ok"


def test_wanted_says_whether_a_person_s_call_has_the_model(model_server, monkeypatch):
    assert gateway.wanted() is False
    first, body = _hold_the_slot(model_server)  # a person's call holds the gate
    assert gateway.wanted() is True
    body.finish()
    list(first)
    assert gateway.wanted() is False

    at_close, let_go = _held_open(monkeypatch, "distill")
    background = Stalled(piece("half"))
    stream, reader, box = _background_holding_the_slot(model_server, background)
    assert gateway.wanted() is False  # only a background call has it
    one, first_box = _in_thread(lambda: gateway.chat(MSG, purpose="agent_step"))
    assert at_close.wait(5)
    assert gateway.wanted() is True  # a person's call waits for it
    let_go.set()
    for thread in (reader, one):
        thread.join(5)
    assert isinstance(box["error"], gateway.Preempted) and stream.result is None
    assert first_box["value"].content == "ok"
    assert gateway.wanted() is False
    assert gateway.wanted("judge:9b") is False  # another model's gate


def test_wait_unwanted_returns_once_no_person_s_call_has_the_model(model_server):
    stop = threading.Event()
    later = time.monotonic() + 60
    assert gateway.wait_unwanted(later, stop) is True  # free already
    first, body = _hold_the_slot(model_server)
    assert gateway.wait_unwanted(time.monotonic(), stop) is False  # out of time
    freeing = threading.Event()
    waiter, box = _in_thread(
        lambda: (gateway.wait_unwanted(later, stop), freeing.is_set())
    )

    freeing.set()
    body.finish()
    list(first)  # leaving the gate wakes the waiter

    waiter.join(5)
    assert box["value"] == (True, True)


def test_wait_unwanted_ends_when_it_is_stopped(model_server, monkeypatch):
    monkeypatch.setattr(gateway, "_STOP_CHECK_SECONDS", 0.01)
    stop = threading.Event()
    later = time.monotonic() + 60
    first, body = _hold_the_slot(model_server)
    waiter, box = _in_thread(lambda: gateway.wait_unwanted(later, stop))

    stop.set()  # nothing on the gate changes: the waiter looks at `stop` by itself

    waiter.join(5)
    assert box["value"] is False
    assert gateway.wait_unwanted(later, stop) is False  # stopped before it starts
    body.finish()
    list(first)
    assert gateway.wait_unwanted(later, stop) is False  # free, but stopped


# ---------------------------------------------------------------------------
# 6. Overflow is an error; a reply that hits the window's end is flagged
# ---------------------------------------------------------------------------


def test_overflow_is_an_error_carrying_the_real_sizes(model_server, model_calls):
    model_server.script(overflow(17250, 16384), overflow(17250, 16384))

    with pytest.raises(gateway.ContextOverflow) as caught:
        gateway.chat(MSG, purpose="summary")
    with pytest.raises(gateway.ContextOverflow):
        list(gateway.stream_chat(MSG, purpose="agent_step"))

    error = caught.value
    assert (error.model, error.prompt_tokens, error.window) == (SPARK, 17250, 16384)
    assert "17250" in str(error) and "16384" in str(error)
    # deliberately NOT a busy-model error, and not a "malformed output, retry" error
    assert not isinstance(error, (httpx.HTTPError, ValueError))
    for record in model_calls:
        assert (record["stop_reason"], record["error"]) == ("error", "ContextOverflow")
        assert record["prompt_tokens"] == 17250 and record["window_fill"] > 1


def test_overflow_is_recognised_without_the_token_counts(model_server):
    said = "the input length exceeds the context length"  # another engine's wording
    model_server.script(httpx.Response(500, json={"error": said}))
    with pytest.raises(gateway.ContextOverflow) as caught:
        gateway.chat(MSG, purpose="eval")
    assert caught.value.prompt_tokens is None and caught.value.window == 16384


def test_other_refusals_are_not_mistaken_for_overflow(model_server):
    model_server.script(
        httpx.Response(400, json={"error": "template: bad think level"})
    )
    with pytest.raises(httpx.HTTPStatusError, match="bad think level"):
        gateway.chat(MSG, purpose="eval", think="medium")


def test_a_reply_that_reaches_the_end_of_the_window_is_flagged(
    model_server, model_calls
):
    model_server.script(
        reply(
            "an answer that stops mid",
            done_reason="length",
            prompt_tokens=16000,
            output_tokens=384,
        )
    )
    result = gateway.chat(MSG, purpose="agent_step")
    assert result.stop_reason == "length" and result.cut_off is True
    assert model_calls[-1]["cut_off"] is True
    assert model_calls[-1]["window_fill"] == round(16000 / 16384, 4)


# ---------------------------------------------------------------------------
# 7. Stray think tags are stripped, across chunk boundaries, and nothing else is
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("pieces", "visible"),
    [
        (["</think>", "Hello"], "Hello"),
        (["Hel", "lo</th", "ink> there"], "Hello there"),
        (["<", "/", "think", ">", "Hi"], "Hi"),
        (["<thi", "nk>", "Plan.", "</", "think>", "Answer."], "Plan.Answer."),
        (["</think></think>ok"], "ok"),
        (["a < b, </thead> and <b> stay"], "a < b, </thead> and <b> stay"),
        (["x <", "b> y"], "x <b> y"),
        (["<think", "ing> is not the tag"], "<thinking> is not the tag"),
        (["ends with <"], "ends with <"),
        (["ends with </thi"], "ends with </thi"),
        (["no tags at all"], "no tags at all"),
    ],
)
def test_stray_think_tags_are_stripped_across_chunk_boundaries(
    model_server, pieces, visible
):
    model_server.script(reply(pieces=pieces), reply(pieces=pieces))

    stream = gateway.stream_chat(MSG, purpose="agent_step")
    assert "".join(chunk.content for chunk in stream) == visible
    assert stream.result.content == visible
    assert gateway.chat(MSG, purpose="eval").content == visible  # non-streaming too


def test_a_reply_that_is_only_a_stray_tag_has_no_visible_content(
    model_server, model_calls
):
    call = tool_call("list_events", {"date": "2024-05-15"})
    model_server.script(piece("</think>") + final(tool_calls=[call]))
    stream = gateway.stream_chat(MSG, purpose="agent_step")
    chunks = list(stream)

    assert [chunk.content for chunk in chunks] == [""]  # only the tool-call chunk
    assert stream.result.message == {
        "role": "assistant",
        "content": "",
        "tool_calls": [call],
    }
    assert model_calls[-1]["first_token_ms"] is not None
    assert model_calls[-1]["first_content_ms"] is None


# ---------------------------------------------------------------------------
# What a call returns
# ---------------------------------------------------------------------------


def test_tools_format_think_and_logprobs_pass_through(model_server):
    tool = {"type": "function", "function": {"name": "list_events", "parameters": {}}}
    schema = {"type": "object", "properties": {"x": {"type": "integer"}}}
    call = tool_call("list_events", {"date": "2024-05-15"})
    model_server.script(
        piece("Let me look.") + final(tool_calls=[call]),
        reply('{"x": 7}'),
        label_logprobs({"chat": 0.7, "fact": 0.2, "action": 0.1}),
    )

    with_tools = gateway.chat(MSG, purpose="suggest", tools=[tool], think="high")
    structured = gateway.chat(MSG, purpose="distill", format_schema=schema)
    classified = gateway.chat(
        MSG,
        purpose="route",
        logprobs=True,
        top_logprobs=8,
        options={"temperature": 0, "num_predict": 1},
    )

    sent_tools, sent_format, sent_logprobs = (seen.json for seen in model_server.chats)
    assert sent_tools["tools"] == [tool] and sent_tools["think"] == "high"
    assert "format" not in sent_tools and "logprobs" not in sent_tools
    assert sent_format["format"] == schema and sent_format["think"] is False
    assert "tools" not in sent_format
    assert sent_logprobs["logprobs"] is True and sent_logprobs["top_logprobs"] == 8

    # the assistant turn comes back in the server's own shape, ready to re-send
    assert with_tools.message == {
        "role": "assistant",
        "content": "Let me look.",
        "tool_calls": [call],
    }
    assert structured.message == {"role": "assistant", "content": '{"x": 7}'}
    tokens = {t["token"] for t in classified.logprobs[0]["top_logprobs"]}
    assert tokens == {"chat", "fact", "action"}
    # a one-token classifier stops at its own cap: "length" here is by design
    assert classified.stop_reason == "length" and classified.cut_off is True


def test_the_model_is_the_primary_model_as_of_the_call(model_server):
    gateway.chat(MSG, purpose="eval")
    gateway.set_primary_model("  another-model:2b ")
    gateway.chat(MSG, purpose="eval")
    list(gateway.stream_chat(MSG, purpose="agent_step"))
    gateway.chat(MSG, purpose="eval", model="named:1b")  # an explicit model still wins

    assert [seen.json["model"] for seen in model_server.chats] == [
        SPARK,
        "another-model:2b",
        "another-model:2b",
        "named:1b",
    ]
    assert gateway.primary_model() == "another-model:2b"


class _Drip(httpx.SyncByteStream):
    """A reply that keeps producing a token every 20 ms and never finishes."""

    def __iter__(self):
        for _ in range(500):
            time.sleep(0.02)
            yield piece("x")


def test_a_non_streaming_call_is_bounded_as_a_whole(model_server, model_calls):
    # A streamed read never times out while tokens keep coming; a caller that asked for
    # a whole reply within `timeout` still gets that bound.
    model_server.script(httpx.Response(200, stream=_Drip()))
    started = time.perf_counter()
    with pytest.raises(httpx.ReadTimeout, match="no complete reply"):
        gateway.chat(MSG, purpose="summary", timeout=0.1)
    assert time.perf_counter() - started < 2
    assert model_calls[-1]["error"] == "ReadTimeout"
    assert gateway.chat(MSG, purpose="eval", timeout=1).content == "ok"  # gate is free


def test_embeddings_and_the_model_list(model_server):
    vectors = gateway.embed(
        ["search_query: a", "search_query: b"],
        model="nomic-embed-text",
        purpose="embed",
    )
    assert vectors == [[0.0, 1.0, 0.0], [0.0, 1.0, 0.0]]
    sent = model_server.requests[-1].json
    # An embedding request names no window and no keep-alive: the embedding model keeps
    # the server's defaults.
    assert sent == {
        "model": "nomic-embed-text",
        "input": ["search_query: a", "search_query: b"],
    }

    assert gateway.list_models(purpose="list_models") == model_server.models
    assert model_server.requests[-1].method == "GET"


@pytest.mark.parametrize(
    "flag", ["ASSISTANT_OFFLINE", "ASSISTANT_LOCAL_MODELS_ONLY", None]
)
def test_local_only_model_picker_filters_cloud_tags_and_details(
    model_server, monkeypatch, flag
):
    def route(request):
        completion = {"capabilities": ["completion"]}
        if request.url.path == "/api/tags":
            models = [
                {"name": SPARK, **completion},
                {"name": "hosted", "remote_host": "example.com", **completion},
                {"name": "remote"},
            ]
            return httpx.Response(200, json={"models": models})
        assert request.url.path == "/api/show"
        return httpx.Response(200, json={"remote_model": "cloud", **completion})

    for key in ("ASSISTANT_OFFLINE", "ASSISTANT_LOCAL_MODELS_ONLY"):
        monkeypatch.delenv(key, raising=False)
    if flag:
        monkeypatch.setenv(flag, "1")
    gateway.use_transport(httpx.MockTransport(route))
    names = [item["name"] for item in gateway.describe_models(purpose="list_models")]
    assert names == ([SPARK] if flag else [SPARK, "hosted", "remote"])


@pytest.mark.parametrize(
    ("name", "label"),
    [
        (SPARK, "Spark"),
        ("gemma4:e4b", "Gemma 4"),
        ("gemma3:12b", "Gemma 3"),
        ("qwen3.5:9b-q4_K_M", "Qwen 3.5"),
        (
            "hf.co/HauhauCS/Gemma-4-E4B-Uncensored-HauhauCS-Aggressive:Q4_K_M",
            "Gemma 4 E4B Uncensored HauhauCS Aggressive",
        ),
        ("gemma4-e4b-hauhau:q4_k_m", "Gemma 4"),  # a name the product knows
        ("gemma4-e4b-other:q4_k_m", "Gemma 4 e4b other"),
    ],
)
def test_a_model_is_shown_by_a_readable_name(name, label):
    assert gateway.label(name) == label


# ---------------------------------------------------------------------------
# 8. The single door
# ---------------------------------------------------------------------------

SRC = Path(gateway.__file__).parents[1]  # src/assistant
# evals/replay/ is the measuring instrument: a wire tap that sits BETWEEN the app and
# the model server, so it is the one other place that may name the server.
EXEMPT = ("models/gateway.py", "evals/replay/")


def _offenders(pattern: str) -> list[str]:
    found = []
    for path in sorted(SRC.rglob("*.py")):
        where = path.relative_to(SRC).as_posix()
        if where.startswith(EXEMPT):
            continue
        for number, line in enumerate(path.read_text().splitlines(), start=1):
            if re.search(pattern, line):
                found.append(f"{where}:{number}: {line.strip()}")
    return found


def test_only_the_gateway_knows_the_model_server():
    assert _offenders(r"11434|/api/|ASSISTANT_MODEL_SERVER_URL") == []
    # ...and the scan would notice: the gateway itself holds all three
    own = (SRC / "models" / "gateway.py").read_text()
    assert "11434" in own and "/api/chat" in own and "ASSISTANT_MODEL_SERVER_URL" in own


def test_only_the_gateway_and_the_web_reader_make_http_requests():
    calls = r"\bhttpx\.(post|get|put|patch|delete|request|stream|Client|AsyncClient)\("
    elsewhere = [
        line for line in _offenders(calls) if not line.startswith("tools/web.py")
    ]
    assert elsewhere == []


def test_the_one_known_bypass_is_the_opt_in_mem0_baseline():
    # `evals --memory --backend mem0` compares against the mem0 library, which brings its
    # own client for the model server; those calls cannot go through the gateway (not
    # gated, not recorded). It is opt-in and its packages are not project dependencies.
    # Listed here so the exception is explicit, and so a SECOND bypass fails this test.
    third_party = r"^\s*(import ollama\b|from ollama\b|import mem0\b|from mem0\b)"
    where = sorted({line.split(":", 1)[0] for line in _offenders(third_party)})
    assert where == ["evals/memory_eval.py"]
