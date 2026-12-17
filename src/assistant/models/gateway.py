"""The model gateway: the one door to the model server.

Every request the application makes to the model server goes through this module —
generation (streamed or not; with tools, a `format` schema, thinking, logprobs),
embeddings, the model list, warm-up and release. Nothing else under `src/assistant/`
knows the server's address or its API paths (tests/test_gateway.py scans for that).

Why one door:

* The server runs ONE copy of a model, with one slot, and restarts it whenever a request
  asks for a different load-time setting. Two such settings exist on this server
  version: the window (`num_ctx`) and `shift`. Both are decided here, once, and a caller
  cannot pass either. (Callers each choosing their own window cost 216 restarts in three
  days, 10-18 s apiece.)
* A prompt larger than the window used to lose its oldest turns silently. Every
  generation request now says `truncate: false`, so the server refuses it and the caller
  gets `ContextOverflow`; `shift: false` makes a reply that reaches the end of the window
  stop with `length` (recorded as `cut_off`) instead of sliding the window.
* Every call leaves one record: who asked and why, how long it queued, loaded, read and
  wrote, when the first token arrived, how full the window was, how it stopped. Records
  never hold prompt or reply text.
* A small in-process gate lets one generation per model run at a time (the server's
  single slot) and serves waiting foreground calls before background ones. A running
  stream can be cancelled from another thread, including while the model is still
  silently reading the prompt. A foreground call that finds a background call holding
  the gate stops it and takes the slot once it is torn down: the background call's
  caller gets `Preempted` and does its work later.

Transport failures are raised as the `httpx` errors the rest of the app already catches;
`ContextOverflow` is deliberately NOT one, so it can never be mistaken for a busy model.

While the models are put away (`put_away`: a video is being made and needs the memory),
every call that would load a model fails at once with `Away`, never waiting on a clock.
"""

import atexit
import contextlib
import json
import logging
import os
import re
import socket
import ssl
import threading
import time
import uuid
from collections import deque
from collections.abc import Callable, Collection, Iterator
from dataclasses import asdict, dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Literal

import httpx

from assistant import machine, volatile
from assistant.trace import lines

log = logging.getLogger(__name__)
log.addFilter(volatile.public_record)

Lane = Literal["foreground", "background"]
# foreground: someone is waiting on this call. background: nobody is. Also the order in
# which the gate serves waiting calls.
LANES: tuple[Lane, ...] = ("foreground", "background")


# ============================ settings: the one place ============================

SERVER_URL_ENV = "ASSISTANT_MODEL_SERVER_URL"
DEFAULT_SERVER_URL = "http://localhost:11434"
LOOPBACK_SERVER_URL = "http://127.0.0.1:11434"

# The chat models (`machine.Chat`): the local model that answers unless Settings picks
# another (`default_model`, see primary_model()), and what is known of each model the
# person knows (`model_facts`): its label, its window, its sampling and how it returns a
# fixed shape. The code's own, until an entry point that reads the machine file hands
# the gateway the file's merged into them (`use_chat`), once, at its start.
_chat = machine.Chat()

# The server-side window ALLOCATION (`num_ctx`): one value per model, sent on every
# generation request: the model's own window in the chat models, else this one. This
# is how much the server reserves, not how much conversation the app packs, which is
# smaller.
DEFAULT_WINDOW = 16384

# How long the server keeps a model in memory after a generation request. Scripts, evals
# and tests use the finite default, so a finished process never pins memory for good;
# an entry point that stays up calls keep_loaded().
KEEP_ALIVE_DEFAULT = "30m"
KEEP_ALIVE_FOREVER = -1
_keep_alive: int | str = KEEP_ALIVE_DEFAULT

# Sent on every generation request (see the module docstring). `shift` is also a
# load-time setting on this server, so one value for everybody is what avoids restarts.
_NEVER_TRIM = {"truncate": False, "shift": False}

# What a caller may choose per request: sampling and length. Anything else is a
# load-time setting this module owns, or something we have never sent.
_CALLER_OPTIONS = frozenset(
    {
        "temperature",
        "top_p",
        "top_k",
        "min_p",
        "typical_p",
        "repeat_penalty",
        "repeat_last_n",
        "presence_penalty",
        "frequency_penalty",
        "seed",
        "stop",
        "num_predict",
    }
)

_primary_model = _chat.default


def server_url() -> str:
    """The model server's address, read from the environment at CALL time (a measuring
    harness points it at a recording proxy after the app is imported)."""
    return (os.environ.get(SERVER_URL_ENV) or DEFAULT_SERVER_URL).rstrip("/")


def primary_model() -> str:
    """Which local model answers. Read it when you make the call — never keep a copy:
    a copy taken at import is how the Settings selector once changed nothing."""
    return _primary_model


def set_primary_model(model: str) -> None:
    """Change which local model answers, effective from the next call."""
    global _primary_model
    _primary_model = model.strip()


def use_chat(chat: machine.Chat) -> None:
    """Use the chat models `chat` names (the machine file's) from now on: the default
    model and what is known of each model. Called once, at an entry point's start."""
    global _chat
    _chat = chat


def default_model() -> str:
    """The model that answers unless Settings picks another."""
    return _chat.default


def model_facts(model: str) -> machine.Model:
    """What is known of `model`, looked up by its exact name: its entry in the chat
    models, else the values every model shares (`machine.Model`). Nothing matches a
    piece of a name: a model's other tags are other models."""
    known = _chat.models.get(model)
    return machine.Model() if known is None else known


def window_for(model: str) -> int:
    """The window allocated for `model` on every generation request: its own when the
    chat models give it one, else `DEFAULT_WINDOW`."""
    window = model_facts(model).window
    return DEFAULT_WINDOW if window is None else window


# ================================== errors ==================================


class ContextOverflow(Exception):
    """The prompt does not fit the model's window. Raised instead of letting the server
    drop the oldest turns without a word. Curing it (clearing, summarising) is the
    caller's job; the gateway only refuses to hide it."""

    def __init__(self, model: str, prompt_tokens: int | None, window: int) -> None:
        self.model = model
        self.prompt_tokens = prompt_tokens
        self.window = window
        size = "the prompt" if prompt_tokens is None else f"{prompt_tokens} tokens"
        super().__init__(f"{size} will not fit the {window}-token window of {model}")


class ModelServerError(httpx.HTTPError):
    """The server failed in a way that is not an HTTP status: an error in the middle of
    a stream, or a stream that ended before its final chunk. An `httpx.HTTPError`, so
    the app's existing "the model didn't respond" paths handle it."""


class Away(httpx.HTTPError):
    """The models are put away (`put_away`): a generation (also one waiting at the
    gate), a warm-up or an embedding asked for meanwhile is refused at once. An
    `httpx.HTTPError`, so the app's existing "the model didn't respond" paths handle
    it."""

    def __init__(self) -> None:
        super().__init__("the models are put away while a video is made")


class Preempted(Exception):
    """A background call gave the model to a person: a foreground call came while it
    held the gate, and it was stopped (its record says `stop_reason` "preempted"). It
    has no result: what it wrote before it was stopped is never handed on.

    Not an `httpx.HTTPError`, so no "the model didn't respond" path takes it for a
    failure; not a `ValueError`, so no retry of a malformed answer spends an attempt on
    it. The caller leaves its work as if it had not started, for a later run."""

    def __init__(self, purpose: str) -> None:
        self.purpose = purpose
        super().__init__(f"the {purpose} call gave the model to a person's call")


# ============================== per-call records ==============================


@dataclass
class CallRecord:
    """What one call to the model server cost and how it ended. No prompt or reply text
    is ever stored here (privacy, and size)."""

    id: str
    ts: str  # when the call started, local time with offset (matches the server's log)
    purpose: str
    lane: str
    turn_id: str | None
    model: str | None
    think: bool | str | None = None
    window: int | None = None
    prompt_tokens: int | None = None  # the whole prompt, as the server counted it
    cached_tokens: int | None = None  # ...of which the server reused without re-reading
    output_tokens: int | None = None
    # the server's done_reason, or "cancelled" / "preempted" / "error"
    stop_reason: str | None = None
    queue_ms: int = 0  # waiting for this process's lane gate
    load_ms: int | None = None  # server: loading the model
    read_ms: int | None = None  # server: reading the prompt (prompt-eval duration)
    write_ms: int | None = None  # server: writing the reply (eval duration)
    # Client clock, from the moment the request is sent: to the first chunk carrying
    # thinking, content or a tool call; and to the first visible text.
    first_token_ms: int | None = None
    first_content_ms: int | None = None
    total_ms: int = 0  # client: the whole call, queue included
    window_fill: float | None = None  # prompt_tokens / window
    cut_off: bool = False  # stop_reason is "length"
    error: str | None = None  # exception type name; never its message


CALL_LOG_DIR = Path("data/traces/model_calls")
_log_lock = threading.Lock()


def log_call(record: dict) -> None:
    """The default listener: append the record as one JSON line to today's file."""
    path = CALL_LOG_DIR / f"{date.today()}.jsonl"
    with _log_lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record) + "\n")


def erase_calls(turn_ids: Collection[str]) -> None:
    """Take the records of the calls made for the turns `turn_ids` out of every daily
    file of the log, as their chat is deleted. A record of no turn stays: it carries
    nothing of a chat. Raises OSError when a file can not be rewritten."""
    with _log_lock:
        for path in sorted(CALL_LOG_DIR.glob("????-??-??.jsonl")):
            lines.drop(path, lambda record: record.get("turn_id") in turn_ids)


_listeners: list[Callable[[dict], None]] = [log_call]


def add_listener(listener: Callable[[dict], None]) -> None:
    """Call `listener(record)` after every call, with the record as a plain dict."""
    if listener not in _listeners:
        _listeners.append(listener)


def remove_listener(listener: Callable[[dict], None]) -> None:
    with contextlib.suppress(ValueError):
        _listeners.remove(listener)


def _emit(record: CallRecord) -> dict:
    """Hand the finished record to every listener. Best-effort by contract: a listener
    that fails (a full disk, a bug) is logged and never fails the call it describes."""
    data = asdict(record)
    if volatile.current.get() is not None:
        return data
    for listener in tuple(_listeners):
        try:
            listener(dict(data))
        except Exception:  # measuring a call must never break it
            log.warning("model-call listener %r failed", listener, exc_info=True)
    return data


# ================================= transport =================================

_transport: httpx.BaseTransport | None = None
_tls: ssl.SSLContext | None = None


def use_transport(transport: httpx.BaseTransport | None) -> None:
    """Send every request through `transport` instead of the network — tests pass an
    `httpx.MockTransport`, so they need no model server. None restores real HTTP."""
    global _transport
    _transport = transport


def _client() -> httpx.Client:
    """A client for ONE request. Each request therefore opens its own connection, which
    costs nothing on localhost and buys two things: opening it is the moment httpx tells
    us the socket (see _Call._on_trace), and a call can always be stopped by closing
    what it alone owns."""
    global _tls
    if _transport is not None:
        return httpx.Client(transport=_transport)
    if _tls is None:
        _tls = httpx.create_ssl_context()  # nearly all a client costs; build it once
    return httpx.Client(verify=_tls)


_PURPOSE = re.compile(r"[a-z][a-z0-9_]*")


def _labels(
    call_id: str, purpose: str, lane: str, turn_id: str | None
) -> dict[str, str]:
    """The headers that say who is asking and why. The model server ignores them; a wire
    tap between the app and the server reads them."""
    if not _PURPOSE.fullmatch(purpose):
        raise ValueError(f"purpose must be a short snake_case word, got {purpose!r}")
    if lane not in LANES:
        raise ValueError(f"lane must be one of {LANES}, got {lane!r}")
    headers = {
        "X-Assistant-Purpose": purpose,
        "X-Assistant-Lane": lane,
        "X-Assistant-Call": call_id,  # this call's record id, to join tap and record
    }
    if turn_id:
        headers["X-Assistant-Turn"] = turn_id
    return headers


def _options(model: str, options: dict | None) -> dict:
    """The caller's sampling options plus the one window for `model`."""
    chosen = dict(options or {})
    if "num_ctx" in chosen:
        raise TypeError(
            "num_ctx is not a caller's choice: the gateway sends one window per model "
            "(gateway.window_for), because a second value restarts the model"
        )
    unknown = sorted(set(chosen) - _CALLER_OPTIONS)
    if unknown:
        raise TypeError(f"options a caller cannot set through the gateway: {unknown}")
    return {**chosen, "num_ctx": window_for(model)}


def _common(
    model: str, options: dict | None = None, *, keep_alive: int | str | None = None
) -> dict:
    """The fields every request about a generation model shares — a generation call, a
    warm-up and an unload alike. `num_ctx` and `shift` decide how the server LOADS the
    model, so one request that says something different (a warm-up, say) would load a
    configuration the very next request has to restart."""
    return {
        "model": model,
        "options": _options(model, options),
        "keep_alive": _keep_alive if keep_alive is None else keep_alive,
        **_NEVER_TRIM,
    }


def _said(response: httpx.Response) -> str:
    """The server's own words for a failed request (its JSON `error` field if any)."""
    text = response.read().decode("utf-8", "replace")
    try:
        return str(json.loads(text).get("error", text))
    except (ValueError, AttributeError):
        return text


def _status_error(response: httpx.Response, said: str) -> httpx.HTTPStatusError:
    return httpx.HTTPStatusError(
        f"the model server answered {response.status_code}: {said[:300]}",
        request=response.request,
        response=response,
    )


# The server's refusal of a prompt that does not fit. Seen on this version as
# `"type":"exceed_context_size_error"` and "request (N tokens) exceeds the available
# context size (M tokens)"; the pattern also covers the other engines' wordings.
_OVERFLOW = re.compile(
    r"exceed\w*[ _](?:the |maximum |available )*context[ _](?:size|length|window)",
    re.IGNORECASE,
)
_OVERFLOW_TOKENS = re.compile(r"n_prompt_tokens\W+(\d+)")


def _ms(seconds: float) -> int:
    return round(seconds * 1000)


def _ns_to_ms(nanoseconds: int | None) -> int | None:
    return None if nanoseconds is None else round(nanoseconds / 1e6)


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


# ================================= the lane gate =================================


class _Gate:
    """This process's queue for one model: one generation at a time (the server has one
    slot per model), waiting foreground calls before waiting background ones, first come
    first served within a lane. A foreground call that finds a background call holding
    it stops that call (`_Call.preempt`) and holds it as soon as the call is torn down,
    without waiting for its reply; a foreground call is never stopped for another one,
    and the background calls waiting stay in line. It is identified by the call that
    holds it, not by a thread, so a stream may be finished or abandoned on any
    thread."""

    def __init__(self) -> None:
        self._changed = threading.Condition()
        self._running: _Call | None = None
        self._waiting: dict[str, deque[_Call]] = {lane: deque() for lane in LANES}

    def _next(self) -> "_Call | None":
        for lane in LANES:
            if self._waiting[lane]:
                return self._waiting[lane][0]
        return None

    def enter(self, call: "_Call", timeout: float) -> bool:
        """Wait for `call`'s turn. True once it holds the gate; False if it was
        cancelled while waiting; `Away` at once while the models are put away, also
        when they are put away while it waits; `httpx.PoolTimeout` after `timeout`
        seconds. A foreground `call` stops a background call that holds the gate
        (`_Call.preempt`: once, however many foreground calls come), and then waits
        for its tear-down, not for its reply."""
        give_up = time.monotonic() + timeout
        line = self._waiting[call.lane]
        with self._changed:
            line.append(call)
            try:
                if _away:
                    raise Away()
                while self._running is not None or self._next() is not call:
                    if _away:
                        raise Away()
                    if call.cancelled:
                        return False
                    holder = self._running
                    if (
                        call.lane == "foreground"
                        and holder is not None
                        and holder.lane == "background"
                    ):
                        holder.preempt()  # nothing after its first stop
                    left = give_up - time.monotonic()
                    if left <= 0:
                        raise httpx.PoolTimeout(
                            f"waited {timeout:g}s for {call.model}: it is busy"
                        )
                    self._changed.wait(left)
                if call.cancelled:
                    return False
                self._running = call
                return True
            finally:
                line.remove(call)
                self._changed.notify_all()  # whoever is next may have changed

    def leave(self, call: "_Call") -> None:
        with self._changed:
            if self._running is call:
                self._running = None
                self._changed.notify_all()

    def nudge(self) -> None:
        """Make waiting calls look again (one of them was just cancelled)."""
        with self._changed:
            self._changed.notify_all()

    def waiting(self) -> dict[str, int]:
        with self._changed:
            return {lane: len(self._waiting[lane]) for lane in LANES}

    def busy(self) -> bool:
        """Whether a generation holds the gate."""
        with self._changed:
            return self._running is not None

    def wanted(self) -> bool:
        """Whether a foreground call holds the gate or waits for it."""
        with self._changed:
            return self._wanted()

    def _wanted(self) -> bool:
        holder = self._running
        return bool(self._waiting["foreground"]) or (
            holder is not None and holder.lane == "foreground"
        )

    def wait_unwanted(self, until: float, stop: threading.Event) -> bool:
        """Wait until no foreground call holds the gate or waits for it: True then;
        False once `stop` is set or the monotonic clock reaches `until`. Woken by every
        change of the gate, and at least every `_STOP_CHECK_SECONDS` to look at
        `stop`."""
        with self._changed:
            while self._wanted():
                left = until - time.monotonic()
                if stop.is_set() or left <= 0:
                    return False
                self._changed.wait(min(left, _STOP_CHECK_SECONDS))
            return not stop.is_set()


_gates: dict[str, _Gate] = {}
_gates_lock = threading.Lock()


def _gate_for(model: str) -> _Gate:
    with _gates_lock:
        return _gates.setdefault(model, _Gate())


def waiting(model: str | None = None) -> dict[str, int]:
    """How many generation calls are queued for `model`, per lane."""
    return _gate_for(model or primary_model()).waiting()


def wanted(model: str | None = None) -> bool:
    """Whether a person's call has `model` (default: the primary model as of now): a
    foreground generation holds its gate or waits for it. A background job asks this
    before it starts its next piece of work, so it does not start one only to be
    stopped by that call (`Preempted`)."""
    return _gate_for(model or primary_model()).wanted()


# How long a wait for the model (`wait_unwanted`) goes without looking at its stop
# event: nothing on the gate changes when the waiter's own process is shutting down.
_STOP_CHECK_SECONDS = 0.5


def wait_unwanted(
    until: float, stop: threading.Event, model: str | None = None
) -> bool:
    """Wait until no person's call has `model` (default: the primary model as of now;
    see `wanted`). True then; False once `stop` is set or the monotonic clock reaches
    `until`. For work a person asked for that gave the model to a person's call
    (`Preempted`) and is to be done as soon as the model is free."""
    return _gate_for(model or primary_model()).wait_unwanted(until, stop)


# ================================== generation ==================================

_THINK_TAGS = ("<think>", "</think>")
_LONGEST_PARTIAL = max(len(tag) for tag in _THINK_TAGS) - 1


class _TagStripper:
    """Remove stray `<think>` / `</think>` tags from streamed text. With thinking off
    this model leaks a bare `</think>` into roughly one reply in sixteen. Works across
    chunk boundaries by holding back only a tail that could still become a tag, and
    gives that tail back untouched if it does not."""

    def __init__(self) -> None:
        self._held = ""

    def feed(self, piece: str) -> str:
        text = self._held + piece
        while any(tag in text for tag in _THINK_TAGS):
            for tag in _THINK_TAGS:
                text = text.replace(tag, "")
        hold = 0
        for size in range(min(len(text), _LONGEST_PARTIAL), 0, -1):
            if any(tag.startswith(text[-size:]) for tag in _THINK_TAGS):
                hold = size
                break
        self._held = text[len(text) - hold :]
        return text[: len(text) - hold]

    def flush(self) -> str:
        held, self._held = self._held, ""
        return held


@dataclass(frozen=True)
class Chunk:
    """One piece of a streamed reply. `content` is visible text, already normalised."""

    content: str = ""
    thinking: str = ""
    tool_calls: list[dict] | None = None


@dataclass(frozen=True)
class ChatResult:
    """A finished (or cancelled) generation call. `message` is the assistant turn in the
    server's own shape — content, plus tool_calls only when there are some — so it can go
    straight back into a conversation. After a cancel it holds what was delivered; a
    call stopped for a person's call has none (`Preempted`)."""

    message: dict
    thinking: str
    stop_reason: str  # the server's done_reason, or "cancelled"
    cut_off: bool
    logprobs: list[dict]
    record: dict

    @property
    def content(self) -> str:
        return self.message["content"]


class _Call:
    """The live state of one generation call: what cancel() must reach from another
    thread, and what the result and record are built from. It holds no reference to the
    stream object or its generator, so an abandoned stream is freed (and its gate
    released) the moment the last reference to it goes."""

    def __init__(
        self,
        *,
        model: str,
        purpose: str,
        lane: str,
        turn_id: str | None,
        payload: dict,
        timeout: float,
        total_timeout: float | None,
    ) -> None:
        self.id = uuid.uuid4().hex[:12]
        self.model = model
        self.purpose = purpose
        self.lane = lane
        self.turn_id = turn_id
        self.payload = payload
        self.headers = _labels(self.id, purpose, lane, turn_id)
        self.timeout = timeout
        self.total_timeout = total_timeout
        self.cancelled = False
        self.preempted = False  # stopped for a foreground call (`preempt`)
        self.result: ChatResult | None = None
        self.record: dict | None = None
        self._lock = threading.Lock()
        self._over = False
        self._client: httpx.Client | None = None
        self._socket: socket.socket | None = None
        self._response: httpx.Response | None = None

    def cancel(self) -> None:
        """Stop this call from any thread. Shutting the socket down wakes a read that
        is blocked waiting for the model's first token (there is no chunk to check a
        flag on then) and tells the server to stop working on the request."""
        with self._lock:
            if self._over:
                return
            self.cancelled = True
            sock, response, client = self._socket, self._response, self._client
        _gate_for(self.model).nudge()  # if it is still queued, stop waiting
        self._tear_down(sock, response, client)

    def preempt(self) -> None:
        """Stop this call, which holds the gate, for a foreground call (`_Gate.enter`
        calls it): as `cancel`, but its caller gets `Preempted` instead of a result.
        Nothing when the call is over, or already stopped: one stop is all a call
        gets, so a call cancelled before stays cancelled."""
        with self._lock:
            if self._over or self.cancelled:
                return
            self.cancelled = self.preempted = True
            sock, response, client = self._socket, self._response, self._client
        self._tear_down(sock, response, client)

    @staticmethod
    def _tear_down(
        sock: socket.socket | None,
        response: httpx.Response | None,
        client: httpx.Client | None,
    ) -> None:
        """Wake the call's thread wherever its request is blocked, and tell the server
        to stop working on it."""
        if sock is not None:
            with contextlib.suppress(OSError):
                sock.shutdown(socket.SHUT_RDWR)
            return
        # No socket known: a transport that has none (tests), or httpx no longer tells
        # us (tests/test_gateway.py fails loudly if so). Close what this call owns.
        for owned in (response, client):
            if owned is not None:
                with contextlib.suppress(Exception):
                    owned.close()

    def _open(self) -> httpx.Client:
        client = _client()
        with self._lock:
            self._client = client
        return client

    def _on_trace(self, event: str, info: dict) -> None:
        """httpx's `trace` hook: remember the socket the moment the connection exists,
        which is long before the response does. It only observes: whatever it is handed,
        it must never break the request it is watching."""
        if not event.endswith(("connect_tcp.complete", "start_tls.complete")):
            return
        try:
            sock = info["return_value"].get_extra_info("socket")
        except Exception:  # noqa: BLE001 — unexpected shape: cancel() falls back
            return
        with self._lock:
            self._socket = sock
            cancelled = self.cancelled
        if cancelled and sock is not None:  # cancel() ran before there was a socket
            with contextlib.suppress(OSError):
                sock.shutdown(socket.SHUT_RDWR)

    def _attach(self, response: httpx.Response) -> bool:
        """Remember the response. False if the call was cancelled in the meantime."""
        with self._lock:
            self._response = response
            if self._socket is None:
                stream = response.extensions.get("network_stream")
                if stream is not None:
                    self._socket = stream.get_extra_info("socket")
            return not self.cancelled

    def _close(self) -> None:
        """The call is over: close what it owns. Closing an unfinished stream is what
        makes the server stop generating."""
        with self._lock:
            self._over = True
            response, client = self._response, self._client
            self._socket = self._response = self._client = None
        for owned in (response, client):
            if owned is not None:
                with contextlib.suppress(Exception):
                    owned.close()


def _generate(call: _Call) -> Iterator[Chunk]:
    """The body of every generation call: wait for the lane gate, stream the reply, and
    — however it ends — close the connection, release the gate and leave a record. A
    call stopped for a foreground call (`_Call.preempt`) before its reply was complete
    then raises `Preempted`; one whose reply was complete when it was stopped returns
    it whole."""
    gate = _gate_for(call.model)
    began = time.perf_counter()
    record = CallRecord(
        id=call.id,
        ts=_now(),
        purpose=call.purpose,
        lane=call.lane,
        turn_id=call.turn_id,
        model=call.model,
        think=call.payload["think"],
        window=call.payload["options"]["num_ctx"],
    )
    strip = _TagStripper()
    content: list[str] = []
    thinking: list[str] = []
    tool_calls: list[dict] = []
    logprobs: list[dict] = []
    final: dict = {}
    error: BaseException | None = None
    entered = preempted = False
    try:
        try:
            entered = gate.enter(call, call.timeout)
        finally:  # the wait is recorded even when it ends in a timeout
            record.queue_ms = _ms(time.perf_counter() - began)
        # Stopped between taking the gate and sending: nothing is sent. (Stopped while
        # sending, before there is a socket: `_on_trace` shuts it as it is made.)
        if entered and not call.cancelled:
            sent = time.perf_counter()
            _loaded.add(call.model)
            client = call._open()
            request = client.build_request(
                "POST",
                f"{server_url()}/api/chat",
                json=call.payload,
                headers=call.headers,
                timeout=call.timeout,
                extensions={"trace": call._on_trace},
            )
            response = client.send(request, stream=True)
            lines = response.iter_lines() if call._attach(response) else iter(())
            if response.status_code != 200:
                said = _said(response)
                if _OVERFLOW.search(said):
                    found = _OVERFLOW_TOKENS.search(said)
                    record.prompt_tokens = int(found.group(1)) if found else None
                    raise ContextOverflow(
                        call.model, record.prompt_tokens, record.window
                    )
                raise _status_error(response, said)
            for line in lines:
                if not line:
                    continue
                try:
                    data = json.loads(line)
                except ValueError as exc:
                    raise ModelServerError(
                        "the model server sent a line that is not JSON"
                    ) from exc
                if "error" in data:
                    raise ModelServerError(
                        f"the model server failed mid-reply: {str(data['error'])[:300]}"
                    )
                message = data.get("message") or {}
                thought = message.get("thinking") or ""
                raw = message.get("content") or ""
                calls = message.get("tool_calls") or None
                if (thought or raw or calls) and record.first_token_ms is None:
                    record.first_token_ms = _ms(time.perf_counter() - sent)
                visible = strip.feed(raw) if raw else ""
                if visible and record.first_content_ms is None:
                    record.first_content_ms = _ms(time.perf_counter() - sent)
                logprobs.extend(data.get("logprobs") or [])
                if visible or thought or calls:
                    content.append(visible)
                    thinking.append(thought)
                    tool_calls.extend(calls or [])
                    yield Chunk(visible, thought, calls)
                if data.get("done"):
                    final = data
                    break
                if call.cancelled:
                    break
                if (
                    call.total_timeout is not None
                    and time.perf_counter() - sent > call.total_timeout
                ):
                    raise httpx.ReadTimeout(
                        f"no complete reply within {call.total_timeout:g}s"
                    )
            if final:
                tail = strip.flush()  # held back as a possible tag; it was just text
                if tail:
                    if record.first_content_ms is None:
                        record.first_content_ms = _ms(time.perf_counter() - sent)
                    content.append(tail)
                    yield Chunk(tail)
            elif not call.cancelled:
                raise ModelServerError(
                    "the model server closed the stream before finishing the reply"
                )
    except GeneratorExit:  # the consumer walked away: an abandoned call, not an error
        raise
    except BaseException as exc:
        # Once cancelled, whatever the torn-down connection raises IS the cancel.
        if not (call.cancelled and isinstance(exc, Exception)):
            error = exc
            raise
    finally:
        call._close()  # an unfinished stream closed here: the server stops generating
        if entered:
            gate.leave(call)
        # A reply that was complete when the stop came is the reply: it is kept.
        preempted = error is None and not final and call.preempted
        if error is not None:
            record.stop_reason, record.error = "error", type(error).__name__
        elif final:
            record.stop_reason = final.get("done_reason") or "stop"
        elif preempted:
            record.stop_reason = "preempted"
        else:
            record.stop_reason = "cancelled"
        if final:
            record.prompt_tokens = final.get("prompt_eval_count")
            record.cached_tokens = final.get("prompt_eval_cached_count")
            record.output_tokens = final.get("eval_count")
            record.load_ms = _ns_to_ms(final.get("load_duration"))
            record.read_ms = _ns_to_ms(final.get("prompt_eval_duration"))
            record.write_ms = _ns_to_ms(final.get("eval_duration"))
        if record.prompt_tokens is not None and record.window:
            record.window_fill = round(record.prompt_tokens / record.window, 4)
        record.cut_off = record.stop_reason == "length"
        record.total_ms = _ms(time.perf_counter() - began)
        call.record = _emit(record)
        if error is None and not preempted:
            reply: dict = {"role": "assistant", "content": "".join(content)}
            if tool_calls:
                reply["tool_calls"] = tool_calls
            call.result = ChatResult(
                message=reply,
                thinking="".join(thinking),
                stop_reason=record.stop_reason,
                cut_off=record.cut_off,
                logprobs=logprobs,
                record=call.record,
            )
    # Reached only when the call ended without raising: a stop is swallowed above.
    if preempted:
        raise Preempted(call.purpose)


class ChatStream:
    """One streaming generation call. Nothing is sent until the first `next()`.

    Iterate it for `Chunk`s. When iteration ends, `result` holds the outcome — after a
    `cancel()` too: the text delivered so far, with stop reason "cancelled". If the call
    raised, `result` stays None and `record` still says what happened; so it is for a
    background call stopped for a person's call, which raises `Preempted`.

    `cancel()` may be called from any thread. `close()` — or simply dropping the stream
    unfinished — abandons the call: the connection is closed, so the server stops
    generating, and the gate is released. Call `close()` only from the consuming thread.
    """

    def __init__(self, call: _Call) -> None:
        self._call = call
        self._chunks = _generate(call)

    def __iter__(self) -> "ChatStream":
        return self

    def __next__(self) -> Chunk:
        return next(self._chunks)

    def cancel(self) -> None:
        self._call.cancel()

    def close(self) -> None:
        self._chunks.close()

    @property
    def result(self) -> ChatResult | None:
        return self._call.result

    @property
    def record(self) -> dict | None:
        return self._call.record


def _start(
    messages: list[dict],
    *,
    purpose: str,
    model: str | None,
    lane: str,
    turn_id: str | None,
    tools: list[dict] | None,
    think: bool | str,
    options: dict | None,
    format_schema: dict | None,
    logprobs: bool,
    top_logprobs: int | None,
    timeout: float,
    total_timeout: float | None,
) -> ChatStream:
    model = model or primary_model()
    payload: dict = {
        **_common(model, options),
        "messages": messages,
        "think": think,
        "stream": True,
    }
    if tools is not None:
        payload["tools"] = tools
    if format_schema is not None:
        payload["format"] = format_schema
    if logprobs:
        payload["logprobs"] = True
        if top_logprobs is not None:
            payload["top_logprobs"] = top_logprobs
    return ChatStream(
        _Call(
            model=model,
            purpose=purpose,
            lane=lane,
            turn_id=turn_id,
            payload=payload,
            timeout=timeout,
            total_timeout=total_timeout,
        )
    )


def stream_chat(
    messages: list[dict],
    *,
    purpose: str,
    model: str | None = None,
    lane: Lane = "foreground",
    turn_id: str | None = None,
    tools: list[dict] | None = None,
    think: bool | str = False,
    options: dict | None = None,
    format_schema: dict | None = None,
    logprobs: bool = False,
    top_logprobs: int | None = None,
    timeout: float = 120.0,
) -> ChatStream:
    """Start a streamed generation call; see `ChatStream`.

    `purpose` says why the call is made (a short snake_case word: "agent_step",
    "summary", ...). `model` defaults to the primary model as of now. `options` are
    sampling options only. `timeout` bounds the wait for the gate, and then each silence
    — the wait for the next piece — rather than the whole reply."""
    return _start(
        messages,
        purpose=purpose,
        model=model,
        lane=lane,
        turn_id=turn_id,
        tools=tools,
        think=think,
        options=options,
        format_schema=format_schema,
        logprobs=logprobs,
        top_logprobs=top_logprobs,
        timeout=timeout,
        total_timeout=None,
    )


def chat(
    messages: list[dict],
    *,
    purpose: str,
    model: str | None = None,
    lane: Lane = "foreground",
    turn_id: str | None = None,
    tools: list[dict] | None = None,
    think: bool | str = False,
    options: dict | None = None,
    format_schema: dict | None = None,
    logprobs: bool = False,
    top_logprobs: int | None = None,
    timeout: float = 120.0,
) -> ChatResult:
    """One generation call, returned whole. Same arguments as `stream_chat`, except that
    `timeout` also bounds the whole reply once the request is sent.

    On the wire this is the same streamed request, read to the end here: one code path,
    and a first-token time for every call, including the one-token classifiers."""
    stream = _start(
        messages,
        purpose=purpose,
        model=model,
        lane=lane,
        turn_id=turn_id,
        tools=tools,
        think=think,
        options=options,
        format_schema=format_schema,
        logprobs=logprobs,
        top_logprobs=top_logprobs,
        timeout=timeout,
        total_timeout=timeout,
    )
    for _ in stream:
        pass
    return stream.result


# ===================== everything that is not generation =====================


def _request(
    method: str,
    path: str,
    body: dict | None,
    *,
    purpose: str,
    lane: str,
    model: str | None,
    turn_id: str | None = None,
    timeout: float,
) -> dict:
    """One plain request/response exchange — an embedding, the model list, a load or an
    unload. Not gated: none of these occupies the generation slot. Leaves a record."""
    record = CallRecord(
        id=uuid.uuid4().hex[:12],
        ts=_now(),
        purpose=purpose,
        lane=lane,
        turn_id=turn_id,
        model=model,
    )
    headers = _labels(record.id, purpose, lane, turn_id)
    began = time.perf_counter()
    try:
        with _client() as client:
            response = client.request(
                method,
                f"{server_url()}{path}",
                json=body,
                headers=headers,
                timeout=timeout,
            )
            if response.status_code != 200:
                raise _status_error(response, _said(response))
            data = response.json()
        record.stop_reason = data.get("done_reason")
        record.prompt_tokens = data.get("prompt_eval_count")
        record.load_ms = _ns_to_ms(data.get("load_duration"))
        return data
    except BaseException as exc:
        record.stop_reason, record.error = "error", type(exc).__name__
        raise
    finally:
        record.total_ms = _ms(time.perf_counter() - began)
        _emit(record)


def embed(
    inputs: list[str],
    *,
    model: str,
    purpose: str,
    lane: Lane = "foreground",
    turn_id: str | None = None,
    timeout: float = 120.0,
) -> list[list[float]]:
    """One vector per input. The embedding model is a different model with its own slot,
    so these never queue behind generation. They follow the server's own defaults for
    how long the embedding model stays loaded and for over-long inputs. `Away` while
    the models are put away."""
    if _away:
        raise Away()
    data = _request(
        "POST",
        "/api/embed",
        {"model": model, "input": inputs},
        purpose=purpose,
        lane=lane,
        model=model,
        turn_id=turn_id,
        timeout=timeout,
    )
    return data["embeddings"]


def list_models(*, purpose: str, timeout: float = 5.0) -> list[str]:
    """The names of the models the server has."""
    data = _request(
        "GET",
        "/api/tags",
        None,
        purpose=purpose,
        lane="foreground",
        model=None,
        timeout=timeout,
    )
    return [m["name"] for m in data.get("models", [])]


def label(name: str) -> str:
    """The name a person reads for the model `name`; the name itself stays the model's
    key everywhere else (the switch, the saved setting, traces and logs). A model the
    chat models give a label is named by it. Any other is named from what follows the
    last ``/``, cut at the first ``:``, with ``-`` and ``_`` as spaces, a space between
    a leading run of letters and the digit that follows it, and its first letter
    capitalised: ``qwen3.5:9b-q4_K_M`` reads ``Qwen 3.5``. The rest stays as
    written."""
    known = model_facts(name).label
    if known is not None:
        return known
    words = name.rsplit("/", 1)[-1].split(":", 1)[0]
    words = re.sub(r"[-_]", " ", words)
    words = re.sub(r"^([A-Za-z]+)(?=\d)", r"\1 ", words)
    return words[:1].upper() + words[1:]


# The server's capabilities that say what a model takes besides text, and the kind of
# attachment each one takes, in the order `takes` lists them.
TAKES = {"vision": "image", "audio": "audio"}


def _takes(capabilities: list[str]) -> list[str]:
    """The kinds of attachment a model with `capabilities` takes, in `TAKES` order."""
    return [kind for capability, kind in TAKES.items() if capability in capabilities]


def takes(model: str, *, purpose: str, timeout: float = 5.0) -> list[str]:
    """The kinds of attachment `model` takes (``"image"``, ``"audio"``), from the
    server's own capabilities for it (`TAKES`): one `/api/show` request."""
    shown = _request(
        "POST",
        "/api/show",
        {"model": model},
        purpose=purpose,
        lane="foreground",
        model=model,
        timeout=timeout,
    )
    return _takes(shown.get("capabilities") or [])


def describe_models(*, purpose: str, timeout: float = 5.0) -> list[dict]:
    """The models the server has that write text (their capabilities include
    `completion`: an embedding model does not), in the server's order, each as
    ``{"name", "label", "size_bytes", "parameters", "tools", "takes"}``: the name a
    person reads for it (`label`), its size on disk, its parameter count as the server
    writes it ("4.4B"), whether it can call tools, and the kinds of attachment it takes
    (`_takes`). One request
    for the list, then one per model whose entry in it does not carry its capabilities
    (the list does from Ollama 0.40). A name the list holds twice (one model on each of
    the server's engines) is described once, from its first entry: a request names a
    model by its name alone."""
    data = _request(
        "GET",
        "/api/tags",
        None,
        purpose=purpose,
        lane="foreground",
        model=None,
        timeout=timeout,
    )
    described = []
    seen = set()
    for listed in data.get("models", []):
        name = listed["name"]
        if name in seen:
            continue
        seen.add(name)
        shown = listed
        if "capabilities" not in listed:
            shown = _request(
                "POST",
                "/api/show",
                {"model": name},
                purpose=purpose,
                lane="foreground",
                model=name,
                timeout=timeout,
            )
        if (
            os.environ.get("ASSISTANT_OFFLINE") == "1"
            or os.environ.get("ASSISTANT_LOCAL_MODELS_ONLY") == "1"
        ) and any(
            item.get("remote_model") or item.get("remote_host")
            for item in (listed, shown)
        ):
            continue
        capabilities = shown.get("capabilities") or []
        if "completion" not in capabilities:
            continue
        details = shown.get("details") or listed.get("details") or {}
        described.append(
            {
                "name": name,
                "label": label(name),
                "size_bytes": listed.get("size"),
                "parameters": details.get("parameter_size") or None,
                "tools": "tools" in capabilities,
                "takes": _takes(capabilities),
            }
        )
    return described


# ====================== kept loaded, warmed, released ======================

_loaded: set[str] = set()  # models this process has asked the server to load
_warming = 0  # warm-ups under way (`warm`), guarded by `_gates_lock`


def warm(model: str | None = None, *, timeout: float = 120.0) -> None:
    """Load `model` (default: the primary model) into memory now, with exactly the
    load-time settings every later call sends, so the first real call pays no load and
    triggers no restart. An empty conversation makes the server load and return. The
    model counts as loaded by this process from the request on, and again once the
    load is done: a `release_model` sent while the load was under way does not keep the
    server from finishing it. `Away` while the models are put away."""
    global _warming
    model = model or primary_model()
    with _gates_lock:
        if _away:
            raise Away()
        _loaded.add(model)
        _warming += 1
    try:
        _request(
            "POST",
            "/api/chat",
            {**_common(model), "messages": [], "stream": False},
            purpose="warm",
            lane="background",
            model=model,
            timeout=timeout,
        )
    finally:
        with _gates_lock:
            _warming -= 1
    _loaded.add(model)


def release_model(model: str, *, timeout: float = 10.0) -> None:
    """Ask the server to unload `model` (`keep_alive: 0`) when this process loaded it;
    a model this process never loaded is left as it is (another program may use it).
    Never raises: a failure is logged."""
    try:
        _loaded.remove(model)
    except KeyError:
        return
    try:
        _request(
            "POST",
            "/api/chat",
            {**_common(model, keep_alive=0), "messages": [], "stream": False},
            purpose="release",
            lane="background",
            model=model,
            timeout=timeout,
        )
    except (httpx.HTTPError, ValueError) as exc:
        log.warning("could not release %s: %s", model, exc)


def release(*, timeout: float = 10.0) -> None:
    """Ask the server to unload every model this process loaded (`release_model`).
    Never raises: it runs at exit, where there is nobody left to tell."""
    while _loaded:
        release_model(next(iter(_loaded)), timeout=timeout)


def _warm_quietly() -> None:
    try:
        warm()
    except (httpx.HTTPError, ValueError) as exc:
        log.warning("model warm-up failed (the first reply will pay the load): %s", exc)


def keep_loaded() -> threading.Thread:
    """For an entry point that stays up (the GUI, the CLI chat). Three things:

    * from now on every generation request asks the server to keep the model in memory
      (`keep_alive: -1`), instead of letting it unload after an idle spell;
    * the primary model is warmed right away, on a background thread, so start-up is not
      held up (the thread is returned for callers that want to wait for it);
    * on a clean exit the models this process loaded are released.

    A process killed without a clean exit leaves the model loaded until the next app
    exit or a manual unload — the price of `-1`."""
    global _keep_alive
    _keep_alive = KEEP_ALIVE_FOREVER
    atexit.register(release)
    thread = threading.Thread(target=_warm_quietly, name="model-warm", daemon=True)
    thread.start()
    return thread


# ================================ put away ================================

_away = False  # the models are put away (`put_away`); set under `_gates_lock`


def put_away() -> None:
    """Put the models away, for a video that needs the memory: from now on a generation
    (also one already waiting at the gate), a warm-up and an embedding fail at once with
    `Away`. What is under way already finishes (`settled` says when); then `release`
    unloads the models. Until `bring_back`."""
    global _away
    with _gates_lock:
        _away = True
        gates = list(_gates.values())
    for gate in gates:
        gate.nudge()  # a call waiting at the gate is refused now


def settled() -> bool:
    """Whether no generation holds a gate and no warm-up is under way: once the models
    are put away, nothing will load them again from here."""
    with _gates_lock:
        if _warming:
            return False
        gates = list(_gates.values())
    return not any(gate.busy() for gate in gates)


def bring_back() -> None:
    """End `put_away`: model calls are made again. Nothing is loaded here."""
    global _away
    with _gates_lock:
        _away = False


def away() -> bool:
    """Whether the models are put away (`put_away`)."""
    return _away
