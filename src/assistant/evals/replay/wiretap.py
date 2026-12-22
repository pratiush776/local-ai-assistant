"""The wire tap: a recording pass-through proxy in front of the model servers.

During a replay run every request the assistant makes to a model goes through this proxy.
It listens on a port of this machine and passes each request on to the socket file of the
server it is for: the one that answers, or the one for embeddings. It forwards the request
bytes unchanged, streams the response back chunk by chunk as it arrives, and writes down
what crossed the wire: when, to which endpoint, with which settings, and what came back.
It is the second of the instrument's two boundaries (the first is what a surface
receives). It reads the servers' own language (`models/wire.py` writes it) and nothing of
how the backend is built.

What it keeps per call is metadata, not text: sizes, counts, timings, and a stable hash of
each message, so "does this request begin exactly like the previous one?" can be answered
later without storing the conversation. Full bodies are written only when a `bodies_dir`
is given, because they are private.

Design notes
- One request per connection (`Connection: close`). The callers are local, so reconnecting
  costs well under a millisecond; in exchange there is no keep-alive state to get wrong,
  and "the client's side of the socket reached end-of-file" means exactly one thing: the
  caller gave up. When that happens mid-stream the upstream request is cancelled at once,
  which is what lets a later cancel feature be timed through this tap.
- asyncio rather than a thread per connection, for that same reason: waiting for "the next
  upstream chunk OR the client leaving" is a single `asyncio.wait`, with no socket shared
  between threads.
- Bytes are forwarded first and parsed second, so the recording can never delay a token.
"""

import asyncio
import contextlib
import hashlib
import json
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Self

import httpx

from ...models import gateway, server, wire

# Headers that describe one hop rather than the message; a proxy does not forward them.
_HOP_HEADERS = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "proxy-connection",
        "te",
        "trailer",
        "transfer-encoding",
        "upgrade",
    }
)
# The model gateway labels each request with X-Assistant-* headers (purpose, lane, turn,
# and a call id that joins its records to these). Every header with this prefix is kept.
_LABEL_PREFIX = "x-assistant-"
# What a request says besides its sampling options, among the values that are plain
# numbers or switches.
_NOT_OPTIONS = frozenset({"stream", "id_slot", "max_tokens", "logprobs"})
_THINK_TAGS = ("<think>", "</think>")
_HEAD_CHARS = 64  # how much of the first message identifies the call site


def stable_hash(value) -> str:
    """A short, stable fingerprint of a JSON value (key order does not matter)."""
    canonical = json.dumps(
        value, sort_keys=True, ensure_ascii=False, separators=(",", ":")
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def _size(value) -> int:
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")))


def blank_record() -> dict:
    """Every field a call record carries, at its 'nothing seen' value.

    The names are those of ollama's interface, the first server the suite measured:
    every run is stored with them, so a run made on any server compares with any other."""
    return {
        "seq": 0,
        "context": {},
        "ts_request": 0.0,  # wall clock when the request arrived (epoch seconds)
        "method": "",
        "endpoint": "",
        "status": None,
        # seconds since the request arrived
        "t_first_byte": None,
        "t_first_thinking": None,
        "t_first_content": None,
        "t_first_tool_call": None,
        "t_last_byte": None,
        "duration_s": None,
        "request_bytes": 0,
        "response_bytes": 0,
        "n_chunks": 0,
        # what was asked
        "model": None,
        "think": None,
        "stream": None,
        "options": {},
        "place": None,  # which of the server's conversations it was read into
        # May the server drop the start of a prompt that does not fit (`truncate`), or
        # of a conversation that outgrows the window while it writes (`shift`)?
        "truncate": None,
        "shift": None,
        "logprobs": False,
        "has_tools": False,
        "n_tools": 0,
        "tools_bytes": 0,
        "tools_hash": None,
        "has_format": False,
        "format_bytes": 0,
        "n_messages": 0,
        "message_roles": [],
        "message_chars": [],
        "message_hashes": [],
        "head_hash": None,
        "n_inputs": 0,
        "input_chars": 0,
        "watch_present": [],
        "labels": {},
        # what came back
        "done_reason": None,
        "prompt_eval_count": None,
        "prompt_eval_cached_count": None,  # tokens reused instead of read again
        "eval_count": None,
        # in nanoseconds; the first and the last are only in runs stored from ollama
        "load_duration": None,
        "prompt_eval_duration": None,
        "eval_duration": None,
        "total_duration": None,
        "tool_calls": [],
        "content_chars": 0,
        "thinking_chars": 0,
        "think_tag_in_content": False,
        "error_type": None,
        "error_message": None,
        "error_n_prompt_tokens": None,
        "error_n_ctx": None,
        "parsed": True,
        # how it ended
        "client_disconnected": False,
        "upstream_error": None,
    }


def describe_request(payload: dict, watch: tuple[str, ...] = ()) -> dict:
    """The request-side fields of a call record, from the decoded JSON body.

    Text never leaves this function: each message becomes a hash, a role and a length.
    `watch` is a list of strings the caller wants located (the thread's own user turns);
    the answer is one boolean per string — is it anywhere in this request?"""
    fields: dict = {
        "stream": payload.get("stream"),
        "logprobs": bool(payload.get("logprobs")),
    }
    messages = payload.get("messages") or []
    if messages:  # a generation call
        options = {
            key: value
            for key, value in payload.items()
            if key not in _NOT_OPTIONS and isinstance(value, bool | int | float)
        }
        if "max_tokens" in payload:
            options["num_predict"] = payload["max_tokens"]
        # Not on the wire: the server has one model and one window, refuses a prompt
        # that does not fit, and never drops text.
        options["num_ctx"] = server.WINDOW
        fields.update(model=server.MODEL, options=options, truncate=False, shift=False)
        template = payload.get("chat_template_kwargs") or {}
        fields["think"] = template.get(
            "reasoning_effort", template.get("enable_thinking")
        )
    elif "prompt" in payload:  # a text read with no reply written
        options = {
            "num_ctx": server.WINDOW,
            "num_predict": payload.get("n_predict"),
        }
        fields.update(model=server.MODEL, options=options, truncate=False, shift=False)
    slot = payload.get("id_slot")
    if slot in range(len(gateway.PLACES)):
        fields["place"] = gateway.PLACES[slot]

    tools = payload.get("tools")
    if tools:
        fields.update(
            has_tools=True,
            n_tools=len(tools),
            tools_bytes=_size(tools),
            tools_hash=stable_hash(tools),
        )
    answer_format = payload.get("response_format") or {}
    schema = (answer_format.get("json_schema") or {}).get("schema")
    if schema:
        fields.update(has_format=True, format_bytes=_size(schema))

    texts = [_message_text(m) for m in messages]
    fields.update(
        n_messages=len(messages),
        message_roles=[str(m.get("role", "")) for m in messages],
        message_chars=[
            len(text) + (_size(m["tool_calls"]) if m.get("tool_calls") else 0)
            for m, text in zip(messages, texts)
        ],
        message_hashes=[stable_hash(m) for m in messages],
    )
    if texts:
        fields["head_hash"] = stable_hash(texts[0][:_HEAD_CHARS])

    inputs = payload.get("input")
    if inputs is not None:  # the embedding endpoint
        items = inputs if isinstance(inputs, list) else [inputs]
        fields.update(n_inputs=len(items), input_chars=sum(len(str(i)) for i in items))
        texts = [str(i) for i in items]

    if watch:
        haystack = "\n".join(texts)
        fields["watch_present"] = [needle in haystack for needle in watch]
    return fields


def _message_text(message: dict) -> str:
    content = message.get("content")
    return content if isinstance(content, str) else ""


OVERFLOW_ERROR = "exceed_context_size_error"


def describe_error(error) -> dict:
    """The error fields of a call record, from the error a response carries.

    The one that matters is the refused overflow: a request that does not fit the window
    comes back as HTTP 400 with this type, the prompt's token count and the window's
    size."""
    if not isinstance(error, dict):
        return {"error_message": str(error)[:200]}
    return {
        "error_message": str(error.get("message") or error)[:200],
        "error_type": error.get("type"),
        "error_n_prompt_tokens": error.get("n_prompt_tokens"),
        "error_n_ctx": error.get("n_ctx"),
    }


def _nanoseconds(ms: float | None) -> int | None:
    return None if ms is None else round(ms * 1_000_000)


class ResponseReader:
    """Reads the response as it streams past and fills in the record's response fields.

    A reply is streamed as lines of `data: {...}` with the server's counts on the last
    ones, then `data: [DONE]`. An embedding or an error is one line of JSON."""

    def __init__(self, record: dict) -> None:
        self._record = record
        self._buffer = b""
        self._tail = ""  # end of the visible text so far: a tag may straddle two chunks
        # the tool calls written so far, by their place in the reply
        self._calls: dict[int, dict] = {}

    def feed(self, chunk: bytes, at: float) -> None:
        self._buffer += chunk
        *lines, self._buffer = self._buffer.split(b"\n")
        for line in lines:
            self._line(line, at)

    def finish(self, at: float) -> None:
        if self._buffer.strip():
            self._line(self._buffer, at)
        self._buffer = b""

    def _line(self, line: bytes, at: float) -> None:
        said = line.removeprefix(b"data:").strip()
        if said == b"[DONE]":
            self._record["tool_calls"] = [
                call for written in self._calls.values() if (call := _whole(written))
            ]
            return
        try:
            item = json.loads(said)
        except ValueError:
            return
        if not isinstance(item, dict):
            return
        for choice in item.get("choices") or []:
            self._choice(choice, at)
        record = self._record
        if usage := item.get("usage"):
            record["prompt_eval_count"] = usage.get("prompt_tokens")
            record["eval_count"] = usage.get("completion_tokens")
        if item.get("stop") is True:  # the end of a reading
            record["done_reason"] = "stop"
            record["prompt_eval_count"] = item.get("tokens_evaluated")
            record["eval_count"] = item.get("tokens_predicted")
        if timings := item.get("timings"):
            record["prompt_eval_cached_count"] = timings.get("cache_n")
            record["prompt_eval_duration"] = _nanoseconds(timings.get("prompt_ms"))
            record["eval_duration"] = _nanoseconds(timings.get("predicted_ms"))
        if item.get("error"):
            record.update(describe_error(item["error"]))

    def _choice(self, choice: dict, at: float) -> None:
        record = self._record
        if reason := choice.get("finish_reason"):
            record["done_reason"] = "stop" if reason == "tool_calls" else reason
        delta = choice.get("delta") or {}
        thinking = delta.get("reasoning_content") or ""
        content = delta.get("content") or ""
        if thinking:
            record["thinking_chars"] += len(thinking)
            if record["t_first_thinking"] is None:
                record["t_first_thinking"] = at
        if content:
            record["content_chars"] += len(content)
            if record["t_first_content"] is None:
                record["t_first_content"] = at
            window = self._tail + content
            if any(tag in window for tag in _THINK_TAGS):
                record["think_tag_in_content"] = True
            self._tail = window[-8:]
        # A tool call is written over several chunks: the first names the tool, the
        # rest are pieces of its arguments.
        for part in delta.get("tool_calls") or []:
            call = self._calls.setdefault(part["index"], {"name": "", "arguments": ""})
            function = part.get("function") or {}
            if function.get("name") and record["t_first_tool_call"] is None:
                record["t_first_tool_call"] = at
            for key in call:
                call[key] += function.get(key) or ""


def _whole(written: dict) -> dict | None:
    """A tool call as the record keeps it: its tool and the names of its arguments. None
    when the reply was cut off inside it: the backend can not run it either."""
    try:
        arguments = json.loads(written["arguments"] or "{}")
    except ValueError:
        return None
    keys = sorted(arguments) if isinstance(arguments, dict) else []
    return {"name": written["name"], "arg_keys": keys}


@dataclass
class _Request:
    method: str
    target: str
    headers: list[tuple[str, str]]
    body: bytes


async def _read_request(reader: asyncio.StreamReader) -> _Request | None:
    """Read one HTTP/1.1 request; None when the client connected and left without one."""
    try:
        head = await reader.readuntil(b"\r\n\r\n")
    except (asyncio.IncompleteReadError, asyncio.LimitOverrunError):
        return None
    request_line, *header_lines = head.decode("latin-1").split("\r\n")
    method, target, _version = request_line.split(" ", 2)
    headers = []
    for line in header_lines:
        if line:
            name, _, value = line.partition(":")
            headers.append((name.strip(), value.strip()))
    named = {name.lower(): value for name, value in headers}
    if "chunked" in named.get("transfer-encoding", "").lower():
        body = await _read_chunked(reader)
    else:
        body = await reader.readexactly(int(named.get("content-length") or 0))
    return _Request(method, target, headers, body)


async def _read_chunked(reader: asyncio.StreamReader) -> bytes:
    parts = []
    while True:
        size = int((await reader.readline()).split(b";", 1)[0].strip() or b"0", 16)
        if size == 0:
            while (await reader.readline()).strip():  # trailers, then the blank line
                pass
            return b"".join(parts)
        parts.append(await reader.readexactly(size))
        await reader.readline()  # the line break that closes each chunk


async def _client_gone(reader: asyncio.StreamReader) -> None:
    """Return when the client closes its side. Anything it sends meanwhile is ignored:
    this server answers one request per connection."""
    while await reader.read(4096):
        pass


async def _reply(writer: asyncio.StreamWriter, status: int, reason: str, text: str):
    body = json.dumps({"error": text}).encode()
    head = (
        f"HTTP/1.1 {status} {reason}\r\nContent-Type: application/json\r\n"
        f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n"
    )
    writer.write(head.encode("latin-1") + body)
    await writer.drain()


def _response_head(response: httpx.Response, *, chunked: bool) -> bytes:
    lines = [f"HTTP/1.1 {response.status_code} {response.reason_phrase}".encode()]
    for name, value in response.headers.raw:
        lower = name.lower().decode("latin-1")
        if lower in _HOP_HEADERS or (chunked and lower == "content-length"):
            continue
        lines.append(name + b": " + value)
    if chunked:
        lines.append(b"Transfer-Encoding: chunked")
    lines.append(b"Connection: close")
    return b"\r\n".join(lines) + b"\r\n\r\n"


def _client(socket: Path) -> httpx.AsyncClient:
    """A client of the server that listens on the file `socket`. No read timeout: a model
    call may take minutes."""
    return httpx.AsyncClient(
        base_url="http://splash",
        transport=httpx.AsyncHTTPTransport(uds=str(socket), verify=False),
        timeout=httpx.Timeout(None, connect=10.0),
    )


class WireTap:
    """Start it, point the assistant at `url`, read `calls()` afterwards. `chat` and
    `embeddings` are the socket files of the two model servers.

    `set_context` labels every call that arrives from then on (the suite sets the thread,
    repetition and turn before it submits each message), so calls are attributed to turns
    without comparing clocks across processes."""

    def __init__(
        self, chat: Path, embeddings: Path, *, bodies_dir: Path | None = None
    ) -> None:
        self._sockets = (chat, embeddings)
        self.url = ""
        self._bodies_dir = bodies_dir
        self._lock = threading.Lock()
        self._idle = threading.Condition(self._lock)
        self._in_flight = 0
        self._calls: list[dict] = []
        self._context: dict = {}
        self._watch: tuple[str, ...] = ()
        self._seq = 0
        self._ready = threading.Event()
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._closing: asyncio.Event | None = None
        self._chat: httpx.AsyncClient | None = None
        self._embeddings: httpx.AsyncClient | None = None
        self._tasks: set[asyncio.Task] = set()
        self._failure: BaseException | None = None

    # ---- lifecycle ----
    def start(self) -> str:
        if self._thread is not None:
            raise RuntimeError("the wire tap is already running")
        self._thread = threading.Thread(target=self._run, name="wiretap", daemon=True)
        self._thread.start()
        if not self._ready.wait(10) or not self.url:
            raise RuntimeError(f"the wire tap did not start: {self._failure!r}")
        return self.url

    def stop(self) -> None:
        if self._thread is None:
            return
        if self._loop is not None and self._closing is not None:
            self._loop.call_soon_threadsafe(self._closing.set)
        self._thread.join(timeout=10)
        self._thread = None

    def __enter__(self) -> Self:
        self.start()
        return self

    def __exit__(self, *_exc) -> None:
        self.stop()

    def _run(self) -> None:
        try:
            asyncio.run(self._main())
        except BaseException as exc:  # noqa: BLE001 — surfaced by start()
            self._failure = exc
        finally:
            self._ready.set()

    async def _main(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._closing = asyncio.Event()
        chat, embeddings = map(_client, self._sockets)
        async with chat, embeddings:
            self._chat, self._embeddings = chat, embeddings
            listener = await asyncio.start_server(self._handle, "127.0.0.1", 0)
            port = listener.sockets[0].getsockname()[1]
            self.url = f"http://127.0.0.1:{port}"
            self._ready.set()
            await self._closing.wait()
            listener.close()
            for task in list(self._tasks):
                task.cancel()
            await asyncio.gather(*self._tasks, return_exceptions=True)
            await listener.wait_closed()

    # ---- what the suite calls ----
    def set_context(self, context: dict | None = None, watch=()) -> None:
        with self._lock:
            self._context = dict(context or {})
            self._watch = tuple(watch)

    def calls(self, since: int = 0) -> list[dict]:
        """Finished call records, oldest first, from position `since` on."""
        with self._lock:
            return [dict(record) for record in self._calls[since:]]

    def count(self) -> int:
        with self._lock:
            return len(self._calls)

    def settle(self, timeout: float = 5.0) -> bool:
        """Wait until no call is in flight. A record is filed a moment after the caller
        has its whole response, so the suite settles the tap before reading a turn's
        calls. False if something is still in flight after `timeout`."""
        with self._idle:
            return self._idle.wait_for(lambda: self._in_flight == 0, timeout)

    # ---- one connection ----
    async def _handle(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        task = asyncio.current_task()
        self._tasks.add(task)
        try:
            try:
                request = await _read_request(reader)
            except ValueError:
                await _reply(writer, 400, "Bad Request", "wiretap: malformed request")
                return
            if request is not None:
                await self._serve(request, reader, writer)
        except (ConnectionError, asyncio.IncompleteReadError):
            pass  # the caller dropped the connection; there is nobody left to answer
        finally:
            self._tasks.discard(task)
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()

    async def _serve(
        self,
        request: _Request,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        started = time.perf_counter()
        record = self._open_record(request)
        kept: list[bytes] | None = [] if self._bodies_dir is not None else None
        delivered = asyncio.Event()  # set once the whole response has been forwarded
        relay = asyncio.create_task(
            self._relay(request, record, writer, started, kept, delivered)
        )
        gone = asyncio.create_task(_client_gone(reader))
        try:
            await asyncio.wait({relay, gone}, return_when=asyncio.FIRST_COMPLETED)
            if not relay.done() and not delivered.is_set():
                # The caller hung up while the answer was still coming: stop asking for
                # it. Cancelling the relay closes the upstream request.
                record["client_disconnected"] = True
                relay.cancel()
        except asyncio.CancelledError:
            relay.cancel()  # the tap itself is shutting down
            raise
        finally:
            gone.cancel()
            await asyncio.gather(relay, gone, return_exceptions=True)
            record["duration_s"] = round(time.perf_counter() - started, 6)
            self._close_record(record, request, kept)

    async def _relay(
        self,
        request: _Request,
        record: dict,
        writer: asyncio.StreamWriter,
        started: float,
        kept: list[bytes] | None,
        delivered: asyncio.Event,
    ) -> None:
        headers = [
            (name, value)
            for name, value in request.headers
            if name.lower() not in _HOP_HEADERS | {"host", "content-length"}
        ]
        reader = ResponseReader(record)
        embedding = record["endpoint"] == wire.EMBEDDINGS
        client = self._embeddings if embedding else self._chat
        head_sent = False
        try:
            async with client.stream(
                request.method,
                request.target,
                headers=headers,
                content=request.body,
            ) as response:
                record["status"] = response.status_code
                encoding = response.headers.get("content-encoding", "identity")
                record["parsed"] = encoding.lower() in ("", "identity")
                bodiless = request.method == "HEAD" or response.status_code in (
                    204,
                    304,
                )
                chunked = "content-length" not in response.headers and not bodiless
                writer.write(_response_head(response, chunked=chunked))
                head_sent = True
                await writer.drain()
                async for chunk in response.aiter_raw():
                    if not chunk:
                        continue
                    at = round(time.perf_counter() - started, 6)
                    if record["t_first_byte"] is None:
                        record["t_first_byte"] = at
                    record["t_last_byte"] = at
                    record["response_bytes"] += len(chunk)
                    record["n_chunks"] += 1
                    if chunked:
                        writer.write(b"%x\r\n%b\r\n" % (len(chunk), chunk))
                    else:
                        writer.write(chunk)
                    await writer.drain()
                    if record["parsed"]:
                        reader.feed(chunk, at)
                    if kept is not None:
                        kept.append(chunk)
                if chunked:
                    writer.write(b"0\r\n\r\n")
                    await writer.drain()
                # From here the caller has everything: it may close first without that
                # meaning it gave up.
                delivered.set()
                if record["parsed"]:
                    reader.finish(record["t_last_byte"] or 0.0)
        except httpx.HTTPError as exc:
            record["upstream_error"] = type(exc).__name__
            if not head_sent:
                with contextlib.suppress(ConnectionError):
                    await _reply(
                        writer,
                        502,
                        "Bad Gateway",
                        f"wiretap: the model server did not answer ({type(exc).__name__})",
                    )
            # Once the stream is under way there is no status left to change: closing
            # the connection without the final chunk tells the caller it was cut short.
        except ConnectionError:
            record["client_disconnected"] = True

    # ---- records ----
    def _open_record(self, request: _Request) -> dict:
        record = blank_record()
        with self._lock:
            self._seq += 1
            self._in_flight += 1
            record["seq"] = self._seq
            record["context"] = dict(self._context)
            watch = self._watch
        record.update(
            ts_request=time.time(),
            method=request.method,
            endpoint=request.target.split("?", 1)[0],
            request_bytes=len(request.body),
            labels={
                name.lower()[len(_LABEL_PREFIX) :]: value
                for name, value in request.headers
                if name.lower().startswith(_LABEL_PREFIX)
            },
        )
        if request.body:
            try:
                payload = json.loads(request.body)
            except ValueError:
                payload = None
            if isinstance(payload, dict):
                record.update(describe_request(payload, watch))
        return record

    def _close_record(
        self, record: dict, request: _Request, kept: list[bytes] | None
    ) -> None:
        if kept is not None and self._bodies_dir is not None:
            with contextlib.suppress(OSError):  # a full disk must not lose the record
                self._bodies_dir.mkdir(parents=True, exist_ok=True)
                stem = self._bodies_dir / f"{record['seq']:05d}"
                stem.with_suffix(".request").write_bytes(request.body)
                stem.with_suffix(".response").write_bytes(b"".join(kept))
        with self._idle:
            self._calls.append(record)
            self._in_flight -= 1
            self._idle.notify_all()
