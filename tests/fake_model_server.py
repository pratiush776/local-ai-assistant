"""A scripted model server for tests, behind `httpx.MockTransport`: no network, no model.

The `model_server` fixture (conftest.py) installs one as the gateway's transport. A test
scripts the replies it wants and then reads back exactly what the gateway put on the
wire — the body and the headers — which is the seam every model call now shares.
"""

import json
import threading
from collections import deque
from dataclasses import dataclass

import httpx


@dataclass
class Seen:
    """One request the gateway sent."""

    method: str
    url: str
    path: str
    headers: httpx.Headers
    json: dict | None

    @property
    def purpose(self) -> str | None:
        return self.headers.get("x-assistant-purpose")

    @property
    def lane(self) -> str | None:
        return self.headers.get("x-assistant-lane")

    @property
    def turn(self) -> str | None:
        return self.headers.get("x-assistant-turn")


def _line(obj: dict) -> bytes:
    return json.dumps(obj).encode() + b"\n"


def piece(content: str = "", *, thinking: str = "", logprobs: list | None = None):
    """One mid-reply chunk, as the server streams it."""
    message = {"role": "assistant", "content": content}
    if thinking:
        message["thinking"] = thinking
    chunk: dict = {"message": message, "done": False}
    if logprobs is not None:
        chunk["logprobs"] = logprobs
    return _line(chunk)


def final(
    *,
    done_reason: str = "stop",
    tool_calls: list | None = None,
    prompt_tokens: int = 10,
    cached_tokens: int = 0,
    output_tokens: int = 5,
    load_ms: int = 5,
    read_ms: int = 20,
    write_ms: int = 30,
) -> bytes:
    """The last chunk of a reply: the stop reason and the server's own counters. Like
    the real server, tool calls ride on it."""
    message: dict = {"role": "assistant", "content": ""}
    if tool_calls:
        message["tool_calls"] = tool_calls
    return _line(
        {
            "message": message,
            "done": True,
            "done_reason": done_reason,
            "prompt_eval_count": prompt_tokens,
            "prompt_eval_cached_count": cached_tokens,
            "eval_count": output_tokens,
            "load_duration": load_ms * 1_000_000,
            "prompt_eval_duration": read_ms * 1_000_000,
            "eval_duration": write_ms * 1_000_000,
        }
    )


def reply(content: str = "", *, pieces: list[str] | None = None, **end) -> bytes:
    """A whole streamed reply: `content` as one chunk (or `pieces` as several), then the
    final chunk built from `end` (see `final`)."""
    parts = pieces if pieces is not None else ([content] if content else [])
    return b"".join(piece(p) for p in parts) + final(**end)


def tool_call(name: str, arguments: dict) -> dict:
    return {"function": {"name": name, "arguments": arguments}}


def label_logprobs(probs: dict[str, float]) -> bytes:
    """The reply to a one-token classifier call: `probs` as the first token's
    alternatives (the router and the effort classifier read exactly this)."""
    import math

    top = [{"token": tok, "logprob": math.log(p)} for tok, p in probs.items()]
    first = max(probs, key=probs.get)
    return piece(first, logprobs=[{"token": first, "top_logprobs": top}]) + final(
        done_reason="length", output_tokens=1
    )


def overflow(prompt_tokens: int, window: int) -> httpx.Response:
    """The server's refusal of a prompt that does not fit, verbatim from Ollama 0.40.0
    with `truncate: false` (experiments/project-9c-gateway/overflow_probe.py)."""
    inner = {
        "error": {
            "code": 400,
            "message": f"request ({prompt_tokens} tokens) exceeds the available context "
            f"size ({window} tokens), try increasing it",
            "type": "exceed_context_size_error",
            "n_prompt_tokens": prompt_tokens,
            "n_ctx": window,
        }
    }
    return httpx.Response(400, json={"error": json.dumps(inner)})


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
        self.models = ["maternion/spark-x2.6:4b", "nomic-embed-text:latest"]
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
        """The generation requests (not loads, unloads, embeddings or listings)."""
        return [
            r for r in self.requests if r.path == "/api/chat" and r.json["messages"]
        ]

    def handle(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        seen = Seen(
            request.method, str(request.url), request.url.path, request.headers, body
        )
        with self._lock:
            self.requests.append(seen)
            is_chat = seen.path == "/api/chat" and bool(body["messages"])
            scripted = self._script.popleft() if is_chat and self._script else None
        if seen.path == "/api/tags":
            return httpx.Response(
                200, json={"models": [{"name": n} for n in self.models]}
            )
        if seen.path == "/api/embed":
            return httpx.Response(
                200,
                json={
                    "embeddings": [[0.0, 1.0, 0.0] for _ in body["input"]],
                    "prompt_eval_count": 3 * len(body["input"]),
                    "load_duration": 2_000_000,
                },
            )
        if not is_chat:  # an empty conversation: a load, or an unload
            reason = "unload" if body.get("keep_alive") == 0 else "load"
            return httpx.Response(200, json={"done": True, "done_reason": reason})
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
