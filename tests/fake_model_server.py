"""A scripted model server for tests, behind `httpx.MockTransport`: no network, no model.

The `model_server` fixture (conftest.py) installs one as the gateway's transport. A test
scripts the replies it wants and then reads back what the gateway put on the wire: the
headers, the body as it was sent (`Seen.body`), and the same request in the shapes the
rest of Splash speaks (`Seen.json`), which is what nearly every test asks about.
"""

import json
import re
import threading
from collections import deque
from dataclasses import dataclass
from functools import cached_property

import httpx

from assistant.models import wire

# What the body of a request says besides the sampling options.
_NOT_OPTIONS = {
    "messages",
    "stream",
    "stream_options",
    "id_slot",
    "chat_template_kwargs",
    "max_tokens",
    "tools",
    "response_format",
}


@dataclass
class Seen:
    """One request the gateway sent."""

    method: str
    url: str
    path: str
    headers: httpx.Headers
    body: dict | None

    @cached_property
    def json(self) -> dict | None:
        """The request as a caller of the gateway wrote it: `messages`, `think`,
        `options`, and `tools` and `format` when it had them."""
        if self.path != wire.CHAT:
            return self.body
        options = {k: v for k, v in self.body.items() if k not in _NOT_OPTIONS}
        if "max_tokens" in self.body:
            options["num_predict"] = self.body["max_tokens"]
        template = self.body["chat_template_kwargs"]
        asked = {
            "messages": _plain(self.body["messages"]),
            "think": template.get("reasoning_effort", template["enable_thinking"]),
            "options": options,
        }
        if "tools" in self.body:
            asked["tools"] = self.body["tools"]
        if "response_format" in self.body:
            asked["format"] = self.body["response_format"]["json_schema"]["schema"]
        return asked

    @property
    def purpose(self) -> str | None:
        return self.headers.get("x-assistant-purpose")

    @property
    def lane(self) -> str | None:
        return self.headers.get("x-assistant-lane")

    @property
    def turn(self) -> str | None:
        return self.headers.get("x-assistant-turn")


def _plain(sent: list[dict]) -> list[dict]:
    """The messages `wire.request` wrote, in Splash's own shape again."""
    messages, names = [], {}
    for message in sent:
        message = dict(message)
        if calls := message.get("tool_calls"):
            names = {call["id"]: call["function"]["name"] for call in calls}
            message["tool_calls"] = [
                {
                    "function": {
                        "name": call["function"]["name"],
                        "arguments": json.loads(call["function"]["arguments"]),
                    }
                }
                for call in calls
            ]
        if call_id := message.pop("tool_call_id", None):
            message["tool_name"] = names[call_id]
        if isinstance(message["content"], list):
            words, *pictures = message["content"]
            message["content"] = words["text"]
            message["images"] = [
                picture["image_url"]["url"].partition("base64,")[2]
                for picture in pictures
            ]
        messages.append(message)
    return messages


_WRITTEN = re.compile(
    r"^\[(?:(?:[A-Z][a-z]+, [A-Z][a-z]+ \d+, \d{4}, )?\d+:\d\d [AP]M, )?"
    r"(?:typed|spoken)\](?:\n|\Z)",
    re.MULTILINE,
)


def untimed(messages: list[dict]) -> list[dict]:
    """`messages` with each message of the person's as they wrote it: without the line
    in front that says when, and whether they spoke or typed. For a test that asks
    about something else; the line has its own (tests/test_top.py)."""
    return [
        {**m, "content": _WRITTEN.sub("", m["content"], count=1)}
        if m["role"] == "user"
        else m
        for m in messages
    ]


def _event(said: dict) -> bytes:
    return b"data: " + json.dumps(said).encode() + b"\n\n"


def _choice(delta: dict, finish_reason: str | None = None) -> bytes:
    return _event(
        {"choices": [{"index": 0, "delta": delta, "finish_reason": finish_reason}]}
    )


def piece(content: str = "", *, thinking: str = "") -> bytes:
    """One mid-reply chunk, as the server streams it."""
    delta = {"content": content}
    if thinking:
        delta["reasoning_content"] = thinking
    return _choice(delta)


def calling(calls: list[dict]) -> bytes:
    """Tool calls as the server streams them: the name first, then the arguments in
    pieces."""
    sent = b""
    for index, call in enumerate(calls):
        function = call["function"]
        written = json.dumps(function["arguments"], ensure_ascii=False)
        opening = {"name": function["name"], "arguments": written[:1]}
        sent += _choice(
            {
                "tool_calls": [
                    {
                        "index": index,
                        "id": f"call-{index}",
                        "type": "function",
                        "function": opening,
                    }
                ]
            }
        ) + _choice(
            {"tool_calls": [{"index": index, "function": {"arguments": written[1:]}}]}
        )
    return sent


def final(
    *,
    done_reason: str = "stop",
    tool_calls: list | None = None,
    prompt_tokens: int = 10,
    cached_tokens: int = 0,
    output_tokens: int = 5,
    read_ms: int = 20,
    write_ms: int = 30,
) -> bytes:
    """The end of a reply: its tool calls, the stop reason and the server's own
    counters."""
    stopped = "tool_calls" if tool_calls and done_reason == "stop" else done_reason
    return (
        calling(tool_calls or [])
        + _choice({}, stopped)
        + _event(
            {
                "choices": [],
                "usage": {
                    "prompt_tokens": prompt_tokens,
                    "completion_tokens": output_tokens,
                    "total_tokens": prompt_tokens + output_tokens,
                },
                "timings": {
                    "cache_n": cached_tokens,
                    "prompt_n": prompt_tokens - cached_tokens,
                    "prompt_ms": read_ms,
                    "predicted_n": output_tokens,
                    "predicted_ms": write_ms,
                },
            }
        )
        + b"data: [DONE]\n\n"
    )


def reply(content: str = "", *, pieces: list[str] | None = None, **end) -> bytes:
    """A whole streamed reply: `content` as one chunk (or `pieces` as several), then its
    end built from `end` (see `final`)."""
    parts = pieces if pieces is not None else ([content] if content else [])
    return b"".join(piece(p) for p in parts) + final(**end)


def tool_call(name: str, arguments: dict) -> dict:
    return {"function": {"name": name, "arguments": arguments}}


def overflow(prompt_tokens: int, window: int) -> httpx.Response:
    """The server's refusal of a prompt that does not fit, verbatim from llama.cpp
    b13597."""
    return httpx.Response(
        400,
        json={
            "error": {
                "code": 400,
                "message": f"request ({prompt_tokens} tokens) exceeds the available "
                f"context size ({window} tokens), try increasing it",
                "type": "exceed_context_size_error",
                "n_prompt_tokens": prompt_tokens,
                "n_ctx": window,
            }
        },
    )


class Stalled(httpx.SyncByteStream):
    """A reply body that sends `before`, then goes quiet — a model silently reading a
    long prompt, or paused mid-answer. It stays quiet until the client closes the
    connection (`closed` is then set: the real server would stop generating) or the test
    calls `finish()`, which sends `after` and ends the reply normally."""

    def __init__(self, before: bytes = b"", after: bytes = b"") -> None:
        self.before = before
        self.after = after
        self.stalled = threading.Event()  # the body has gone quiet
        self.closed = threading.Event()  # the client closed the connection
        self._wake = threading.Event()
        self._finish = False

    def __iter__(self):
        if self.before:
            yield self.before
        self.stalled.set()
        self._wake.wait(20)
        if self._finish and not self.closed.is_set():
            yield self.after

    def finish(self) -> None:
        self._finish = True
        self._wake.set()

    def close(self) -> None:
        self.closed.set()
        self._wake.set()


class FakeModelServer:
    """Answers the gateway's requests from a script and remembers each one."""

    def __init__(self) -> None:
        self.requests: list[Seen] = []
        self._script: deque = deque()
        self._lock = threading.Lock()

    def script(self, *responses) -> None:
        """Queue the answers to the next generation requests, in order. Each is reply
        bytes (see `reply`), an `httpx.Response`, a `Stalled` body, an exception to
        raise, or a callable taking the `Seen` request and returning one of those."""
        with self._lock:
            self._script.extend(responses)

    @property
    def chats(self) -> list[Seen]:
        """The generation requests (not the starts, nor the embeddings)."""
        return [r for r in self.requests if r.path == wire.CHAT]

    def handle(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        seen = Seen(
            request.method, str(request.url), request.url.path, request.headers, body
        )
        with self._lock:
            self.requests.append(seen)
            is_chat = seen.path == wire.CHAT
            scripted = self._script.popleft() if is_chat and self._script else None
        if seen.path == wire.HEALTH:
            return httpx.Response(200, json={"status": "ok"})
        if seen.path == wire.EMBEDDINGS:
            return httpx.Response(
                200,
                json={
                    "data": [
                        {"index": n, "embedding": [0.0, 1.0, 0.0]}
                        for n in range(len(body["input"]))
                    ],
                    "usage": {"prompt_tokens": 3 * len(body["input"])},
                },
            )
        assert is_chat, f"no such path on the model server: {seen.path}"
        answer = scripted if scripted is not None else reply("ok")
        if callable(answer) and not isinstance(answer, Stalled):
            answer = answer(seen)
        if isinstance(answer, BaseException):
            raise answer
        if isinstance(answer, httpx.Response):
            return answer
        if isinstance(answer, Stalled):
            return httpx.Response(200, stream=answer)
        return httpx.Response(200, content=answer)
