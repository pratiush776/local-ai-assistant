"""The wire tap against a scripted model server: no model, no network beyond localhost.

Acceptance item 1 — streams pass through unbuffered and unchanged; every field is
recorded; concurrent calls, an upstream error and a caller that disconnects mid-stream
(the upstream request is closed too) are handled.
"""

import json
import threading
import time

import httpx
import pytest
from fake_model_server import (
    calling,
    final,
    overflow,
    piece,
    read_to_end,
    reply,
    tool_call,
)
from replay_fakes import FakeModelServer, embedded, spoken

from assistant.evals.replay.wiretap import WireTap, stable_hash
from assistant.models import server, wire

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "list_events",
            "description": "List events on a date.",
            "parameters": {
                "type": "object",
                "properties": {"date": {"type": "string"}},
            },
        },
    }
]
MESSAGES = [
    {"role": "system", "content": "You are a helpful assistant."},
    {"role": "user", "content": "the sourdough starter is called Bubbles"},
    {"role": "assistant", "content": "Noted."},
    {"role": "user", "content": "what is on my calendar on Friday?"},
]


def chat_payload(messages=MESSAGES, **overrides) -> dict:
    """A request as Splash writes it."""
    asked = {
        "tools": TOOLS,
        "think": "low",
        "options": {"temperature": 1.0, "top_p": 0.95, "top_k": 0},
        "schema": None,
        "place": 0,
    }
    return wire.request(messages, **{**asked, **overrides})


def tapped(upstream: FakeModelServer, **kwargs) -> WireTap:
    """A tap in front of one stand-in for both servers."""
    return WireTap(upstream.address(), upstream.address(), **kwargs)


def said(response: httpx.Response) -> str:
    """The visible text of a streamed reply."""
    pieces = wire.read(response.text.splitlines())
    return "".join(p.content for p in pieces if isinstance(p, wire.Chunk))


@pytest.fixture
def client():
    # trust_env off so a proxy setting in the developer's shell cannot reroute localhost
    with httpx.Client(timeout=5, trust_env=False) as c:
        yield c


def wait_for_calls(tap: WireTap, n: int, timeout: float = 3.0) -> list[dict]:
    """A record is filed just after the response ends, so give it a moment."""
    deadline = time.monotonic() + timeout
    while tap.count() < n and time.monotonic() < deadline:
        time.sleep(0.01)
    return tap.calls()


def test_a_stream_reaches_the_caller_before_the_model_server_has_finished(client):
    answer = {"gated": spoken("first second third")}
    with FakeModelServer(lambda path, payload: answer) as upstream:
        with tapped(upstream) as tap:
            with client.stream("POST", tap.url + wire.CHAT, json=chat_payload()) as r:
                pieces = wire.read(r.iter_lines())
                first = next(pieces)
                # The model server is still holding the rest back: a tap that buffered
                # the response would not have delivered this line yet.
                assert not upstream.release.is_set()
                assert first.content == "first"
                upstream.release.set()
                *rest, end = pieces
            assert isinstance(end, wire.End)
            assert [p.content for p in rest if p.content] == [" second", " third"]


def test_request_and_response_bytes_are_unchanged(client):
    answer = piece(thinking="look at the calendar") + reply("Friday has two events.")
    body = json.dumps(chat_payload(), ensure_ascii=False).encode() + b"  "
    headers = {"Content-Type": "application/json", "X-Custom": "kept"}
    with FakeModelServer(lambda path, payload: answer) as upstream:
        with upstream.client() as straight:
            direct = straight.post(wire.CHAT, content=body, headers=headers)
        with tapped(upstream) as tap:
            passed = client.post(tap.url + wire.CHAT, content=body, headers=headers)
        assert passed.status_code == direct.status_code == 200
        assert passed.content == direct.content == answer
        assert passed.headers["content-type"] == direct.headers["content-type"]
        seen_direct, seen_tapped = upstream.requests
        assert seen_tapped["body"] == seen_direct["body"] == body
        assert seen_tapped["headers"]["x-custom"] == "kept"
        assert seen_tapped["path"] == wire.CHAT


def test_each_request_goes_to_the_server_it_is_for(client):
    with FakeModelServer() as chat, FakeModelServer(embedded) as embeddings:
        with WireTap(chat.address(), embeddings.address()) as tap:
            client.post(tap.url + wire.CHAT, json=chat_payload())
            client.post(tap.url + wire.EMBEDDINGS, json={"input": ["a"]})
    assert chat.paths() == [wire.CHAT] and embeddings.paths() == [wire.EMBEDDINGS]


def test_every_field_of_a_streamed_chat_call_is_recorded(client):
    events = (
        piece(thinking="plan the lookup")
        # a stray end-of-thinking marker split across two chunks must still be noticed
        + b"".join(piece(p) for p in ("one ", "</thi", "nk>", "two"))
        + final(
            tool_calls=[
                tool_call("list_events", {"date": "2024-05-17"}),
                tool_call("add_reminder", {"text": "pack", "date": "2024-05-16"}),
            ],
            prompt_tokens=321,
            cached_tokens=300,
            output_tokens=7,
            read_ms=250.5,
            write_ms=90,
        )
    )
    with FakeModelServer(lambda path, payload: events) as upstream:
        with tapped(upstream) as tap:
            tap.set_context(
                {"thread": "t1", "rep": 0, "turn": 4},
                watch=["the sourdough starter is called Bubbles", "never said this"],
            )
            headers = {
                "X-Assistant-Purpose": "agent",
                "X-Assistant-Lane": "foreground",
                "X-Assistant-Turn": "t1-4",
                "X-Assistant-Call": "rec-42",  # any X-Assistant-* header is kept
                "X-Unrelated": "ignored",
            }
            payload = chat_payload()
            client.post(tap.url + wire.CHAT, json=payload, headers=headers)
            (call,) = wait_for_calls(tap, 1)

    assert call["seq"] == 1 and call["context"] == {"thread": "t1", "rep": 0, "turn": 4}
    assert call["method"] == "POST" and call["endpoint"] == wire.CHAT
    assert call["status"] == 200 and call["parsed"] is True
    # what was asked
    assert call["think"] == "low" and call["stream"] is True
    assert call["place"] == "chat"
    # the model and the window are not on the wire: they are the server's one of each
    assert call["model"] == server.MODEL
    assert call["options"] == {
        "num_ctx": server.WINDOW,
        "temperature": 1.0,
        "top_p": 0.95,
        "top_k": 0,
    }
    assert call["has_tools"] and call["n_tools"] == 1 and call["tools_bytes"] > 50
    assert call["tools_hash"] == stable_hash(TOOLS)
    assert call["has_format"] is False and call["logprobs"] is False
    assert call["n_messages"] == 4
    assert call["message_roles"] == ["system", "user", "assistant", "user"]
    assert call["message_chars"] == [len(m["content"]) for m in MESSAGES]
    assert call["message_hashes"] == [stable_hash(m) for m in MESSAGES]
    assert call["head_hash"] == stable_hash(MESSAGES[0]["content"][:64])
    assert call["watch_present"] == [True, False]
    assert call["labels"] == {
        "purpose": "agent",
        "lane": "foreground",
        "turn": "t1-4",
        "call": "rec-42",
    }
    assert call["truncate"] is False and call["shift"] is False
    # what came back
    assert call["done_reason"] == "stop"  # on the wire: "tool_calls"
    assert call["prompt_eval_count"] == 321
    assert call["prompt_eval_cached_count"] == 300  # tokens reused, from the server
    assert call["eval_count"] == 7
    assert call["prompt_eval_duration"] == 250_500_000  # nanoseconds
    assert call["eval_duration"] == 90_000_000
    assert call["load_duration"] is None and call["total_duration"] is None
    assert call["tool_calls"] == [
        {"name": "list_events", "arg_keys": ["date"]},
        {"name": "add_reminder", "arg_keys": ["date", "text"]},
    ]
    assert call["thinking_chars"] == len("plan the lookup")
    assert call["content_chars"] == len("one </think>two")
    assert call["think_tag_in_content"] is True
    # timestamps, in the order the chunks went by
    assert call["ts_request"] > 1_600_000_000
    assert (
        0
        <= call["t_first_byte"]
        <= call["t_first_thinking"]
        <= call["t_first_content"]
        <= call["t_first_tool_call"]
        <= call["t_last_byte"]
        <= call["duration_s"]
    )
    assert call["request_bytes"] > 0 and call["response_bytes"] > 0
    assert call["n_chunks"] >= 1
    assert call["client_disconnected"] is False and call["upstream_error"] is None
    # metadata only: none of the conversation is in the record
    assert "sourdough" not in json.dumps(call)


def test_the_first_sign_of_a_tool_call_is_the_chunk_that_names_it(client):
    named, *arguments = calling([tool_call("list_events", {"date": "2024-05-17"})])[
        :-2
    ].split(b"\n\n")
    events = b"\n\n".join([named, *arguments, b""]) + final(done_reason="tool_calls")
    with FakeModelServer(lambda path, payload: {"gated": events}) as upstream:
        with tapped(upstream) as tap:
            with client.stream("POST", tap.url + wire.CHAT, json=chat_payload()) as r:
                lines = r.iter_lines()
                assert "list_events" in next(lines)
                time.sleep(0.1)  # its arguments take a while to write
                upstream.release.set()
                for _ in lines:
                    pass
            (call,) = wait_for_calls(tap, 1)
    assert call["tool_calls"] == [{"name": "list_events", "arg_keys": ["date"]}]
    assert call["t_first_tool_call"] <= call["t_last_byte"] - 0.1


def test_a_tool_call_the_reply_was_cut_off_inside_is_no_call(client):
    cut = calling([tool_call("list_events", {"date": "2024-05-17"})])
    opening = cut.split(b"\n\n")[0] + b"\n\n"  # the name and the first bracket
    events = opening + final(done_reason="length")
    with FakeModelServer(lambda path, payload: events) as upstream:
        with tapped(upstream) as tap:
            client.post(tap.url + wire.CHAT, json=chat_payload())
            (call,) = wait_for_calls(tap, 1)
    assert call["tool_calls"] == [] and call["done_reason"] == "length"
    assert call["t_first_tool_call"] is not None


@pytest.mark.parametrize("think", [False, "low", "high", True])
def test_the_thinking_setting_reads_back_as_it_was_asked_for(client, think):
    with FakeModelServer() as upstream, tapped(upstream) as tap:
        client.post(tap.url + wire.CHAT, json=chat_payload(think=think))
        (call,) = wait_for_calls(tap, 1)
    assert call["think"] is think if isinstance(think, bool) else call["think"] == think


def test_classifier_and_embedding_calls_are_recorded(client):
    def answer(path, payload):
        if path == wire.EMBEDDINGS:
            return embedded(path, payload)
        return reply("chat", output_tokens=1, done_reason="length")

    classify = chat_payload(
        [{"role": "user", "content": "Classify: hello"}],
        tools=None,
        think=False,
        options={"temperature": 0, "num_predict": 1},
        schema={"type": "object", "properties": {"label": {"type": "string"}}},
        place=1,
    )
    embed = {"input": ["search_query: a", "search_query: bb"]}
    with FakeModelServer(answer) as upstream, tapped(upstream) as tap:
        classified = client.post(tap.url + wire.CHAT, json=classify)
        vectors = client.post(tap.url + wire.EMBEDDINGS, json=embed).json()
        first, second = wait_for_calls(tap, 2)

    assert said(classified) == "chat"
    assert len(vectors["data"]) == 2
    assert first["truncate"] is False and first["shift"] is False
    assert first["place"] == "side"
    assert first["think"] is False and first["has_tools"] is False
    assert first["has_format"] is True and first["format_bytes"] > 10
    assert first["options"] == {
        "num_ctx": server.WINDOW,
        "num_predict": 1,
        "temperature": 0,
    }
    assert first["done_reason"] == "length" and first["eval_count"] == 1
    assert first["t_first_content"] is not None and first["tool_calls"] == []
    assert second["endpoint"] == wire.EMBEDDINGS and second["model"] is None
    assert second["options"] == {} and second["place"] is None
    assert second["n_inputs"] == 2
    assert second["input_chars"] == len("search_query: a") + len("search_query: bb")
    assert second["prompt_eval_count"] == 6
    assert second["n_messages"] == 0


def test_a_reading_is_recorded_with_what_it_read(client):
    with (
        FakeModelServer(lambda path, payload: read_to_end(200, 3_600)) as upstream,
        tapped(upstream) as tap,
    ):
        client.post(
            tap.url + wire.READ, json=wire.reading("What a chat begins with", 0)
        )
        (call,) = wait_for_calls(tap, 1)

    assert call["endpoint"] == wire.READ and call["place"] == "chat"
    assert call["model"] == server.MODEL
    assert call["options"] == {"num_ctx": server.WINDOW, "num_predict": 0}
    assert (call["prompt_eval_count"], call["prompt_eval_cached_count"]) == (
        3_600,
        3_400,
    )
    assert call["eval_count"] == 0 and call["done_reason"] == "stop"
    assert call["t_first_content"] is None


def test_concurrent_calls_are_kept_apart(client):
    def answer(path, payload):
        return spoken(f"answer for {payload['messages'][0]['content']}")

    results: dict[str, str] = {}

    def ask(tap_url: str, name: str) -> None:
        payload = chat_payload([{"role": "user", "content": name}], tools=None)
        with httpx.Client(timeout=5, trust_env=False) as c:
            results[name] = said(c.post(tap_url + wire.CHAT, json=payload))

    with FakeModelServer(answer) as upstream, tapped(upstream) as tap:
        threads = [
            threading.Thread(target=ask, args=(tap.url, f"caller-{i}"))
            for i in range(8)
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join(10)
        calls = wait_for_calls(tap, 8)

    assert results == {f"caller-{i}": f"answer for caller-{i}" for i in range(8)}
    assert sorted(c["seq"] for c in calls) == list(range(1, 9))
    assert all(c["status"] == 200 and c["done_reason"] == "stop" for c in calls)
    assert len({c["message_hashes"][0] for c in calls}) == 8


def test_an_error_status_from_the_model_server_passes_through(client):
    error = {"code": 500, "message": "out of memory", "type": "server_error"}
    answer = httpx.Response(500, json={"error": error})
    with FakeModelServer(lambda path, payload: answer) as upstream:
        with tapped(upstream) as tap:
            r = client.post(tap.url + wire.CHAT, json=chat_payload())
            (call,) = wait_for_calls(tap, 1)
    assert r.status_code == 500 and r.json() == {"error": error}
    assert call["status"] == 500 and call["upstream_error"] is None
    assert call["error_message"] == "out of memory"
    assert call["error_type"] == "server_error"
    assert call["done_reason"] is None


def test_an_error_in_the_middle_of_a_reply_is_recorded(client):
    error = {"code": 500, "message": "the engine failed", "type": "server_error"}
    events = piece("half") + b"data: " + json.dumps({"error": error}).encode() + b"\n\n"
    with FakeModelServer(lambda path, payload: events) as upstream:
        with tapped(upstream) as tap:
            client.post(tap.url + wire.CHAT, json=chat_payload())
            (call,) = wait_for_calls(tap, 1)
    assert call["status"] == 200 and call["error_message"] == "the engine failed"
    assert call["content_chars"] == 4 and call["done_reason"] is None


def test_a_refused_overflow_is_recorded_with_its_type_and_sizes(client):
    # The model server refuses a request that does not fit, rather than silently
    # dropping turns. The caller must see the refusal unchanged.
    refusal = overflow(9001, 8192)
    with FakeModelServer(lambda path, payload: refusal) as upstream:
        with tapped(upstream) as tap:
            r = client.post(tap.url + wire.CHAT, json=chat_payload())
            (call,) = wait_for_calls(tap, 1)
    assert r.status_code == 400 and r.json() == refusal.json()
    assert call["status"] == 400 and call["truncate"] is False
    assert call["error_type"] == "exceed_context_size_error"
    assert call["error_n_prompt_tokens"] == 9001 and call["error_n_ctx"] == 8192
    assert call["error_message"].startswith("request (9001 tokens)")
    assert call["prompt_eval_count"] is None and call["done_reason"] is None


def test_an_unreachable_model_server_is_a_502_and_is_recorded(client):
    with FakeModelServer() as upstream:
        gone = upstream.address()  # nothing listens there once it is stopped
    with WireTap(gone, gone) as tap:
        r = client.post(tap.url + wire.CHAT, json=chat_payload())
        (call,) = wait_for_calls(tap, 1)
    assert r.status_code == 502 and "wiretap" in r.json()["error"]
    assert call["upstream_error"] == "ConnectError" and call["status"] is None


def test_a_caller_that_disconnects_mid_stream_closes_the_upstream_request(client):
    with FakeModelServer(lambda path, payload: {"endless": True}) as upstream:
        with tapped(upstream) as tap:
            with client.stream("POST", tap.url + wire.CHAT, json=chat_payload()) as r:
                for _ in zip(range(3), r.iter_lines()):
                    pass  # take a few tokens, then walk away mid-answer
            # The model server notices only when ITS connection is closed, so this
            # proves the tap passed the hang-up on rather than draining the stream.
            assert upstream.caller_left.wait(3)
            (call,) = wait_for_calls(tap, 1)
    assert call["client_disconnected"] is True
    assert call["done_reason"] is None and call["t_first_content"] is not None


def test_a_disconnect_is_passed_on_even_while_the_model_server_is_silent(client):
    # The case a cancel feature will be timed on: the caller leaves while the model is
    # still reading the prompt, so no chunk is flowing whose write could fail.
    with FakeModelServer(lambda path, payload: {"silent": True}) as upstream:
        with tapped(upstream) as tap:
            with client.stream("POST", tap.url + wire.CHAT, json=chat_payload()) as r:
                next(r.iter_lines())
                left_at = time.monotonic()
            assert upstream.caller_left.wait(3)
            assert time.monotonic() - left_at < 1.0
            (call,) = wait_for_calls(tap, 1)
    assert call["client_disconnected"] is True and call["upstream_error"] is None


def test_bodies_are_written_only_when_asked(client, tmp_path):
    answer = reply("secret answer")
    with FakeModelServer(lambda path, payload: answer) as upstream:
        with tapped(upstream) as tap:
            client.post(tap.url + wire.CHAT, json=chat_payload())
            wait_for_calls(tap, 1)
        assert list(tmp_path.iterdir()) == []

        kept = tmp_path / "bodies"
        with tapped(upstream, bodies_dir=kept) as tap:
            client.post(tap.url + wire.CHAT, json=chat_payload())
            wait_for_calls(tap, 1)
    assert json.loads((kept / "00001.request").read_bytes())["messages"] == MESSAGES
    assert b"secret" in (kept / "00001.response").read_bytes()


def test_other_endpoints_pass_through(client):
    with FakeModelServer() as upstream, tapped(upstream) as tap:
        assert client.get(tap.url + wire.HEALTH).json() == {"status": "ok"}
        (call,) = wait_for_calls(tap, 1)
    assert call["method"] == "GET" and call["endpoint"] == wire.HEALTH
    assert call["status"] == 200 and call["n_messages"] == 0
