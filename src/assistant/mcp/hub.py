"""The connections to the outside servers (`Hub`), held on one thread of their own.

The toolkit is asynchronous and bound to one event loop; the turn loop is synchronous
and runs on many threads. So one thread (``mcp-door``) owns one event loop, and
everything of the toolkit runs there: a supervisor per server connects, checks that
each entry still fits the server's tool (`fit`), holds the connection, and connects
again after a failure with a growing wait. `Hub.call` hands one call to that thread
and waits for it with a deadline of its own: from any thread, it never raises and
never hangs, and every way it can fail is one plain sentence in a failed result.
`Hub.fetch` does the same and gives a shaper (`mcp.shapers`) the result's structured
content in place of the text the model reads. `Hub.granted` says what a server's kept
sign-in permits, so a shaper can refuse a change before it is sent. `Hub.reconnect`
lets a connection go and makes a new one at once, so a new sign-in (or a sign-out) is
taken up without a restart. A question a server asks during a call is declined
(`_answers`), but for one plain confirmation asked during a call made on the person's
own press, which is put to the person (`HandCall`).
"""

import asyncio
import concurrent.futures
import contextvars
import functools
import hashlib
import json
import logging
import os
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import AsyncExitStack, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from anyio import BrokenResourceError, ClosedResourceError
from mcp import (
    Client,
    InputRequiredRoundsExceededError,
    MCPError,
    StdioServerParameters,
    stdio_client,
)
from mcp_types import (
    CONNECTION_CLOSED,
    INTERNAL_ERROR,
    INVALID_REQUEST,
    REQUEST_TIMEOUT,
    ElicitResult,
)
from mcp_types.version import HANDSHAKE_PROTOCOL_VERSIONS
from pydantic import ValidationError

from assistant.mcp import keychain, signin
from assistant.mcp.entries import render
from assistant.mcp.keychain import KeychainProblem
from assistant.mcp.settings import Entry, Server
from assistant.mcp.signin import NeedsSignIn
from assistant.tools.tool import ToolResult

log = logging.getLogger(__name__)

RETRY_FIRST_SECONDS = 1.0  # the wait after the first failure
RETRY_MOST_SECONDS = 60.0  # the wait doubles up to this
STEADY_SECONDS = 60.0  # a connection ready this long starts the waits over
PING_SECONDS = 30.0  # how often a ready connection is pinged, where it can be
HANDOFF_SECONDS = 2.0  # the hub's margin over the toolkit's own deadline for a call
ANSWER_SECONDS = 120.0  # how long a relayed confirmation waits for the person
STOP_SECONDS = 5.0  # `Hub.stop` is done within this
CALLS_AT_ONCE = 4  # per server
PAGES_MOST = 100  # pages of a tool list read before the list is taken as endless
ERROR_MOST = 300  # characters of a server's error message given to the model
NO_REASON = "Server returned an error response"  # the toolkit's, for a bare HTTP error


@dataclass(frozen=True)
class EntryStatus:
    name: str
    on: bool
    reason: str | None  # why it is switched off
    changed_since_review: bool


@dataclass(frozen=True)
class ServerStatus:
    name: str
    state: str  # "starting", "ready" or "down"
    reason: str | None  # why it is down
    since: datetime
    entries: tuple[EntryStatus, ...]


class _Down(Exception):
    """A connection can not be used. Its message is the reason, in plain words."""


class _Live:
    """One server as its supervisor holds it. Changed on the hub's thread only; read
    from others under the hub's lock."""

    def __init__(self, server: Server) -> None:
        self.server = server
        self.state = "starting"
        self.reason: str | None = None
        self.since = datetime.now(UTC)
        self.entries = {
            e.name: EntryStatus(e.name, True, None, False)
            for e in server.definition.entries
        }
        self.client: Client | None = None
        self.settled = asyncio.Event()  # the latest connect ended, ready or down
        self.wake = asyncio.Event()  # the held connection is to be let go of
        self.again = asyncio.Event()  # connect again at once (`Hub.reconnect`)
        self.slots = asyncio.Semaphore(CALLS_AT_ONCE)
        # One `Hub.reconnect` takes all the slots at a time: two that each held some
        # would wait for each other.
        self.draining = asyncio.Lock()
        self.running = 0  # the calls running on the held connection (`Hub._call`)
        # The call made on the person's press running on the held connection, one at a
        # time (`Hub._call`): a question asked on that connection from a task that is
        # not the call's own is its question only while no other call runs there
        # (`_answers`).
        self.answering: HandCall | None = None


def fingerprint(tool: Any) -> str:
    """The sha256 of a server tool's name, description and input schema, as canonical
    JSON: what a person reviewed, so a change to it shows."""
    canonical = json.dumps(
        {
            "name": tool.name,
            "description": tool.description,
            "input_schema": tool.input_schema,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


def fit(entry: Entry, tool: Any | None) -> str | None:
    """Why `entry` does not fit the server's `tool` (None when the server has no such
    tool), or None when it fits: everything it sends is an argument of the tool, of the
    same type where both say one, and everything the tool requires is sent. The reason
    holds only names from the entry: a server's text does not reach the model."""
    if tool is None:
        return f"the server has no tool {entry.tool!r}"
    schema = tool.input_schema or {}
    theirs = schema.get("properties") or {}
    mine = entry.parameters.get("properties", {})
    for name in [*mine, *entry.constants]:
        if name not in theirs:
            return f"the server's {entry.tool!r} takes no argument {name!r}"
    for name, spec in mine.items():
        other = theirs[name]
        both = "type" in spec and isinstance(other, dict) and "type" in other
        if both and spec["type"] != other["type"]:
            return f"the argument {name!r} has another type on the server"
    sent = set(entry.parameters.get("required", ())) | set(entry.constants)
    for name in schema.get("required", ()):
        if name not in sent:
            log.warning(
                "%r: the server requires %r, which the entry %r may leave out",
                entry.tool,
                name,
                entry.name,
            )
            return "the server requires an argument this entry may leave out"
    return None


async def _read_tools(client: Client) -> list:
    """Every tool the server lists, page by page."""
    tools: list = []
    cursor: str | None = None
    for _ in range(PAGES_MOST):
        page = await client.list_tools(cursor=cursor)
        tools.extend(page.tools)
        cursor = page.next_cursor
        if cursor is None:
            return tools
    raise _Down(f"its tool list did not end after {PAGES_MOST} pages")


def _target(server: Server, stack: AsyncExitStack, log_dir: Path | None) -> Any:
    """What a `Client` connects to: a local server is started as a child process whose
    error output goes to its log (or nowhere); a remote one is its address, or, when it
    needs a sign-in, a transport that signs each request with the kept sign-in and
    never opens a browser."""
    if server.url is not None:
        if server.sign_in_scopes:
            auth = signin.provider(server, interactive=False)
            return signin.transport(server, auth, stack)
        return server.url
    if log_dir is None:
        errlog_path = Path(os.devnull)
    else:
        log_dir.mkdir(parents=True, exist_ok=True)
        errlog_path = log_dir / f"mcp-{server.name}.log"
    errlog = stack.enter_context(errlog_path.open("a"))
    params = StdioServerParameters(
        command=server.command,
        args=list(server.args),
        env=dict(server.env),
        cwd=server.cwd,
    )
    return stdio_client(params, errlog=errlog)


class HandCall:
    """A call made on the person's own press in the app, not by the model: one call of
    the entry `entry` on the server `server` (`by_hand`), `about` naming what it is for
    in the log ("draft 42"). A server may ask the client a question in the middle of a
    call (an elicitation of the protocol); for this call alone, one plain question is
    put to the person: a confirmation (`_confirmation`), or one choice among a few the
    server names (`_choice`; Gmail asks its send this way). Its words are put in
    `question`, the labels of a choice's options in `choices` first (None for a
    confirmation), and the call waits, at most `ANSWER_SECONDS`, for their answer in
    `answer`, set by whoever made the call: True for yes, the position of the option
    picked for a choice, False for no. Not answered by then, the question is declined
    and `answer` cancelled. `asked` once a question was put to the person;
    `unanswerable` when the server asked something else, or a second question (each
    declined).

    A call the model causes never carries one: the model acts on text written by
    others, so a yes it could reach would let that text answer a server's question in
    the person's name. Its questions are declined (`_answers`)."""

    def __init__(self, server: str, entry: str, about: str) -> None:
        self.server = server
        self.entry = entry
        self.about = about
        self.question: concurrent.futures.Future[str] = concurrent.futures.Future()
        self.choices: list[str] | None = None
        self.answer: concurrent.futures.Future[bool | int] = concurrent.futures.Future()
        self.asked = False
        self.unanswerable = False
        self.taken = False  # given to a call (`_claim`)
        self.session: Any = None  # that call's connection, while it runs


# The hand call the next call of the caller's thread may take (`by_hand`,
# `Hub._call_once`).
_HAND: contextvars.ContextVar[HandCall | None] = contextvars.ContextVar(
    "hand_call", default=None
)
# The hand call running in this task of the hub's thread (`Hub._call`). The toolkit
# asks a question in the call's own task, or one that carries its context: one the
# protocol of 2026-07-28 carries in the call's own answer, and one a server sends on
# the call's own stream. One sent on the connection's shared stream is asked from the
# connection's own task, which never sees it (`_Live.answering` finds that call).
_ANSWERING: contextvars.ContextVar[HandCall | None] = contextvars.ContextVar(
    "answering", default=None
)


@contextmanager
def by_hand(hand: HandCall) -> Iterator[None]:
    """For the block, in the caller's thread: the next call of `hand`'s entry on its
    server is made on the person's own press (`HandCall`). One plain confirmation that
    server asks during that call is put to the person (`_answers`); nothing else is,
    and nothing after the call. Only code the person's press runs opens one (today
    `mail_view._send`), never a tool of the model."""
    token = _HAND.set(hand)
    try:
        yield
    finally:
        _HAND.reset(token)


def _claim(server: Server, entry: Entry) -> HandCall | None:
    """The hand call the caller's thread holds for this call of `entry` on `server`,
    taken so that no other call has it; None when it holds none for it."""
    hand = _HAND.get()
    if (
        hand is None
        or hand.taken
        or hand.server != server.name
        or hand.entry != entry.name
    ):
        return None
    hand.taken = True
    return hand


CHOICES_MOST = 6  # options of a choice put to the person; more is not a plain question
LABEL_MOST = 80  # characters of an option's label


def _properties(params: Any) -> dict | None:
    """What a question's form asks for, by name; None when it is not a form of the
    protocol's plain shape."""
    if getattr(params, "mode", None) != "form":
        return None
    schema = params.requested_schema
    if not isinstance(schema, dict) or schema.get("type") != "object":
        return None
    properties = schema.get("properties") or {}
    if not isinstance(properties, dict):
        return None
    if not set(schema.get("required") or ()) <= set(properties):
        return None
    return properties


def _options(spec: dict) -> list[tuple[Any, str]] | None:
    """The options of a form's answer that is picked from a list, each as the value
    the server takes and the label it gives it: an `enum` (labelled by `enumNames`
    when it has one name per value), or a `oneOf` / `anyOf` of constants with titles.
    None when it is no such list."""
    values = spec.get("enum")
    if isinstance(values, list):
        names = spec.get("enumNames")
        if not isinstance(names, list) or len(names) != len(values):
            names = values
        pairs = list(zip(values, names, strict=True))
    else:
        listed = spec.get("oneOf") or spec.get("anyOf")
        if not isinstance(listed, list) or not all(
            isinstance(option, dict) and "const" in option for option in listed
        ):
            return None
        pairs = [
            (option["const"], option.get("title", option["const"])) for option in listed
        ]
    if not all(type(value) in (str, int, float) for value, _ in pairs):
        return None
    return [(value, " ".join(str(name).split())[:LABEL_MOST]) for value, name in pairs]


def _choice(params: Any) -> tuple[str, list[tuple[Any, str]]] | None:
    """One choice among a few: a form whose single answer is picked from two to
    `CHOICES_MOST` options the server names (`_options`), as the answer's name and its
    options. None for any other question."""
    properties = _properties(params)
    if properties is None or len(properties) != 1:
        return None
    [(name, spec)] = properties.items()
    if not isinstance(spec, dict):
        return None
    options = _options(spec)
    if options is None or not 2 <= len(options) <= CHOICES_MOST:
        return None
    return name, options


def _confirmation(params: Any) -> dict | None:
    """The answer yes to a plain confirmation: a form that asks for nothing (an object
    with no properties) is answered with nothing, one that asks for one yes or no (a
    single boolean) with yes. None for any other question."""
    properties = _properties(params)
    if properties is None:
        return None
    if not properties:
        return {}
    if len(properties) != 1:
        return None
    [(name, spec)] = properties.items()
    if not isinstance(spec, dict) or spec.get("type") != "boolean":
        return None
    return {name: True}


_TYPES = {"string", "number", "integer", "boolean", "object", "array", "null"}


def _shape(params: Any) -> str:
    """What a question asks for, in the log's words alone: its mode, how many answers
    its form asks for and the type of each ("form, 1 property: boolean"). Nothing the
    server wrote is copied: a mode or a type outside the protocol's names is "other"."""
    mode = getattr(params, "mode", None)
    mode = mode if mode in ("form", "url") else "other"
    schema = getattr(params, "requested_schema", None)
    properties = schema.get("properties") if isinstance(schema, dict) else None
    if not isinstance(properties, dict):
        return f"{mode}, no form"
    types = [
        spec.get("type") if isinstance(spec, dict) else None
        for spec in properties.values()
    ]
    said = ", ".join(
        (t if t in _TYPES else "other") + _choices(spec)
        for t, spec in zip(types, properties.values(), strict=True)
    )
    count = f"{len(types)} propert{'y' if len(types) == 1 else 'ies'}"
    return f"{mode}, {count}" + (f": {said}" if said else "")


def _choices(spec: Any) -> str:
    """How many values a form's answer is picked from, for the log (" of 2 choices"):
    their count alone, none of their words; nothing when it is not a choice."""
    if not isinstance(spec, dict):
        return ""
    for key in ("enum", "oneOf", "anyOf"):
        if isinstance(spec.get(key), list):
            return f" of {len(spec[key])} choices"
    return ""


async def _answers(live: _Live, context: Any, params: Any) -> ElicitResult:
    """The app's answer to a question a server asks on a connection of `live`:
    declined, but for one plain confirmation (`_confirmation`) asked on the connection
    of a call made on the person's press (`HandCall`), while it runs, the first of that
    call: that one is put to the person (`HandCall.question`) and answered as they
    answer it, or declined when they do not within `ANSWER_SECONDS`. The call is the
    one whose task asks the question (`_ANSWERING`); a question asked from a task of
    the connection's own is that of the hand call running on the connection
    (`_Live.answering`) while it is the only call running there, else it can not be
    told whose it is, and is declined. The app says it can be asked only because a
    server may give what the user already allowed (with `connections allow`) to no
    other client: Google holds mail back from one that can not be asked, whatever was
    allowed. Of a question the log says only its shape (`_shape`); its words go to the
    person alone. A question declined while no hand call runs on the connection (the
    model's calls ask too) is logged at debug level only."""
    hand = _ANSWERING.get()
    if hand is None and live.running == 1:
        hand = live.answering
    if hand is None or hand.session is None or context.session is not hand.session:
        near_a_hand_call = hand is not None or live.answering is not None
        log.log(
            logging.INFO if near_a_hand_call else logging.DEBUG,
            "%s: a question was declined: no call made on the person's press was "
            "found for it on its connection (calls running there: %d; %s)",
            live.server.name,
            live.running,
            _shape(params),
        )
        return ElicitResult(action="decline")
    content = _confirmation(params)
    choice = _choice(params) if content is None else None
    if hand.asked or (content is None and choice is None):
        hand.unanswerable = True
        log.warning(
            "%s: a question during the hand call for %s was declined: it is not one "
            "plain confirmation or choice (%s%s)",
            hand.server,
            hand.about,
            _shape(params),
            ", a second question" if hand.asked else "",
        )
        return ElicitResult(action="decline")
    hand.asked = True
    if choice is not None:
        hand.choices = [label for _, label in choice[1]]
    hand.question.set_result(str(params.message))
    try:
        said = await asyncio.wait_for(asyncio.wrap_future(hand.answer), ANSWER_SECONDS)
    except TimeoutError:
        # Cancelled here, so an answer that comes later is refused (`answer` is done);
        # one that came just now is taken.
        said = False if hand.answer.cancel() else hand.answer.result()
    if choice is None:
        answer = content if said is True else None
        taken = "accepted by the person"
    else:
        name, options = choice
        picked = type(said) is int and 0 <= said < len(options)
        answer = {name: options[said][0]} if picked else None
        taken = (
            f"answered by the person (option {said + 1} of {len(options)})"
            if picked
            else ""
        )
    if answer is None:
        late = hand.answer.cancelled()
        taken = (
            "not answered in time, and declined" if late else "declined by the person"
        )
    log.info("%s: the question for %s was %s", hand.server, hand.about, taken)
    if answer is None:
        return ElicitResult(action="decline")
    return ElicitResult(action="accept", content=answer)


def _leaf(exc: BaseException) -> BaseException:
    """The one exception inside groups of one."""
    while isinstance(exc, BaseExceptionGroup) and len(exc.exceptions) == 1:
        exc = exc.exceptions[0]
    return exc


def _reason(exc: BaseException, server: Server) -> str:
    """Why a connection failed, in plain words."""
    exc = _leaf(exc)
    if isinstance(exc, NeedsSignIn):
        # The first sign-in too, with no client kept yet: Settings asks for the client.
        return "needs sign-in: sign in under Connections in Settings"
    if isinstance(exc, _Down | KeychainProblem):
        return str(exc)
    if isinstance(exc, TimeoutError):
        return f"no answer within {server.connect_seconds:g} s"
    if isinstance(exc, FileNotFoundError) and server.command is not None:
        return f"the command {server.command!r} was not found"
    if isinstance(exc, OSError):
        return (
            f"it could not be started or reached ({exc.strerror or 'no reason given'})"
        )
    if isinstance(exc, MCPError):
        if exc.code == CONNECTION_CLOSED:
            return "the connection was closed"
        return f"it refused the connection (error {exc.code})"
    return f"the connection failed ({type(exc).__name__})"


def list_tools(server: Server) -> list:
    """Every tool `server` lists: connect once, read every page, close."""

    async def read() -> list:
        async with AsyncExitStack() as stack:
            async with asyncio.timeout(server.connect_seconds):
                client = await stack.enter_async_context(
                    Client(_target(server, stack, None))
                )
                return await _read_tools(client)

    return asyncio.run(read())


# How a failed call's result says what became of it: the server is not connected (the
# call was not sent), it may have been carried out (no answer came, or the answer was
# lost), or an answer with no reason, a failure of ours or an answer that breaks the
# tool's description, after which it is not known either.
NOT_CONNECTED = "is not connected right now"
MAY_HAVE_RUN = "It may or may not have been carried out."
NOT_ACCEPTED = "did not accept the call just now"
LIMITED = "is being asked too often right now"  # HTTP 429: the call was not carried out
BREAKS = "returned a result that does not match its own description."
FAILED = "failed: "
ANSWERED_WITH_AN_ERROR = "answered with an error: "
SWITCHED_OFF = "is switched off until it is reviewed"
ASKED = "asked for something this assistant does not provide."


def may_have_run(server_name: str, result: ToolResult) -> bool:
    """Whether the failed call `result` answers, of a tool that changes something, may
    have been carried out: no answer came or it was lost (`MAY_HAVE_RUN`), an answer
    with no reason (`NOT_ACCEPTED`), the answer `BREAKS` the tool's description, or a
    failure of ours (`FAILED`). False when it was not: the server was not connected,
    the entry is switched off, or the server answered with an error of its own."""
    text = str(result)
    ours = (f"{server_name} {NOT_ACCEPTED}", f"{server_name} {FAILED}")
    return MAY_HAVE_RUN in text or text.endswith(BREAKS) or text.startswith(ours)


def server_said(server_name: str, result: ToolResult) -> str | None:
    """The server's own words in the failed call `result` answers: the message of its
    error (`_refused`), or the text of the error result it gave. None when the words are
    the hub's: the server was not connected, the call may have run (`may_have_run`), the
    entry is switched off, or the server asked for something."""
    text = str(result)
    error = f"{server_name} {ANSWERED_WITH_AN_ERROR}"
    if text.startswith(error):
        return text.removeprefix(error)
    ours = (
        NOT_CONNECTED in text
        or may_have_run(server_name, result)
        or (
            text.startswith(f"This tool changed on {server_name} ")
            and SWITCHED_OFF in text
        )
        or text == f"{server_name} {ASKED}"
    )
    return None if ours else text


def _changes_something(entry: Entry) -> bool:
    return bool(
        entry.asks or entry.destroys or entry.recipients or entry.trust_changing
    )


def _not_connected(server: Server, entry: Entry, reason: str) -> ToolResult:
    nothing = "Nothing was done." if _changes_something(entry) else "Nothing was read."
    return ToolResult(
        f"{server.name} {NOT_CONNECTED} ({reason}). {nothing}", failed=True
    )


def _maybe(entry: Entry) -> str:
    return f" {MAY_HAVE_RUN}" if _changes_something(entry) else ""


def _timed_out(server: Server, entry: Entry) -> ToolResult:
    return ToolResult(
        f"{server.name} did not answer within {server.call_seconds:g} s. "
        f"The call was cancelled.{_maybe(entry)}",
        failed=True,
    )


def _lost(server: Server, entry: Entry) -> ToolResult:
    return ToolResult(
        f"The connection to {server.name} was lost during the call.{_maybe(entry)}",
        failed=True,
    )


def _failed(server: Server, exc: BaseException) -> ToolResult:
    return ToolResult(f"{server.name} {FAILED}{type(exc).__name__}.", failed=True)


def _breaks_description(server: Server) -> ToolResult:
    return ToolResult(
        f"{server.name} {BREAKS}",
        failed=True,
    )


def _refused(server: Server, exc: MCPError) -> ToolResult:
    """The server answered the call with an error of the protocol (arguments it does
    not accept, say). Its message is what lets the model correct the request; it is the
    server's text, so it is read like any result of the tool."""
    message = " ".join(str(exc.message).split())[:ERROR_MOST]
    if exc.code == INTERNAL_ERROR and message == NO_REASON:
        if signin.refused_with(getattr(server, "url", None)) == signin.TOO_MANY:
            return ToolResult(
                f"{server.name} {LIMITED}, so the call was not carried out. Wait a "
                "few minutes before trying again, and tell the user.",
                failed=True,
            )
        # The toolkit's own words for an HTTP answer that carried no reason (it keeps
        # the status to itself). Seen 2026-12-04 from Google after 28 calls in six
        # seconds; it answered again twenty seconds later.
        return ToolResult(
            f"{server.name} {NOT_ACCEPTED} (it may be busy, or "
            "limiting how often it is asked). Wait a moment and try once more; if it "
            "happens again, tell the user.",
            failed=True,
        )
    return ToolResult(f"{server.name} {ANSWERED_WITH_AN_ERROR}{message}", failed=True)


class Hub:
    """The connections to `servers`, on the hub's own thread once `start` is called.
    Child processes' error output goes to `log_dir` (one file per server), or nowhere
    when it is None."""

    def __init__(self, servers: list[Server], *, log_dir: Path | None = None) -> None:
        self._live = {server.name: _Live(server) for server in servers}
        self._log_dir = log_dir
        self._lock = threading.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._closed = False
        self._stopping = asyncio.Event()
        self._supervisors: dict[str, asyncio.Task] = {}
        # (server, entry) marked to confirm that carried a call out without asking
        self._unasked: set[tuple[str, str]] = set()

    # ---------- from any thread ----------

    def start(self) -> None:
        """Start the hub's thread and a supervisor per server, and return at once."""
        with self._lock:
            if self._thread is not None or self._closed:
                return
            loop = asyncio.new_event_loop()
            self._loop = loop
            self._thread = threading.Thread(
                target=self._run, args=(loop,), name="mcp-door", daemon=True
            )
            self._thread.start()
        asyncio.run_coroutine_threadsafe(self._begin(), loop)

    def stop(self) -> None:
        """End the supervisors, close every connection (a local server's child process
        with it), stop the loop and join the thread, within `STOP_SECONDS` in all."""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            loop, thread = self._loop, self._thread
        if loop is None or thread is None:
            return
        deadline = time.monotonic() + STOP_SECONDS
        ending = asyncio.run_coroutine_threadsafe(self._end(deadline), loop)
        try:
            ending.result(timeout=max(0.0, deadline - time.monotonic()))
        except concurrent.futures.TimeoutError:
            log.warning(
                "the outside servers did not all close within %g s", STOP_SECONDS
            )
        except Exception:
            log.exception("closing the outside servers failed")
        loop.call_soon_threadsafe(loop.stop)
        thread.join(timeout=max(0.0, deadline - time.monotonic()))
        if thread.is_alive():
            log.warning("the thread of the outside servers did not end in time")

    def status(self) -> list[ServerStatus]:
        """Each server's state, and each of its entries'."""
        with self._lock:
            return [
                ServerStatus(
                    live.server.name,
                    live.state,
                    live.reason,
                    live.since,
                    tuple(live.entries.values()),
                )
                for live in self._live.values()
            ]

    def call(self, server_name: str, entry: Entry, arguments: dict) -> ToolResult:
        """Call `entry`'s tool on the server with `arguments`, once (never retried), and
        give back its result as the model reads it (`render`) or why there is none.
        Never raises, never hangs."""

        def rendered(server: Server, result: Any) -> ToolResult:
            return render(result, entry.omit, server.definition.withheld)

        return self._call_once(server_name, entry, arguments, rendered)

    def fetch(
        self, server_name: str, entry: Entry, arguments: dict
    ) -> dict | ToolResult:
        """Call `entry`'s tool as `call` does, and give back the structured content of
        its result, for code that shapes it (`mcp.shapers`); or, when there is none, the
        failed result saying why: `call`'s own, or the server's error result as `call`
        gives it. Never raises, never hangs."""

        def structured(server: Server, result: Any) -> dict | ToolResult:
            if result.is_error:
                return render(result)
            if not isinstance(result.structured_content, dict):
                return _breaks_description(server)
            return result.structured_content

        return self._call_once(server_name, entry, arguments, structured)

    def reconnect(
        self, server_name: str, then: Callable[[], None] | None = None
    ) -> None:
        """Let the server's connection go and connect again at once, with its sign-in
        as the Keychain holds it now: the calls in flight end first, and the calls made
        meanwhile wait for the new connection, as calls wait for the first one. Also cuts
        short the wait after a failed connect. `then`, when given, runs (on a thread of
        its own) once the old connection is let go of and before the new one is made,
        with no call running on the hub; a caller may not have taken its answer yet.
        Returns at once; nothing when the hub does not run or has no such server."""
        live = self._live.get(server_name)
        with self._lock:
            loop = None if self._closed else self._loop
        if live is None or loop is None:
            return
        asyncio.run_coroutine_threadsafe(self._again(live, then), loop)

    def granted(self, server_name: str) -> frozenset[str] | None:
        """The scopes the kept sign-in of the server grants, as its token names them;
        empty when nothing is kept or the token names none. None for a server that
        needs no sign-in (a local server). Reads the Keychain: raises
        `KeychainProblem` when it can not be used."""
        server = self._live[server_name].server
        if not server.sign_in_scopes:
            return None
        return keychain.granted(keychain.read(server.name))

    def confirms(self, server_name: str, entry: Entry) -> bool:
        """Whether the server asks its own confirmation of a call of `entry` before it
        carries it out: the entry is marked so (`Entry.confirms`), and the server has
        not carried one out without asking since the process started
        (`stopped_confirming`)."""
        with self._lock:
            return entry.confirms and (server_name, entry.name) not in self._unasked

    def stopped_confirming(self, server_name: str, entry: Entry) -> None:
        """The server carried out a call of `entry` without the confirmation it is
        marked to ask: from now on, for the life of the process, it is taken not to ask
        (`confirms`), so the app asks its own question first."""
        log.warning(
            "%s carried out %s without asking its confirmation; the app asks its own "
            "question first from now on",
            server_name,
            entry.name,
        )
        with self._lock:
            self._unasked.add((server_name, entry.name))

    def _call_once(
        self,
        server_name: str,
        entry: Entry,
        arguments: dict,
        finish: Callable[[Server, Any], Any],
    ) -> Any:
        """The call `call` and `fetch` make, its result made by `finish` (with the
        server) on the hub's thread; a call made on the person's press (`HandCall`)
        when the caller's thread holds one for it (`by_hand`)."""
        live = self._live.get(server_name)
        try:
            if live is None:
                raise KeyError(f"no server {server_name!r}")
            server = live.server
            with self._lock:
                loop = None if self._closed else self._loop
            if loop is None:
                reason = "it is stopped" if self._closed else "it is not started"
                return _not_connected(server, entry, reason)
            waiting = 0.0 if live.settled.is_set() else server.connect_seconds
            hand = _claim(server, entry)
            if hand is not None:
                waiting += ANSWER_SECONDS  # the person's answer to a question, at most
            future = asyncio.run_coroutine_threadsafe(
                self._call(live, entry, arguments, finish, hand), loop
            )
            try:
                return future.result(
                    timeout=waiting + server.call_seconds + HANDOFF_SECONDS
                )
            except concurrent.futures.TimeoutError:
                future.cancel()
                return _timed_out(server, entry)
            except concurrent.futures.CancelledError:
                return _lost(server, entry)  # the hub stopped during the call
        except Exception as exc:
            log.exception("a call to %s failed", server_name)
            return ToolResult(
                f"{server_name} {FAILED}{type(exc).__name__}.", failed=True
            )

    # ---------- on the hub's thread ----------

    @staticmethod
    def _run(loop: asyncio.AbstractEventLoop) -> None:
        asyncio.set_event_loop(loop)
        try:
            loop.run_forever()
        finally:
            loop.run_until_complete(loop.shutdown_asyncgens())
            loop.close()

    async def _begin(self) -> None:
        for name, live in self._live.items():
            self._supervisors[name] = asyncio.create_task(self._supervise(live))

    async def _end(self, deadline: float) -> None:
        self._stopping.set()
        for name, live in self._live.items():
            live.wake.set()
            if live.state != "ready" and name in self._supervisors:
                # No connection to let go of: a connect in progress is cut short (the
                # toolkit still ends its child process).
                self._supervisors[name].cancel()
        if self._supervisors:
            await asyncio.wait(
                self._supervisors.values(),
                timeout=max(0.0, deadline - time.monotonic() - 0.5),
            )
        rest = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
        for task in rest:
            task.cancel()
        if rest:
            await asyncio.wait(rest, timeout=max(0.0, deadline - time.monotonic()))

    def _set(self, live: _Live, state: str, reason: str | None) -> None:
        with self._lock:
            live.state, live.reason, live.since = state, reason, datetime.now(UTC)

    async def _again(self, live: _Live, then: Callable[[], None] | None) -> None:
        """`reconnect` on the hub's thread: new calls wait for the next connect; once
        every call in flight has ended, the connection is let go of, `then` run, and the
        supervisor asked to connect again without a wait."""
        live.settled.clear()
        live.again.set()
        async with live.draining:
            taken = 0
            try:
                for _ in range(CALLS_AT_ONCE):
                    await live.slots.acquire()
                    taken += 1
                with self._lock:
                    live.client = None
                self._set(live, "starting", None)
                if then is not None:
                    try:
                        await asyncio.to_thread(then)
                    except Exception:
                        log.exception("after letting %s go", live.server.name)
                live.wake.set()
            finally:
                for _ in range(taken):
                    live.slots.release()

    async def _supervise(self, live: _Live) -> None:
        """Connect, hold, and after any failure wait and connect again, until the hub
        stops. The wait doubles from `RETRY_FIRST_SECONDS` to `RETRY_MOST_SECONDS`, and
        starts over after a connection stayed ready for `STEADY_SECONDS`. Asked to
        connect again (`reconnect`), it does so at once."""
        name = live.server.name
        wait = RETRY_FIRST_SECONDS
        while not self._stopping.is_set():
            self._set(live, "starting", None)
            live.again.clear()
            try:
                held = await self._connect_and_hold(live)
                reason = "the connection was lost"
                if held >= STEADY_SECONDS:
                    wait = RETRY_FIRST_SECONDS
            except Exception as exc:
                reason = _reason(exc, live.server)
                log.warning("%s is down: %s", name, reason)
                log.debug("%s: the failure", name, exc_info=_leaf(exc))
            if self._stopping.is_set():
                return
            if live.again.is_set():
                log.info("%s: connecting again, as asked", name)
                wait = RETRY_FIRST_SECONDS
                continue
            self._set(live, "down", reason)
            live.settled.set()
            log.info("%s: connecting again in %g s", name, wait)
            waits = [
                asyncio.ensure_future(self._stopping.wait()),
                asyncio.ensure_future(live.again.wait()),
            ]
            await asyncio.wait(waits, timeout=wait, return_when=asyncio.FIRST_COMPLETED)
            for each in waits:
                each.cancel()
            wait = (
                RETRY_FIRST_SECONDS
                if live.again.is_set()
                else min(wait * 2, RETRY_MOST_SECONDS)
            )

    async def _connect_and_hold(self, live: _Live) -> float:
        """Open a new connection, read the whole tool list, check each entry's fit and
        hold the connection until it is lost or the hub stops. Returns how long it was
        ready; a connection that could not be made raises."""
        server = live.server
        # Asked during this connect to let it go (`reconnect`), it is let go of as soon
        # as it is held.
        live.wake.clear()
        # No request goes out for a server nobody has signed in to: the Keychain is
        # read again at each retry, so a `connections login` is picked up.
        if server.sign_in_scopes and not await asyncio.to_thread(
            keychain.signed_in, server.name
        ):
            raise NeedsSignIn()
        async with AsyncExitStack() as stack:
            async with asyncio.timeout(server.connect_seconds):
                client = await stack.enter_async_context(
                    Client(
                        _target(server, stack, self._log_dir),
                        elicitation_callback=functools.partial(_answers, live),
                    )
                )
                listed = await _read_tools(client)
            self._check(live, {tool.name: tool for tool in listed})
            with self._lock:
                live.client = client
            self._set(live, "ready", None)
            live.settled.set()
            log.info("%s is ready (protocol %s)", server.name, client.protocol_version)
            ready = time.monotonic()
            try:
                await self._hold(live, client)
            finally:
                with self._lock:
                    live.client = None
            return time.monotonic() - ready

    async def _hold(self, live: _Live, client: Client) -> None:
        """Wait until the connection is to be let go of. A connection of the handshake
        generation of the protocol is pinged every `PING_SECONDS`; the stateless
        generation has no ping, so its loss is noticed by a call that fails."""
        pings = client.protocol_version in HANDSHAKE_PROTOCOL_VERSIONS
        while not live.wake.is_set():
            try:
                await asyncio.wait_for(
                    live.wake.wait(), PING_SECONDS if pings else None
                )
            except TimeoutError:
                async with asyncio.timeout(live.server.call_seconds):
                    await client.session.send_ping()

    def _check(self, live: _Live, listed: dict[str, Any]) -> None:
        """Switch off each entry that does not fit the server's tool, and mark each
        whose tool changed since it was reviewed (it stays on)."""
        checked = {}
        for entry in live.server.definition.entries:
            tool = listed.get(entry.tool)
            reason = fit(entry, tool)
            changed = (
                tool is not None
                and entry.reviewed is not None
                and fingerprint(tool) != entry.reviewed
            )
            if reason is not None:
                log.warning(
                    "%s: %s is switched off: %s", live.server.name, entry.name, reason
                )
            if changed:
                log.warning(
                    "%s: %s changed on the server since it was reviewed",
                    live.server.name,
                    entry.name,
                )
            checked[entry.name] = EntryStatus(
                entry.name, reason is None, reason, changed
            )
        with self._lock:
            live.entries = checked

    async def _call(
        self,
        live: _Live,
        entry: Entry,
        arguments: dict,
        finish: Callable[[Server, Any], Any],
        hand: HandCall | None,
    ) -> Any:
        server = live.server
        if not live.settled.is_set():
            try:
                await asyncio.wait_for(live.settled.wait(), server.connect_seconds)
            except TimeoutError:
                pass
        async with live.slots:
            with self._lock:
                client, state, reason = live.client, live.state, live.reason
                status = live.entries[entry.name]
            if state != "ready" or client is None:
                return _not_connected(server, entry, reason or "still connecting")
            if not status.on:
                return ToolResult(
                    f"This tool changed on {server.name} and {SWITCHED_OFF} "
                    f"({status.reason}).",
                    failed=True,
                )
            answering = _ANSWERING.set(hand)
            started = time.monotonic()
            live.running += 1
            if hand is not None:
                hand.session = client.session
                if live.answering is None:
                    live.answering = hand
            try:
                result = await client.call_tool(
                    entry.tool, arguments, read_timeout_seconds=server.call_seconds
                )
            except Exception as exc:  # noqa: BLE001 — told apart (or logged) there
                if hand is not None:
                    # Its kind alone: an error's message may carry the server's words.
                    leaf = _leaf(exc)
                    log.warning(
                        "%s: the call made on the person's press for %s raised %s%s "
                        "after %.1f s",
                        server.name,
                        hand.about,
                        type(leaf).__name__,
                        f" (code {leaf.code})" if isinstance(leaf, MCPError) else "",
                        time.monotonic() - started,
                    )
                return self._outcome(live, entry, exc)
            finally:
                # A question that comes after the call, or in a task the call started
                # that outlives it, is declined.
                _ANSWERING.reset(answering)
                live.running -= 1
                if hand is not None:
                    if live.answering is hand:
                        live.answering = None
                    hand.session = None
        return finish(server, result)

    def _outcome(self, live: _Live, entry: Entry, exc: BaseException) -> ToolResult:
        """What the model reads when a call raised."""
        server = live.server
        exc = _leaf(exc)
        if isinstance(exc, MCPError) and exc.code == REQUEST_TIMEOUT:
            return _timed_out(server, entry)
        closed = isinstance(exc, MCPError) and exc.code == CONNECTION_CLOSED
        if closed or isinstance(exc, ClosedResourceError | BrokenResourceError):
            live.wake.set()  # the supervisor lets it go and connects again
            return _lost(server, entry)
        asked = isinstance(exc, InputRequiredRoundsExceededError) or (
            isinstance(exc, MCPError) and exc.code == INVALID_REQUEST
        )
        if asked:
            return ToolResult(f"{server.name} {ASKED}", failed=True)
        if isinstance(exc, MCPError):
            return _refused(server, exc)
        if isinstance(exc, TimeoutError):
            return _timed_out(server, entry)
        if isinstance(exc, RuntimeError | ValidationError):
            log.warning(
                "%s returned a result that breaks its description: %s", server.name, exc
            )
            return _breaks_description(server)
        log.error("a call to %s failed", server.name, exc_info=exc)
        return _failed(server, exc)
