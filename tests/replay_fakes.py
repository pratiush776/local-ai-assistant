"""Test doubles for the replay suite: a scripted stand-in for one of Splash's model
servers, reached as the real one is, by a socket file. No model.

`FakeModelServer` has what the suite uses of `models.server.Server` (`address`, `stop`
and the facts of the manifest), and speaks the server's language with the helpers of
fake_model_server.py: a streamed reply, an embedding, an error, a stream that waits for
the test to release it, and a stream that never ends (to observe a cancelled request).
"""

import json
import select
import shutil
import socket
import socketserver
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Self

import httpx
from fake_model_server import final, piece, reply, tool_call

from assistant.models import server, wire


class _Listening(socketserver.ThreadingUnixStreamServer):
    """Eight callers at once are let in on a busy machine too: with the usual line of
    five waiting, a socket file turns the others away."""

    daemon_threads = True
    request_queue_size = 64


class FakeModelServer:
    """Start with `with FakeModelServer(answer) as upstream:`, or put it in the place of
    `server.chat` or `server.embeddings`; its socket file is `upstream.address()`.

    `answer(path, payload)` decides each answer. It returns one of:
      bytes                 a streamed reply (fake_model_server.reply), event by event
      an httpx.Response     that response: an error, say
      {"gated": bytes}      the reply's first event, then wait for `release`
      {"endless": True}     events until the caller goes away
      {"silent": True}      one event, then silence
    `caller_left` is set when an endless or silent stream sees its caller hang up.
    """

    model = Path("models") / "fake-model.gguf"
    flags = ("-c", "32768")
    engine = Path("no-engine")

    def __init__(self, answer=None) -> None:
        self.answer = answer or (lambda path, payload: reply("ok"))
        self.requests: list[dict] = []
        self.release = threading.Event()
        self.caller_left = threading.Event()
        self.lock = threading.Lock()
        self.stops = 0
        self._running: _Listening | None = None
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args) -> None:  # keep test output quiet
                pass

            def do_GET(self) -> None:
                if self.path == wire.HEALTH:
                    self._whole(httpx.Response(200, json={"status": "ok"}))
                else:
                    self._whole(httpx.Response(404, json={"error": "no such path"}))

            def do_POST(self) -> None:
                body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                payload = json.loads(body)
                with outer.lock:
                    outer.requests.append(
                        {
                            "path": self.path,
                            "headers": {k.lower(): v for k, v in self.headers.items()},
                            "body": body,
                        }
                    )
                answer = outer.answer(self.path, payload)
                if isinstance(answer, httpx.Response):
                    self._whole(answer)
                elif isinstance(answer, bytes):
                    self._stream(answer)
                elif "gated" in answer:
                    self._stream(answer["gated"], gate=True)
                elif "endless" in answer:
                    self._endless()
                else:
                    self._silent()

            def _whole(self, response: httpx.Response) -> None:
                self.send_response(response.status_code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(response.content)))
                self.end_headers()
                self.wfile.write(response.content)

            def _start_stream(self) -> None:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()

            def _event(self, event: bytes) -> None:
                self.wfile.write(b"%x\r\n%b\r\n" % (len(event), event))
                self.wfile.flush()

            def _stream(self, events: bytes, gate: bool = False) -> None:
                self._start_stream()
                for number, event in enumerate(events.split(b"\n\n")[:-1]):
                    self._event(event + b"\n\n")
                    if gate and number == 0:
                        outer.release.wait(10)
                self.wfile.write(b"0\r\n\r\n")
                self.wfile.flush()

            def _endless(self) -> None:
                self._start_stream()
                try:
                    while True:
                        self._event(piece("x "))
                        time.sleep(0.02)
                except OSError:
                    outer.caller_left.set()  # the write failed: the caller hung up

            def _silent(self) -> None:
                """One event, then nothing — like a model busy reading a long prompt.
                With no write to fail, the only way to learn the caller left is to
                watch the connection for end-of-file."""
                self._start_stream()
                self._event(piece("x "))
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline:
                    readable, _, _ = select.select([self.connection], [], [], 0.05)
                    if readable and not self.connection.recv(1, socket.MSG_PEEK):
                        outer.caller_left.set()
                        return

        self._handler = Handler

    def address(self) -> Path:
        """The socket file, once the stand-in answers on it; starts it when needed."""
        if self._running is None:
            # not under pytest's own folder: a socket file's path has to be short
            self._folder = Path(tempfile.mkdtemp(prefix="replay-"))
            self._running = _Listening(str(self._folder / "model.sock"), self._handler)
            # looks for the end of its work every 0.02 s
            threading.Thread(
                target=self._running.serve_forever, args=(0.02,), daemon=True
            ).start()
        return self._folder / "model.sock"

    def stop(self) -> None:
        self.stops += 1
        self.release.set()
        running, self._running = self._running, None
        if running is not None:
            running.shutdown()
            running.server_close()
            shutil.rmtree(self._folder)

    @property
    def running(self) -> bool:
        return self._running is not None

    def __enter__(self) -> Self:
        self.address()
        return self

    def __exit__(self, *_exc) -> None:
        self.stop()

    def client(self) -> httpx.Client:
        """A client that talks to the stand-in directly."""
        return httpx.Client(
            base_url="http://splash", transport=server.transport(self.address())
        )

    def paths(self) -> list[str]:
        with self.lock:
            return [r["path"] for r in self.requests]


def embedded(path: str, payload: dict) -> httpx.Response:
    """The embedding server's answer: a vector for every input."""
    assert path == wire.EMBEDDINGS, path
    return httpx.Response(
        200,
        json={
            "data": [
                {"index": n, "embedding": [0.0] * 768}
                for n in range(len(payload["input"]))
            ],
            "usage": {"prompt_tokens": 3 * len(payload["input"])},
        },
    )


def stand_ins(monkeypatch, answer) -> tuple[FakeModelServer, FakeModelServer]:
    """Put stand-ins in the place of Splash's two model servers: one that answers as
    `answer` says, and one for embeddings. Returns them, not started."""
    chat, embeddings = FakeModelServer(answer), FakeModelServer(embedded)
    monkeypatch.setattr(server, "chat", chat)
    monkeypatch.setattr(server, "embeddings", embeddings)
    return chat, embeddings


class ScriptedModel:
    """A stand-in "model" for whole-pipeline tests: it answers the turn loop the way
    the real one would be asked to, from a short list of rules.

    A rule is (words in the user's message, first reply, reply after a tool result).
    The first rule whose words are in the latest user message decides; a reply is a
    string (an answer) or a (tool name, arguments) pair."""

    def __init__(self, rules: list[tuple], default: str = "Okay.") -> None:
        self.rules = rules
        self.default = default

    def _rule(self, text: str):
        return next((rule for rule in self.rules if rule[0] in text), None)

    def __call__(self, path: str, payload: dict) -> bytes:
        assert path == wire.CHAT, path
        messages = payload["messages"]
        last_user = max(i for i, m in enumerate(messages) if m["role"] == "user")
        rule = self._rule(messages[last_user]["content"])
        if rule is None:
            return spoken(self.default)
        after_tool = any(m["role"] == "tool" for m in messages[last_user + 1 :])
        said = rule[2] if after_tool else rule[1]
        if isinstance(said, tuple):
            return final(tool_calls=[tool_call(*said)])
        return spoken(said)


def spoken(text: str, **end) -> bytes:
    """A reply streamed word by word, its end built from `end` (see `final`)."""
    first, *rest = text.split(" ")
    return reply(pieces=[first, *(f" {word}" for word in rest)], **end)
