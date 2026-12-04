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
from replay_fakes import FINAL_STATS, FakeModelServer, chat_chunks

from assistant.evals.replay.wiretap import WireTap, describe_error, stable_hash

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


def chat_payload(**overrides) -> dict:
    payload = {
        "model": "fake",
        "messages": MESSAGES,
        "tools": TOOLS,
        "think": "low",
        "stream": True,
        "options": {"num_ctx": 8192, "temperature": 1.0, "top_p": 0.95, "top_k": 0},
    }
    payload.update(overrides)
    return payload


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
    reply = {"gated": chat_chunks({"content": "first second third"})}
    with FakeModelServer(lambda path, payload: reply) as upstream:
        with WireTap(upstream.url) as tap:
            with client.stream("POST", tap.url + "/api/chat", json=chat_payload()) as r:
                lines = r.iter_lines()
                first = json.loads(next(lines))
                # The model server is still holding the rest back: a tap that buffered
                # the response would not have delivered this line yet.
                assert not upstream.release.is_set()
                assert first["message"]["content"] == "first "
                upstream.release.set()
                rest = [json.loads(line) for line in lines if line]
            assert rest[-1]["done"] is True
            assert [c["message"]["content"] for c in rest[:-1]] == ["second ", "third"]


def test_request_and_response_bytes_are_unchanged(client):
    reply = {"content": "Friday has two events.", "thinking": "look at the calendar"}
    body = json.dumps(chat_payload(), ensure_ascii=False).encode() + b"  "
    headers = {"Content-Type": "application/json", "X-Custom": "kept"}
    with FakeModelServer(lambda path, payload: reply) as upstream:
        direct = client.post(upstream.url + "/api/chat", content=body, headers=headers)
        with WireTap(upstream.url) as tap:
            tapped = client.post(tap.url + "/api/chat", content=body, headers=headers)
        assert tapped.status_code == direct.status_code == 200
        assert tapped.content == direct.content
        assert tapped.headers["content-type"] == direct.headers["content-type"]
        seen_direct, seen_tapped = upstream.requests
        assert seen_tapped["body"] == seen_direct["body"] == body
        assert seen_tapped["headers"]["x-custom"] == "kept"
        assert seen_tapped["path"] == "/api/chat"


def test_every_field_of_a_streamed_chat_call_is_recorded(client):
    chunks = chat_chunks(
        {
            "thinking": "plan the lookup",
            "content": "one two",
            "tool_calls": [("list_events", {"date": "2024-05-17"})],
        }
    )
    # a stray end-of-thinking marker split across two chunks must still be noticed
    chunks.insert(
        2, {"model": "fake", "message": {"role": "assistant", "content": "</thi"}}
    )
    chunks.insert(
        3, {"model": "fake", "message": {"role": "assistant", "content": "nk>"}}
    )
    with FakeModelServer(lambda path, payload: {"gated": chunks}) as upstream:
        upstream.release.set()
        with WireTap(upstream.url) as tap:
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
            payload = chat_payload(truncate=False, shift=False)
            client.post(tap.url + "/api/chat", json=payload, headers=headers)
            (call,) = wait_for_calls(tap, 1)

    assert call["seq"] == 1 and call["context"] == {"thread": "t1", "rep": 0, "turn": 4}
    assert call["method"] == "POST" and call["endpoint"] == "/api/chat"
    assert call["status"] == 200 and call["parsed"] is True
    # what was asked
    assert call["model"] == "fake" and call["think"] == "low" and call["stream"] is True
    assert call["options"] == {
        "num_ctx": 8192,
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
    for key, value in FINAL_STATS.items():
        if key != "done":
            assert call[key] == value
    assert call["prompt_eval_cached_count"] == 300  # tokens reused, from the server
    assert call["tool_calls"] == [{"name": "list_events", "arg_keys": ["date"]}]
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


def test_classifier_and_embedding_calls_are_recorded(client):
    def reply(path, payload):
        if path == "/api/embed":
            return {
                "json": {
                    "model": "embedder",
                    "embeddings": [[0.1, 0.2], [0.3, 0.4]],
                    "total_duration": 9_000_000,
                    "load_duration": 1_000_000,
                    "prompt_eval_count": 12,
                }
            }
        return {"content": "chat", "final": {"eval_count": 1, "done_reason": "length"}}

    classify = {
        "model": "fake",
        "messages": [{"role": "user", "content": "Classify: hello"}],
        "think": False,
        "stream": False,
        "logprobs": True,
        "top_logprobs": 8,
        "format": {"type": "object", "properties": {"label": {"type": "string"}}},
        "options": {"num_ctx": 8192, "temperature": 0, "num_predict": 1},
    }
    embed = {"model": "embedder", "input": ["search_query: a", "search_query: bb"]}
    with FakeModelServer(reply) as upstream, WireTap(upstream.url) as tap:
        answer = client.post(tap.url + "/api/chat", json=classify).json()
        vectors = client.post(tap.url + "/api/embed", json=embed).json()
        first, second = wait_for_calls(tap, 2)

    assert answer["message"]["content"] == "chat" and answer["done"] is True
    assert vectors["embeddings"] == [[0.1, 0.2], [0.3, 0.4]]
    assert first["stream"] is False and first["logprobs"] is True
    assert first["truncate"] is None and first["shift"] is None  # not sent, not guessed
    assert first["think"] is False and first["has_tools"] is False
    assert first["has_format"] is True and first["format_bytes"] > 10
    assert first["options"]["num_predict"] == 1
    assert first["done_reason"] == "length" and first["eval_count"] == 1
    assert first["t_first_content"] is not None and first["tool_calls"] == []
    assert second["endpoint"] == "/api/embed" and second["model"] == "embedder"
    assert second["n_inputs"] == 2
    assert second["input_chars"] == len("search_query: a") + len("search_query: bb")
    assert second["prompt_eval_count"] == 12 and second["load_duration"] == 1_000_000
    assert second["n_messages"] == 0


def test_concurrent_calls_are_kept_apart(client):
    def reply(path, payload):
        return {"content": f"answer for {payload['messages'][0]['content']}"}

    results: dict[str, str] = {}

    def ask(tap_url: str, name: str) -> None:
        payload = chat_payload(messages=[{"role": "user", "content": name}], tools=[])
        with httpx.Client(timeout=5, trust_env=False) as c:
            lines = c.post(tap_url + "/api/chat", json=payload).text.splitlines()
        results[name] = "".join(
            json.loads(line)["message"]["content"] for line in lines if line
        )

    with FakeModelServer(reply) as upstream, WireTap(upstream.url) as tap:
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
    reply = {"status": 500, "json": {"error": "model requires more system memory"}}
    with FakeModelServer(lambda path, payload: reply) as upstream:
        with WireTap(upstream.url) as tap:
            r = client.post(tap.url + "/api/chat", json=chat_payload())
            (call,) = wait_for_calls(tap, 1)
    assert r.status_code == 500
    assert r.json() == {"error": "model requires more system memory"}
    assert call["status"] == 500 and call["upstream_error"] is None
    assert call["error_message"] == "model requires more system memory"
    assert call["done_reason"] is None


OVERFLOW = {
    "code": 400,
    "message": "request (9001 tokens) exceeds the available context size "
    "(8192 tokens), try increasing it",
    "type": "exceed_context_size_error",
    "n_prompt_tokens": 9001,
    "n_ctx": 8192,
}


def test_a_refused_overflow_is_recorded_with_its_type_and_sizes(client):
    # With truncation off the model server refuses a request that does not fit, rather
    # than silently dropping turns. The caller must see the refusal unchanged.
    reply = {"status": 400, "json": {"error": OVERFLOW}}
    with FakeModelServer(lambda path, payload: reply) as upstream:
        with WireTap(upstream.url) as tap:
            r = client.post(tap.url + "/api/chat", json=chat_payload(truncate=False))
            (call,) = wait_for_calls(tap, 1)
    assert r.status_code == 400 and r.json() == {"error": OVERFLOW}
    assert call["status"] == 400 and call["truncate"] is False
    assert call["error_type"] == "exceed_context_size_error"
    assert call["error_n_prompt_tokens"] == 9001 and call["error_n_ctx"] == 8192
    assert call["prompt_eval_count"] is None and call["done_reason"] is None


def test_an_error_is_read_in_each_form_a_server_reports_it():
    expected = {
        "error_type": "exceed_context_size_error",
        "error_n_prompt_tokens": 9001,
        "error_n_ctx": 8192,
    }
    as_object = describe_error(OVERFLOW)
    as_string = describe_error(json.dumps({"error": OVERFLOW}))
    as_sentence = describe_error(OVERFLOW["message"])
    for fields in (as_object, as_string, as_sentence):
        assert {k: fields[k] for k in expected} == expected
        assert fields["error_message"].startswith("request (9001 tokens)")
    plain = describe_error("model requires more system memory")
    assert plain == {"error_message": "model requires more system memory"}


def test_an_unreachable_model_server_is_a_502_and_is_recorded(client):
    with FakeModelServer() as upstream:
        dead = upstream.url  # the address stays valid, nothing listens once closed
    with WireTap(dead) as tap:
        r = client.post(tap.url + "/api/chat", json=chat_payload())
        (call,) = wait_for_calls(tap, 1)
    assert r.status_code == 502 and "wiretap" in r.json()["error"]
    assert call["upstream_error"] == "ConnectError" and call["status"] is None


def test_a_caller_that_disconnects_mid_stream_closes_the_upstream_request(client):
    with FakeModelServer(lambda path, payload: {"endless": True}) as upstream:
        with WireTap(upstream.url) as tap:
            with client.stream("POST", tap.url + "/api/chat", json=chat_payload()) as r:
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
        with WireTap(upstream.url) as tap:
            with client.stream("POST", tap.url + "/api/chat", json=chat_payload()) as r:
                next(r.iter_lines())
                left_at = time.monotonic()
            assert upstream.caller_left.wait(3)
            assert time.monotonic() - left_at < 1.0
            (call,) = wait_for_calls(tap, 1)
    assert call["client_disconnected"] is True and call["upstream_error"] is None


def test_bodies_are_written_only_when_asked(client, tmp_path):
    reply = {"content": "secret answer"}
    with FakeModelServer(lambda path, payload: reply) as upstream:
        with WireTap(upstream.url) as tap:
            client.post(tap.url + "/api/chat", json=chat_payload())
            wait_for_calls(tap, 1)
        assert list(tmp_path.iterdir()) == []

        kept = tmp_path / "bodies"
        with WireTap(upstream.url, bodies_dir=kept) as tap:
            client.post(tap.url + "/api/chat", json=chat_payload())
            wait_for_calls(tap, 1)
    assert json.loads((kept / "00001.request").read_bytes())["messages"] == MESSAGES
    assert b"secret" in (kept / "00001.response").read_bytes()


def test_other_endpoints_pass_through(client):
    with FakeModelServer() as upstream, WireTap(upstream.url) as tap:
        assert client.get(tap.url + "/api/version").json() == {"version": "0.0.0-fake"}
        (call,) = wait_for_calls(tap, 1)
    assert call["method"] == "GET" and call["endpoint"] == "/api/version"
    assert call["status"] == 200 and call["n_messages"] == 0
