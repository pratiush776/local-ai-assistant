"""Test doubles for the replay suite: a scripted stand-in for the model server.

`FakeModelServer` speaks just enough of the model server's HTTP interface for the wire tap
and the replay pipeline to be exercised with no model: a streamed chat reply, a
single-token classifier reply, an embedding reply, an error, a stream that waits for the
test to release it, and a stream that never ends (to observe a cancelled request).
"""

import json
import select
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Self

# What the fake reports in the final chunk of a streamed chat reply.
FINAL_STATS = {
    "done": True,
    "done_reason": "stop",
    "prompt_eval_count": 321,
    "prompt_eval_cached_count": 300,
    "eval_count": 7,
    "load_duration": 4_000_000,
    "prompt_eval_duration": 250_000_000,
    "eval_duration": 90_000_000,
    "total_duration": 350_000_000,
}


def chat_chunks(reply: dict) -> list[dict]:
    """A scripted reply -> the stream of chunks the model server would send for it.

    `reply` may carry `thinking`, `content` (streamed word by word) and `tool_calls`, plus
    overrides for the final statistics under `final`."""
    chunks = []
    if reply.get("thinking"):
        chunks.append({"message": {"role": "assistant", "thinking": reply["thinking"]}})
    words = reply.get("content", "").split(" ") if reply.get("content") else []
    for i, word in enumerate(words):
        piece = word if i == len(words) - 1 else word + " "
        chunks.append({"message": {"role": "assistant", "content": piece}})
    if reply.get("tool_calls"):
        chunks.append(
            {
                "message": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {"function": {"name": name, "arguments": args}}
                        for name, args in reply["tool_calls"]
                    ],
                }
            }
        )
    final = {"message": {"role": "assistant", "content": ""}, **FINAL_STATS}
    final.update(reply.get("final", {}))
    chunks.append(final)
    return [{"model": "fake", **chunk} for chunk in chunks]


class FakeModelServer:
    """Start with `with FakeModelServer(reply) as server:`; point clients at `server.url`.

    `reply(path, payload)` decides each answer. It returns one of:
      {"content"/"thinking"/"tool_calls"/"final": ...}  a chat reply (streamed or not, as asked)
      {"json": {...}}                                   that JSON object as the whole body
      {"status": 500, "json": {...}}                    an error response
      {"gated": [...chunks...]}                         first chunk, then wait for `release`
      {"endless": True}                                 chunks until the caller goes away
      {"silent": True}                                  one chunk, then silence
    `caller_left` is set when an endless or silent stream sees its caller hang up.
    """

    def __init__(self, reply=None) -> None:
        self.reply = reply or (lambda path, payload: {"content": "ok"})
        self.requests: list[dict] = []
        self.release = threading.Event()
        self.caller_left = threading.Event()
        self.lock = threading.Lock()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args) -> None:  # keep test output quiet
                pass

            def do_GET(self) -> None:
                self._json(200, {"version": "0.0.0-fake"})

            def do_POST(self) -> None:
                body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                try:
                    payload = json.loads(body) if body else {}
                except ValueError:
                    payload = {}
                with outer.lock:
                    outer.requests.append(
                        {
                            "path": self.path,
                            "headers": {k.lower(): v for k, v in self.headers.items()},
                            "body": body,
                            "payload": payload,
                        }
                    )
                reply = outer.reply(self.path, payload)
                if "json" in reply:
                    self._json(reply.get("status", 200), reply["json"])
                elif "gated" in reply:
                    self._stream(reply["gated"], gate=True)
                elif reply.get("endless"):
                    self._endless()
                elif reply.get("silent"):
                    self._silent()
                elif payload.get("stream", True):
                    self._stream(chat_chunks(reply))
                else:
                    self._json(200, _collapse(chat_chunks(reply)))

            def _json(self, status: int, obj: dict) -> None:
                body = json.dumps(obj).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _start_stream(self) -> None:
                self.send_response(200)
                self.send_header("Content-Type", "application/x-ndjson")
                self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()

            def _chunk(self, obj: dict) -> None:
                data = json.dumps(obj).encode() + b"\n"
                self.wfile.write(b"%x\r\n%b\r\n" % (len(data), data))
                self.wfile.flush()

            def _stream(self, chunks: list[dict], gate: bool = False) -> None:
                self._start_stream()
                for i, chunk in enumerate(chunks):
                    self._chunk(chunk)
                    if gate and i == 0:
                        outer.release.wait(10)
                self.wfile.write(b"0\r\n\r\n")
                self.wfile.flush()

            def _endless(self) -> None:
                self._start_stream()
                try:
                    while True:
                        self._chunk({"message": {"role": "assistant", "content": "x "}})
                        time.sleep(0.02)
                except OSError:
                    outer.caller_left.set()  # the write failed: the caller hung up

            def _silent(self) -> None:
                """One chunk, then nothing — like a model busy reading a long prompt.
                With no write to fail, the only way to learn the caller left is to
                watch the connection for end-of-file."""
                self._start_stream()
                self._chunk({"message": {"role": "assistant", "content": "x "}})
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline:
                    readable, _, _ = select.select([self.connection], [], [], 0.05)
                    if readable and not self.connection.recv(1, socket.MSG_PEEK):
                        outer.caller_left.set()
                        return

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self._server.server_address[1]}"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def __enter__(self) -> Self:
        self._thread.start()
        return self

    def __exit__(self, *_exc) -> None:
        self.release.set()
        self._server.shutdown()
        self._server.server_close()

    def paths(self) -> list[str]:
        with self.lock:
            return [r["path"] for r in self.requests]


def classifier_reply(label: str) -> dict:
    """What the model server returns for a single-token classification: the token and
    its log-probabilities, which is what the router and the effort classifier read."""
    return {
        "json": {
            "model": "fake",
            "message": {"role": "assistant", "content": label},
            "logprobs": [
                {
                    "token": label,
                    "logprob": -0.01,
                    "top_logprobs": [{"token": label, "logprob": -0.01}],
                }
            ],
            "done": True,
            "done_reason": "length",
            "prompt_eval_count": 400,
            "prompt_eval_cached_count": 9,
            "eval_count": 1,
            "load_duration": 3_000_000,
            "prompt_eval_duration": 800_000_000,
            "eval_duration": 1_000_000,
            "total_duration": 900_000_000,
        }
    }


class ScriptedModel:
    """A stand-in "model" for whole-pipeline tests: it answers today's backend the way
    the real one would be asked to, from a short list of rules.

    A rule is (words in the user's message, first reply, reply after a tool result).
    The first rule whose words are in the latest user message decides; a reply is a
    string (an answer) or a (tool name, arguments) pair. The router is told `action`
    when the matching rule starts with a tool call, `chat` otherwise."""

    def __init__(self, rules: list[tuple], default: str = "Okay.") -> None:
        self.rules = rules
        self.default = default

    def _rule(self, text: str):
        return next((rule for rule in self.rules if rule[0] in text), None)

    def __call__(self, path: str, payload: dict) -> dict:
        if path.endswith("/embed"):
            inputs = payload.get("input") or []
            return {"json": {"embeddings": [[0.0] * 768 for _ in inputs]}}
        messages = payload.get("messages") or []
        if payload.get("logprobs"):
            prompt = messages[0]["content"]
            if not prompt.startswith("Classify"):
                return classifier_reply("none")  # the thinking-effort classifier
            rule = self._rule(prompt.rsplit("Request:", 1)[1])
            acts = rule is not None and isinstance(rule[1], tuple)
            return classifier_reply("action" if acts else "chat")
        last_user = max(i for i, m in enumerate(messages) if m["role"] == "user")
        rule = self._rule(messages[last_user]["content"])
        if rule is None:
            return {"content": self.default}
        after_tool = any(m["role"] == "tool" for m in messages[last_user + 1 :])
        reply = rule[2] if after_tool else rule[1]
        if isinstance(reply, tuple):
            return {"tool_calls": [reply]}
        return {"content": reply}


def _collapse(chunks: list[dict]) -> dict:
    """The non-streamed form of a reply: one object with the whole message."""
    message: dict = {"role": "assistant", "content": ""}
    for chunk in chunks:
        part = chunk.get("message", {})
        message["content"] += part.get("content", "")
        if part.get("thinking"):
            message["thinking"] = message.get("thinking", "") + part["thinking"]
        if part.get("tool_calls"):
            message["tool_calls"] = part["tool_calls"]
    return {**chunks[-1], "message": message}
