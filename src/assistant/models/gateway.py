"""The model gateway: the one door to the model Splash answers with.

Every request the application makes to a model goes through this module — generation
(streamed or not; with tools, a `format_schema`, thinking) and embeddings, and starting,
stopping and putting away the model servers (`server.py`, which runs them; `wire.py`
speaks their language; `kept.py` knows what each place has read). Nothing else
under `src/assistant/` knows an address or a path of theirs (tests/test_gateway.py scans
for that).

Why one door:

* There is one model and it holds two conversations at a time (`PLACES`): the chat, and
  whatever small job of Splash's own runs beside it. A job never pushes the chat out, so
  the chat goes on without being read again. A caller says which it is (`place`).
* What every chat begins with is read once and kept in a file, which is loaded when the
  chat's place holds something else (`kept.py`); so are the instructions of a small job
  that names them (`kept`). `read` has the chat's place read a request ahead of the
  message that will need it.
* A prompt larger than the window is refused by the server and the caller gets
  `ContextOverflow`; a reply that reaches the end of the window stops with `length`
  (recorded as `cut_off`). Nothing is trimmed without a word.
* Every call leaves one record: who asked and why, how long it queued, loaded, read and
  wrote, when the first token arrived, how full the window was, how it stopped. Records
  never hold prompt or reply text.
* A small in-process gate lets one generation run at a time (both places share one chip)
  and serves the calls that wait in the order of their lanes (`LANES`). One pair shares
  it: the notes of a message go on while the person's next words are read ahead. A
  running stream can be cancelled from another thread, including while the model is
  still silently reading the prompt. A call that finds one of a later lane holding the
  gate stops it and takes the slot once it is torn down: the caller of the one stopped
  gets `Preempted` and does its work later. So Splash's own work makes way as soon as a
  person begins to speak and their chat is read ahead (`read`), not only when they are
  done. The server finishes the `server.BATCH` tokens it is reading before it turns to
  the next request: 8 seconds. So a call on the lane ``background`` has a long request
  read in parts first (`kept.PART`).

Transport failures are raised as the `httpx` errors the rest of the app already catches;
`ContextOverflow` is deliberately NOT one, so it can never be mistaken for a busy model.

While the models are put away (`put_away`: a video is being made and needs the memory),
every call that would load a model fails at once with `Away`, never waiting on a clock.
"""

import contextlib
import json
import logging
import math
import os
import re
import socket
import ssl
import threading
import time
import uuid
from collections import deque
from collections.abc import Callable, Collection, Generator, Iterator
from dataclasses import asdict, dataclass, replace
from datetime import date, datetime
from pathlib import Path
from typing import Literal

import httpx

from assistant import volatile
from assistant.trace import lines

from . import kept as files
from . import server, wire
from .wire import Chunk, ModelServerError

log = logging.getLogger(__name__)
log.addFilter(volatile.public_record)

Lane = Literal["foreground", "ahead", "alongside", "background"]
# foreground: someone is waiting on this call. ahead: a person's chat is read before
# their next message comes (`read`). alongside: a small job about what was just said, in
# the side place, that goes on while they speak. background: nobody is waiting, a job of
# Splash's own. The gate serves the calls that wait in this order, and a call stops one
# of a later lane that holds it, but for `ahead` and `alongside`: they run side by side.
LANES: tuple[Lane, ...] = ("foreground", "ahead", "alongside", "background")
_PERSONS: tuple[Lane, ...] = ("foreground", "ahead")  # the lanes of a person's calls


def _side_by_side(one: str, other: str) -> bool:
    """Whether calls of these two lanes run at the same time. Reading a few words holds
    up neither, and a talk has no pause long enough for a job that waits for one."""
    return {one, other} == {"ahead", "alongside"}


def _stops(one: str, other: str) -> bool:
    """Whether a call of the lane `one` stops a running call of the lane `other`."""
    return LANES.index(one) < LANES.index(other) and not _side_by_side(one, other)


# ============================ settings: the one place ============================

# Set, it is the address of a server somebody else runs: a measuring harness puts its
# recorder between Splash and the model. Splash then starts none of its own.
SERVER_URL_ENV = "ASSISTANT_MODEL_SERVER_URL"
_OWN = "http://splash"  # a name only: the server is reached by its socket file

# The conversation a generation call belongs to: "chat", the person's, or "side", a job
# of Splash's own. The server keeps one of each at a time.
Place = Literal["chat", "side"]
PLACES: tuple[Place, ...] = ("chat", "side")
READ_AHEAD = "read_ahead"  # the purpose of a call that reads for a chat (`read`)

# What a caller may choose per request: sampling, how likely single words are
# (``logit_bias``: pairs of a text and what is added to its odds), and length.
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
        "logit_bias",
        "num_predict",
    }
)


WINDOW = server.WINDOW  # the tokens one conversation holds, prompt and reply together


def primary_model() -> str:
    """The name of the model that answers, as records and traces carry it."""
    return server.MODEL


def model_label() -> str:
    """The name of the model that answers, as a person reads it."""
    return server.LABEL


def model_files() -> list[Path]:
    """The files of the built-in models."""
    return [*server.chat.model_files(), *server.embeddings.model_files()]


def takes() -> tuple[str, ...]:
    """The kinds of attachment the model takes (``"image"``, ``"audio"``)."""
    return server.TAKES


# What each place holds, and the files of what a chat begins with.
_files = files.Files()
_places: dict[Place, files.Place] = {
    place: files.Place(number, _files) for number, place in enumerate(PLACES)
}


def server_url() -> str:
    """The model server's address, read from the environment at CALL time."""
    return (os.environ.get(SERVER_URL_ENV) or _OWN).rstrip("/")


# ================================== errors ==================================

NotRunning = server.NotRunning  # the model server can not run; `reason` says why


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


class Away(httpx.HTTPError):
    """The models are put away (`put_away`): a generation (also one waiting at the
    gate), a warm-up or an embedding asked for meanwhile is refused at once. An
    `httpx.HTTPError`, so the app's existing "the model didn't respond" paths handle
    it."""

    def __init__(self) -> None:
        super().__init__("the models are put away while a video is made")


class Preempted(Exception):
    """A call gave the model to a person: one of an earlier lane (`LANES`) came while it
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
    # "stop" / "length" from the server, or "cancelled" / "preempted" / "error"
    stop_reason: str | None = None
    queue_ms: int = 0  # waiting for this process's lane gate
    load_ms: int | None = None  # starting the server, when it did not run
    # Before the request was sent, in the chat's place (`kept.py`): how many of its
    # messages were loaded from a file, and how long everything done there took, from
    # the open connection to the sending of the request.
    loaded_messages: int = 0
    prepare_ms: int = 0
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


def erase_calls(turn_ids: Collection[str], since: date | None = None) -> None:
    """Take the records of the calls made for the turns `turn_ids` out of every daily
    file of the log (with `since`, the day they began, of the files from then on), as
    their chat is deleted or their message taken back. A record of no turn stays: it
    carries nothing of a chat. Raises OSError when a file can not be rewritten."""
    with _log_lock:
        for path in sorted(CALL_LOG_DIR.glob("????-??-??.jsonl")):
            if since is None or path.stem >= since.isoformat():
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


def _client(
    which: Callable[[], server.Server] = lambda: server.chat,
    given_up: Callable[[], bool] = lambda: False,
) -> httpx.Client:
    """A client for ONE call to the server `which`, which is started when it does not
    run (`server.NotRunning` when it can not, or once the caller has `given_up`). Each
    request opens its own connection, which costs nothing on this Mac and buys two
    things: opening it is the moment httpx tells us the socket (see _Call._on_trace),
    and a call can always be stopped by closing what it alone owns."""
    global _tls
    if _transport is not None:
        return httpx.Client(transport=_transport)
    if os.environ.get(SERVER_URL_ENV):
        if _tls is None:
            _tls = httpx.create_ssl_context()  # nearly all a client costs: built once
        return httpx.Client(verify=_tls)
    return httpx.Client(transport=server.transport(which().address(given_up=given_up)))


def _run() -> object:
    """What tells this run of the chat's server from the one before and the one after
    it: None when it does not run."""
    if _transport is not None:
        return _transport
    if os.environ.get(SERVER_URL_ENV):
        return server_url()
    return server.chat.socket()


def _folder() -> Path | None:
    """Where the chat's server keeps files of what it has read; None when that is not
    known, as with a server somebody else runs."""
    return None if os.environ.get(SERVER_URL_ENV) else server.chat.reading


def _mark() -> str | None:
    """What stands for a picture in a text the chat's server is sent to read; None when
    that is not known, as with a server somebody else runs."""
    return None if os.environ.get(SERVER_URL_ENV) else server.chat.mark()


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


def _checked(options: dict | None) -> dict:
    """The caller's sampling options, refused when one is not a caller's to choose."""
    chosen = dict(options or {})
    if unknown := sorted(set(chosen) - _CALLER_OPTIONS):
        raise TypeError(f"options a caller cannot set through the gateway: {unknown}")
    return chosen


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


# The server's refusal of a prompt that does not fit: `"type":"exceed_context_size_error"`
# and "request (N tokens) exceeds the available context size (M tokens)".
_OVERFLOW = re.compile(
    r"exceed\w*[ _](?:the |maximum |available )*context[ _](?:size|length|window)",
    re.IGNORECASE,
)
_OVERFLOW_TOKENS = re.compile(r"n_prompt_tokens\W+(\d+)")


def _ms(seconds: float) -> int:
    return round(seconds * 1000)


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


# ================================= the lane gate =================================


class _Gate:
    """This process's queue for the model: one generation at a time, those waiting in
    the order of their lanes (`LANES`), first come first served within a lane; only a
    reading ahead and a call alongside it hold it together (`_side_by_side`). A call
    that finds one of a later lane holding it stops that call (`_Call.preempt`) and
    holds it as soon as the call is torn down, without waiting for its reply; a call is
    never stopped for another one of its own lane, and those waiting stay in line. It is
    identified by the calls that hold it, not by a thread, so a stream may be finished
    or abandoned on any thread."""

    def __init__(self) -> None:
        self._changed = threading.Condition()
        self._holding: list[_Call] = []
        self._waiting: dict[str, deque[_Call]] = {lane: deque() for lane in LANES}
        # When a call of each lane last left, by the monotonic clock.
        self._left: dict[str, float] = dict.fromkeys(LANES, -math.inf)

    def _next(self) -> "_Call | None":
        for lane in LANES:
            if self._waiting[lane]:
                return self._waiting[lane][0]
        return None

    def _may_hold(self, call: "_Call") -> bool:
        return self._next() is call and all(
            _side_by_side(call.lane, held.lane) for held in self._holding
        )

    def enter(self, call: "_Call", timeout: float) -> bool:
        """Wait for `call`'s turn. True once it holds the gate; False if it was
        cancelled while waiting; `Away` at once while the models are put away, also
        when they are put away while it waits; `httpx.PoolTimeout` after `timeout`
        seconds. `call` stops those of a later lane that hold the gate
        (`_Call.preempt`: once, however many calls come), and then waits for their
        tear-down, not for their reply."""
        give_up = time.monotonic() + timeout
        line = self._waiting[call.lane]
        with self._changed:
            line.append(call)
            try:
                if _away:
                    raise Away()
                while not self._may_hold(call):
                    if _away:
                        raise Away()
                    if call.cancelled:
                        return False
                    for held in self._holding:
                        if _stops(call.lane, held.lane):
                            held.preempt()  # nothing after its first stop
                    left = give_up - time.monotonic()
                    if left <= 0:
                        raise httpx.PoolTimeout(
                            f"waited {timeout:g}s for the model: it is busy"
                        )
                    self._changed.wait(left)
                if call.cancelled:
                    return False
                self._holding.append(call)
                return True
            finally:
                line.remove(call)
                self._changed.notify_all()  # whoever is next may have changed

    def leave(self, call: "_Call") -> None:
        with self._changed:
            if call in self._holding:
                self._holding.remove(call)
                self._left[call.lane] = time.monotonic()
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
            return bool(self._holding)

    def wanted(self) -> bool:
        """Whether a person's call holds the gate or waits for it."""
        with self._changed:
            return self._wanted(_PERSONS)

    def _wanted(self, lanes: Collection[str]) -> bool:
        return any(held.lane in lanes for held in self._holding) or any(
            self._waiting[lane] for lane in lanes
        )

    def wait_unwanted(self, until: float, stop: threading.Event, lane: str) -> bool:
        """Wait until no person's call that stops one of `lane` has held the gate or
        waited for it for `_QUIET_SECONDS`: True then; False once `stop` is set or the
        monotonic clock reaches `until`. Woken by every change of the gate, and at
        least every `_STOP_CHECK_SECONDS` to look at `stop`."""
        stopping = [one for one in _PERSONS if _stops(one, lane)]
        with self._changed:
            while not stop.is_set():
                now = time.monotonic()
                left = max(self._left[one] for one in stopping)
                quiet_at = (now if self._wanted(stopping) else left) + _QUIET_SECONDS
                if now >= quiet_at:
                    return True
                if now >= until:
                    return False
                self._changed.wait(
                    min(quiet_at - now, until - now, _STOP_CHECK_SECONDS)
                )
            return False


_gate = _Gate()


def waiting() -> dict[str, int]:
    """How many generation calls are queued for the model, per lane."""
    return _gate.waiting()


def wanted() -> bool:
    """Whether the model is a person's now: a foreground generation, or a reading of
    their chat ahead of their message, holds the gate or waits for it. A background job
    asks this before it starts its next piece of work, so it does not start one only to
    be stopped by that call (`Preempted`)."""
    return _gate.wanted()


# How long a wait for the model (`wait_unwanted`) goes without looking at its stop
# event: nothing on the gate changes when the waiter's own process is shutting down.
_STOP_CHECK_SECONDS = 0.5
# How long no person's call has the model before such a wait ends. While somebody speaks
# their words are read a few at a time, and in between the model is free for a moment: a
# call begun there would hold up the next words.
_QUIET_SECONDS = 3.0


def wait_unwanted(
    until: float, stop: threading.Event, *, lane: Lane = "background"
) -> bool:
    """Wait until no person's call that stops one of `lane` has had the model for
    `_QUIET_SECONDS` (see `wanted`). True then; False once `stop` is set or the
    monotonic clock reaches `until`. For work a person waits for that gave the model to
    a person's call (`Preempted`) and is to be done as soon as the model is free."""
    return _gate.wait_unwanted(until, stop, lane)


# ================================== generation ==================================

# httpx's words for a connection just made: over the socket file, or to an address.
_CONNECTED = (
    "connect_unix_socket.complete",
    "connect_tcp.complete",
    "start_tls.complete",
)
_THINK_TAGS = ("<think>", "</think>")
_LONGEST_PARTIAL = max(len(tag) for tag in _THINK_TAGS) - 1


class _TagStripper:
    """Remove stray `<think>` / `</think>` tags from streamed text. With thinking off a
    model may still leak a bare `</think>` into a reply (one did in one of sixteen).
    Works across chunk boundaries by holding back only a tail that could still become a
    tag, and gives that tail back untouched if it does not."""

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
class ChatResult:
    """A finished (or cancelled) generation call. `message` is the assistant turn —
    content, plus tool_calls only when there are some — so it can go straight back into
    a conversation. After a cancel it holds what was delivered; a call stopped for a
    person's call has none (`Preempted`)."""

    message: dict
    thinking: str
    stop_reason: str  # "stop", "length" or "cancelled"
    cut_off: bool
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
        think: bool | str,
        body: dict,
        timeout: float,
        total_timeout: float | None,
        place: Place = "side",
        kept: Collection[int] = (),
        thread_id: str | None = None,
        only_reads: bool = False,
    ) -> None:
        self.id = uuid.uuid4().hex[:12]
        self.model = model
        self.purpose = purpose
        self.lane = lane
        self.turn_id = turn_id
        self.think = think
        self.body = body
        self.headers = _labels(self.id, purpose, lane, turn_id)
        self.timeout = timeout
        self.total_timeout = total_timeout
        self.place = place
        self.kept = kept
        self.thread_id = thread_id
        self.only_reads = only_reads  # `read`: no reply is written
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
        _gate.nudge()  # if it is still queued, stop waiting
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
        client = _client(given_up=lambda: self.cancelled)
        with self._lock:
            self._client = client
        return client

    def _on_trace(self, event: str, info: dict) -> None:
        """httpx's `trace` hook: remember the socket the moment the connection exists,
        which is long before the response does. It only observes: whatever it is handed,
        it must never break the request it is watching."""
        if not event.endswith(_CONNECTED):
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


class _Stopped(Exception):
    """The call was stopped between two of its requests."""


class _Line:
    """The way to the server a call has (`kept.Line`): each request goes over the client
    the call alone owns, on a connection of its own, so a stop reaches all of them."""

    def __init__(self, call: _Call, client: httpx.Client) -> None:
        self._call = call
        self._client = client
        self.mark = _mark()

    @contextlib.contextmanager
    def sent(self, path: str, body: dict) -> Generator[httpx.Response]:
        """The answer to one request, once its status is there. Raises for any status
        but 200, and `_Stopped` when the call was stopped before."""
        if self._call.cancelled:
            raise _Stopped
        request = self._client.build_request(
            "POST",
            server_url() + path,
            json=body,
            headers={**self._call.headers, "Connection": "close"},
            timeout=self._call.timeout,
            extensions={"trace": self._call._on_trace},
        )
        response = self._client.send(request, stream=True)
        try:
            if not self._call._attach(response):
                raise _Stopped
            if response.status_code != 200:
                raise _status_error(response, _said(response))
            yield response
        finally:
            response.close()

    def ask(self, path: str, body: dict) -> dict:
        with self.sent(path, body) as response:
            response.read()
            return response.json()

    def read(self, prompt: str | dict, begun: Callable[[], None]) -> wire.End:
        place = PLACES.index(self._call.place)
        with self.sent(wire.READ, wire.reading(prompt, place)) as response:
            begun()
            return wire.read_to_end(response.iter_lines())


def _bring(
    call: _Call, client: httpx.Client, run: object, record: CallRecord
) -> files.Brought:
    """Bring the call's place to where its request goes on (`kept.Place.bring`), and say
    in the record what that took."""
    began = time.perf_counter()
    # A chat's beginning, whichever place reads it, or a job's own instructions.
    chats = call.place == "chat" or call.purpose == READ_AHEAD
    done = _places[call.place].bring(
        _Line(call, client),
        run=run,
        body=call.body,
        kept=call.kept,
        folder=_folder(),
        shared=server.chat.shared,
        job="" if chats else f"{call.purpose}-",
        made_of=server.chat.made_of() if call.kept else "",
        stopped=lambda: call.cancelled,
        part=files.PART if call.lane == "background" else None,
        thread_id=call.thread_id,
    )
    record.loaded_messages = done.loaded
    record.prepare_ms = _ms(time.perf_counter() - began)
    return done


def _read_on(
    call: _Call, client: httpx.Client, run: object, done: files.Brought
) -> wire.End:
    """The rest of a `read`: the messages the place has not read yet. Its end counts
    what was read for the call as a whole."""
    reading, place = files.Reading.of(call.body), _places[call.place]
    if not place.holds(run, reading):
        number = len(reading.messages)
        line = _Line(call, client)
        place.read_on(line, run, call.body, number, call.thread_id, done)
    known = None if done.tokens is None else done.tokens - done.read
    return wire.End("stop", done.tokens, known, 0, done.read_ms, 0)


def _generate(call: _Call) -> Iterator[Chunk]:
    """The body of every generation call: wait for the lane gate, stream the reply, and
    — however it ends — close the connection, release the gate and leave a record. A
    call stopped for a foreground call (`_Call.preempt`) before its reply was complete
    then raises `Preempted`; one whose reply was complete when it was stopped returns
    it whole."""
    began = time.perf_counter()
    record = CallRecord(
        id=call.id,
        ts=_now(),
        purpose=call.purpose,
        lane=call.lane,
        turn_id=call.turn_id,
        model=call.model,
        think=call.think,
        window=WINDOW,
    )
    strip = _TagStripper()
    content: list[str] = []
    thinking: list[str] = []
    tool_calls: list[dict] = []
    final: wire.End | None = None
    error: BaseException | None = None
    entered = preempted = False
    try:
        try:
            entered = _gate.enter(call, call.timeout)
        finally:  # the wait is recorded even when it ends in a timeout
            record.queue_ms = _ms(time.perf_counter() - began)
        # Stopped between taking the gate and sending: nothing is sent. (Stopped while
        # sending, before there is a socket: `_on_trace` shuts it as it is made.)
        if entered and not call.cancelled:
            asked = time.perf_counter()
            client = call._open()
            # the server's start, when it had to
            record.load_ms = _ms(time.perf_counter() - asked)
            run, place = _run(), _places[call.place]
            reading = files.Reading.of(call.body, asks=not call.only_reads)
            done = _bring(call, client, run, record)
            if call.only_reads:
                final = _read_on(call, client, run, done)
        if entered and not call.cancelled and final is None:
            place.sent(run, reading, call.thread_id)
            sent = time.perf_counter()
            request = client.build_request(
                "POST",
                server_url() + wire.CHAT,
                json=call.body,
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
            place.begun(reading, call.thread_id)
            for piece in wire.read(lines):
                if isinstance(piece, wire.End):
                    final = piece
                    place.read(piece.new)
                    # Thinking is no part of the reply the chat goes on with.
                    if piece.stop_reason == "stop" and not any(thinking):
                        place.replied()
                    break
                wrote = piece.content or piece.thinking or piece.calling
                if wrote and record.first_token_ms is None:
                    place.read()
                    record.first_token_ms = _ms(time.perf_counter() - sent)
                visible = strip.feed(piece.content) if piece.content else ""
                if visible and record.first_content_ms is None:
                    record.first_content_ms = _ms(time.perf_counter() - sent)
                calls = piece.calling or piece.arguments or piece.tool_calls
                if visible or piece.thinking or calls:
                    content.append(visible)
                    thinking.append(piece.thinking)
                    tool_calls.extend(piece.tool_calls or [])
                    yield replace(piece, content=visible)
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
            _gate.leave(call)
        # A reply that was complete when the stop came is the reply: it is kept.
        preempted = error is None and not final and call.preempted
        if error is not None:
            record.stop_reason, record.error = "error", type(error).__name__
        elif final:
            record.stop_reason = final.stop_reason
        elif preempted:
            record.stop_reason = "preempted"
        else:
            record.stop_reason = "cancelled"
        if final:
            record.prompt_tokens = final.prompt_tokens
            record.cached_tokens = final.cached_tokens
            record.output_tokens = final.output_tokens
            record.read_ms = final.read_ms
            record.write_ms = final.write_ms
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
    place: Place,
    lane: str,
    turn_id: str | None,
    tools: list[dict] | None,
    think: bool | str,
    options: dict | None,
    format_schema: dict | None,
    timeout: float,
    total_timeout: float | None,
    kept: Collection[int] = (),
    thread_id: str | None = None,
    only_reads: bool = False,
) -> ChatStream:
    if lane == "alongside" and place != "side":
        raise ValueError("a call alongside a person's words has the side place")
    body = wire.request(
        messages,
        tools=tools,
        think=think,
        options=_checked(options),
        schema=format_schema,
        place=PLACES.index(place),
    )
    return ChatStream(
        _Call(
            model=primary_model(),
            purpose=purpose,
            lane=lane,
            turn_id=turn_id,
            think=think,
            body=body,
            timeout=timeout,
            total_timeout=total_timeout,
            place=place,
            kept=kept,
            thread_id=thread_id,
            only_reads=only_reads,
        )
    )


def stream_chat(
    messages: list[dict],
    *,
    purpose: str,
    place: Place = "side",
    lane: Lane = "foreground",
    turn_id: str | None = None,
    tools: list[dict] | None = None,
    think: bool | str = False,
    options: dict | None = None,
    format_schema: dict | None = None,
    timeout: float = 120.0,
    kept: Collection[int] = (),
    thread_id: str | None = None,
) -> ChatStream:
    """Start a streamed generation call; see `ChatStream`.

    `purpose` says why the call is made (a short snake_case word: "agent_step",
    "summary", ...), and `place` which conversation it belongs to: "chat" only for the
    person's chat, so that no job of Splash's own pushes it out of the server's memory.
    `options` are sampling options only. `timeout` bounds the wait for the gate, and
    then each silence — the wait for the next piece — rather than the whole reply.

    `kept` names the beginnings of the request that are the same in every chat, or every
    time the job is done, by their number of messages: they are loaded from a file when
    the place holds something else, and put in one when there is none (`kept.py`).
    `thread_id` is the chat the messages are of (`has_read`)."""
    return _start(
        messages,
        purpose=purpose,
        place=place,
        lane=lane,
        turn_id=turn_id,
        tools=tools,
        think=think,
        options=options,
        format_schema=format_schema,
        timeout=timeout,
        total_timeout=None,
        kept=kept,
        thread_id=thread_id,
    )


def read(
    messages: list[dict],
    tools: list[dict] | None,
    *,
    think: bool | str,
    kept: Collection[int],
    thread_id: str | None = None,
    aside: bool = False,
    timeout: float = 120.0,
) -> ChatStream:
    """Have the chat's place read a request to the end of `messages`, ahead of the
    message that will go on from there. A last message of pictures with no text, or one
    marked ``"unfinished": True``, is read to the end of its last picture or word: the
    rest is still to come. Nothing is written: the stream has no `Chunk`, and its record
    says what was read. On a lane of its own (``ahead``): a job of Splash's own makes way
    for it, and a person's call stops it (`Preempted`); what was read up to there still
    serves.

    `aside`: it is read for its files alone (`kept`), in the side place, and the chat's
    goes on holding its chat. That is a job of Splash's own (the lane ``background``).
    `thread_id` and `timeout` as in `stream_chat`."""
    return _start(
        messages,
        purpose=READ_AHEAD,
        place="side" if aside else "chat",
        lane="background" if aside else "ahead",
        turn_id=None,
        tools=tools,
        think=think,
        options=None,
        format_schema=None,
        timeout=timeout,
        total_timeout=None,
        kept=kept,
        thread_id=thread_id,
        only_reads=True,
    )


def read_instructions(
    purpose: str, instructions: str, *, timeout: float = 120.0
) -> None:
    """Have the `instructions` every request of the job `purpose` begins with in the
    job's file (`kept`, a job that does not think), so that its first request does not
    wait for them, and nobody for it: they take up to eight seconds. Nothing when the
    file is there. A job of Splash's own (the lane ``background``), read in parts; one
    that gave the model to a person's call raises `Preempted`."""
    messages, folder = [{"role": "system", "content": instructions}], _folder()
    if folder is None:
        return
    name = _reading(messages, None, False).file(server.chat.made_of())
    if (folder / f"{purpose}-{name}").is_file():
        return
    for _ in _start(
        messages,
        purpose=purpose,
        place="side",
        lane="background",
        turn_id=None,
        tools=None,
        think=False,
        options=None,
        format_schema=None,
        timeout=timeout,
        total_timeout=None,
        kept=(1,),
        only_reads=True,
    ):
        pass


def _reading(
    messages: list[dict], tools: list[dict] | None, think: bool | str
) -> files.Reading:
    """What a request of these reads (a reading is of no place)."""
    body = wire.request(
        messages, tools=tools, think=think, options={}, schema=None, place=0
    )
    return files.Reading.of(body)


def holds(
    messages: list[dict],
    tools: list[dict] | None,
    *,
    think: bool | str,
    kept: Collection[int],
) -> bool:
    """Whether a `read` of these has nothing to do: the chat's place has read them all,
    and when they are one of the beginnings `kept`, its file is there. A reply at the
    end counts as read: the place wrote it. So does a chat the place has gone on from
    since, as long as it can go back to its end."""
    run, reading = _run(), _reading(messages, tools, think)
    if _places["chat"].holds(run, reading):
        folder = _folder()
        return (
            folder is None
            or len(messages) not in kept
            or (folder / reading.file(server.chat.made_of())).is_file()
        )
    if messages[-1]["role"] == "assistant" and _places["chat"].holds(
        run, reading.first(len(messages) - 1)
    ):
        return True
    whole = _places["chat"].reaches(run, reading) == len(messages)
    return whole and len(messages) not in kept


def has_read(thread_id: str) -> bool:
    """Whether words of the chat `thread_id` may still be in the chat's place."""
    return _places["chat"].has_words_of(_run(), thread_id)


def keep_only(
    messages: list[dict],
    tools: list[dict] | None,
    *,
    think: bool | str,
    kept: Collection[int],
) -> tuple[str, ...]:
    """The files of what every chat begins with are those of the beginnings `kept` of
    this request, and no other: the rest are deleted when this returns, and a reading
    under way keeps none. Nothing is sent. Returns the names of those that are not there
    yet."""
    folder = _folder()
    if folder is None:
        return ()
    whole, made_of = _reading(messages, tools, think), server.chat.made_of()
    names = [whole.first(number).file(made_of) for number in kept]
    return _files.only(folder, names)


def clear_side() -> None:
    """Have the side place forget what its jobs have read, as soon as the one that runs
    there has ended: a chat is gone, and its name, a summary of it or what was noted
    from it was written there. Nothing when the server does not run, or somebody else
    runs it. Raises what a request to it raises."""
    if _run() is None or _folder() is None:
        return
    _exchange(
        lambda: server.chat,
        wire.slot(PLACES.index("side"), "erase"),
        {},
        purpose="forget",
        lane="background",
        timeout=120.0,
    )
    _places["side"].emptied()


def forget_files() -> None:
    """Delete every file of what a chat begins with, and keep none that is being
    written: it could not be worked out (`keep_only`)."""
    if (folder := _folder()) is not None:
        _files.only(folder, ())


def chat(
    messages: list[dict],
    *,
    purpose: str,
    place: Place = "side",
    lane: Lane = "foreground",
    turn_id: str | None = None,
    tools: list[dict] | None = None,
    think: bool | str = False,
    options: dict | None = None,
    format_schema: dict | None = None,
    timeout: float = 120.0,
    kept: Collection[int] = (),
) -> ChatResult:
    """One generation call, returned whole. Same arguments as `stream_chat`, except that
    `timeout` also bounds the whole reply once the request is sent.

    On the wire this is the same streamed request, read to the end here: one code path,
    and a first-token time for every call."""
    stream = _start(
        messages,
        purpose=purpose,
        place=place,
        lane=lane,
        turn_id=turn_id,
        tools=tools,
        think=think,
        options=options,
        format_schema=format_schema,
        timeout=timeout,
        total_timeout=timeout,
        kept=kept,
    )
    for _ in stream:
        pass
    return stream.result


# ===================== everything that is not generation =====================


def _exchange(
    which: Callable[[], server.Server],
    path: str,
    body: dict | None,
    *,
    purpose: str,
    lane: str,
    turn_id: str | None = None,
    timeout: float,
) -> dict:
    """One plain request/response exchange with the server `which`: an embedding, or its
    start. Not gated: neither occupies the model. Leaves a record."""
    record = CallRecord(
        id=uuid.uuid4().hex[:12],
        ts=_now(),
        purpose=purpose,
        lane=lane,
        turn_id=turn_id,
        model=None,
    )
    headers = _labels(record.id, purpose, lane, turn_id)
    began = time.perf_counter()
    try:
        with _client(which) as client:
            record.load_ms = _ms(time.perf_counter() - began)
            response = client.request(
                "GET" if body is None else "POST",
                server_url() + path,
                json=body,
                headers=headers,
                timeout=timeout,
            )
            if response.status_code != 200:
                raise _status_error(response, _said(response))
            data = response.json()
        record.prompt_tokens = (data.get("usage") or {}).get("prompt_tokens")
        return data
    except BaseException as exc:
        record.stop_reason, record.error = "error", type(exc).__name__
        raise
    finally:
        record.total_ms = _ms(time.perf_counter() - began)
        _emit(record)


# The server's refusal of a text longer than the embedding model reads.
_TOO_LONG = re.compile(r"input \((\d+) tokens\) is too large")


def embed(
    inputs: list[str],
    *,
    purpose: str,
    lane: Lane = "foreground",
    turn_id: str | None = None,
    timeout: float = 120.0,
) -> list[list[float]]:
    """One vector per input, from the small embedding model. It has a server of its own,
    so these never queue behind generation. A text longer than the model reads
    (`server.EMBEDDING_TOKENS`) counts by its beginning. `Away` while the models are put
    away."""
    if _away:
        raise Away()
    texts = list(inputs)
    while True:
        try:
            data = _exchange(
                lambda: server.embeddings,
                wire.EMBEDDINGS,
                {"input": texts},
                purpose=purpose,
                lane=lane,
                turn_id=turn_id,
                timeout=timeout,
            )
        except httpx.HTTPStatusError as refused:
            found = _TOO_LONG.search(str(refused))
            if found is None:
                raise
            # The refusal gives the size of one text: the longest is cut to fit by it.
            # A little shorter each time, so it ends.
            fits = server.EMBEDDING_TOKENS / int(found.group(1)) * 0.95
            longest = max(range(len(texts)), key=lambda n: len(texts[n]))
            texts[longest] = texts[longest][
                : int(len(texts[longest]) * min(fits, 0.95))
            ]
            continue
        return [row["embedding"] for row in sorted(data["data"], key=_index)]


def _index(row: dict) -> int:
    return row["index"]


# ====================== started, kept, stopped ======================

_warming = 0  # starts under way (`warm`), guarded by `_away_lock`


def warm(*, timeout: float = server.START_SECONDS) -> None:
    """Start the models' servers now, so that neither the first search nor the first
    reply waits for one. Returns once the model that answers does. `Away` while the
    models are put away."""
    global _warming
    with _away_lock:
        if _away:
            raise Away()
        _warming += 1
    try:
        # The small one is there in a moment, and a message searches the memory before it
        # is answered. Splash can talk without it: its failure is the next search's.
        with contextlib.suppress(httpx.HTTPError):
            _start_now(lambda: server.embeddings, timeout)
        _start_now(lambda: server.chat, timeout)
    finally:
        with _away_lock:
            _warming -= 1


def _start_now(which: Callable[[], server.Server], timeout: float) -> None:
    _exchange(
        which, wire.HEALTH, None, purpose="warm", lane="background", timeout=timeout
    )


def release() -> None:
    """Stop the model servers this process runs: their memory is free when this returns.
    The next call starts what it needs again. They also end by themselves with this
    process, however it ends (`server.py`)."""
    server.chat.stop()
    server.embeddings.stop()


def _warm_quietly() -> None:
    try:
        warm()
    except (httpx.HTTPError, ValueError) as exc:
        log.warning("the model did not start (the first reply tries again): %s", exc)


def keep_loaded() -> threading.Thread:
    """For an entry point that stays up: start the model right away, on a background
    thread, so its own start is not held up. The thread is returned for callers that
    want to wait for it."""
    thread = threading.Thread(target=_warm_quietly, name="model-warm", daemon=True)
    thread.start()
    return thread


# ================================ put away ================================

_away = False  # the models are put away (`put_away`); set under `_away_lock`
_away_lock = threading.Lock()


def put_away() -> None:
    """Put the models away, for a video that needs the memory: from now on a generation
    (also one already waiting at the gate), a warm-up and an embedding fail at once with
    `Away`. What is under way already finishes (`settled` says when); then `release`
    stops their servers. Until `bring_back`."""
    global _away
    with _away_lock:
        _away = True
    _gate.nudge()  # a call waiting at the gate is refused now


def settled() -> bool:
    """Whether no generation holds the gate and no start is under way: once the models
    are put away, nothing will load them again from here."""
    with _away_lock:
        if _warming:
            return False
    return not _gate.busy()


def bring_back() -> None:
    """End `put_away`: model calls are made again. Nothing is loaded here."""
    global _away
    with _away_lock:
        _away = False


def away() -> bool:
    """Whether the models are put away (`put_away`)."""
    return _away


def answering() -> bool:
    """Whether the chat's server answers by now: false while it still starts. A server
    this process does not run is taken to answer. Asks nobody and starts nothing."""
    if _transport is not None or os.environ.get(SERVER_URL_ENV):
        return True
    return server.chat.answers()
