"""The thread record: the one account of what happened in a conversation.

A thread is a list of entries in the order they happened. An entry is added and never
changed, and leaves the record with its whole thread, or with its turn when the message
is taken back before anything of its answer was heard, shown or done (`take_back`).
What the model is shown is built from this list (see `assistant.context.builder`), so
the list has to hold everything the assistant did, not only what it said: the tools it
asked for and what each one returned. A history that keeps the sentences and drops the
tool use teaches the model to answer a request to act with a sentence.

Four kinds of entry, the same four things a chat model's own conversation format has:

``user``
    ``{"text", "surface"}``, with ``"voice_input"`` (boolean) when the client
    identifies how the person sent the message. Playback and audio are not stored.
    ``"attachments"`` when it carries files. Explicit
    media requests also store ``"edit"`` with optional normalized ``"region"``
    or ``"animate"`` with one source picture for a retried message. ``"pasted"`` when
    texts were pasted into it: each as it stands in `text`. `surface` is
    where the message came from ("gui", "cli", "voice", ...): any non-empty string.
    `attachments` are the files the message carries, in order, each ``{"id", "kind",
    "media_type"}`` (`attachments.described`; `kind` one of `attachments.KINDS`): never
    empty when present.

``assistant``
    ``{"text", "requests", "stop_reason", "tokens_read", "tokens_written",
    "interrupted_after"}``. One reply of the model. `text` is the visible text.
    `requests` are the operations it asked for, each ``{"id", "name", "arguments"}``;
    the record assigns the id. One the model asked for in other words (an entry of its
    menu, `tools.menu`) has them as ``"said"`` (``{"name", "arguments"}``), and one that
    means no operation has its own words as its name and arguments, with the reason as
    ``"refused"`` (and ``"outside_text"``, true, when that quotes others' text, and
    ``"needless"``, true, when the app does it by itself): see `registry.settle`; or
    ``"unsent"``, true, for a web request that came back to be made without the person's
    words (`engine._without_theirs`). `tokens_read` and `tokens_written` are the model server's own
    counts for the call that produced this reply (None when it did not report them).
    `interrupted_after` is None when the reply reached the user in full, otherwise the
    number of characters of `text` that had reached the user when it was stopped. A
    reply that carries files has ``"attachments"`` as a user message does.

``tool``
    ``{"request_id", "tool_name", "result", "trusted", "fence", "is_error", "ms"}``. The
    result of one request, in full, however long. A request that was declined, or that a
    guard refused, gets a result saying so: a request never has more than one result.
    `ms` is how long the tool ran (None when it did not run). `fence` is described at
    `fence_for`.

``note``
    ``{"what", "data"}``. Something the system did. One shape for all of them: a name
    and an object. Known today: ``summary`` (``text``, ``through``), ``shortened``
    (``through``), ``cleared`` (the end of a turn: ``stopped`` when it did not end
    normally), ``approval_requested`` / ``approval_granted`` / ``approval_denied``
    (``request_id``), ``at_once`` / ``can_undo`` / ``undone`` (``request_id``: a change
    made without a question, and what taking it back needs, `agent.changes`),
    ``cancelled``, ``scope`` (``tools``: the names the model may call
    in its turn), ``notepad`` (``text``: what stands in front of the turn's message, in
    the first conversation (`assistant.meeting`) or when it brings up something that is
    still open (`assistant.still_open`); then with ``offered``, the id of the note about
    the person it brings up) and ``people_harvest``
    (``source_thread``, ``subject``, ``note``, ``evidence``: where a harvest ask's fact
    came from, for the Inbox to show; never read by the model). A name this module has never heard of is stored as it is, so a new
    note needs no change here. Entries are checked when they are added, never when they
    are read: a note written under a name or shape that is no longer listed
    (``migrated``, in threads carried over from the old message table; ``suggestion``,
    in Inbox threads the retired mail scan opened) reads back as it was stored.

Three rules about order are checked when an entry is added, because the context builder's
guarantees and the turn engine's approvals rest on them:

* A result is recorded only while the reply that asked for it is still the end of the
  conversation (nothing but results and notes after it). Once the conversation has
  moved on, an unanswered request stays unanswered for good, so what the model was
  shown in its place never has to be rewritten later.
* A ``summary`` or ``shortened`` note can only reach back over entries that exist. It can
  never cover something that has not happened yet.
* A request is asked about once and decided once (``approval_requested``, then one of
  ``approval_granted`` / ``approval_denied``), and only while it has no result and its
  reply is still the end of the conversation. The same approval given twice can not
  run a tool twice.

Lives in the application database beside the other registries. The table is made by
`store.connect`, with the rest of the conversations data; every function here takes
`db_path` and opens it through that.

The thread index (`store`'s `conversations` table: title, life cycle, last activity)
follows the record: adding a user message or a reply updates the thread's row in the
same transaction (`store.message_added`). Tool results and notes leave it alone.
"""

import json
import sqlite3
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from ..agent import notes, security
from ..context import builder
from ..storage import APP_DB_PATH
from ..tools import registry
from . import attachments as files
from . import store

USER, ASSISTANT, TOOL, NOTE = "user", "assistant", "tool", "note"
KINDS = (USER, ASSISTANT, TOOL, NOTE)


class RecordError(ValueError):
    """The record refused an entry: its payload is malformed, or it does not fit what
    is already recorded (a result for a request that does not exist, a second result
    for the same request, a note that reaches past the end of the thread)."""


@dataclass(frozen=True)
class Entry:
    """One thing that happened. `id` grows with every entry in the database, so within
    a thread `id` order is the order of events. `payload` is a copy of what is stored:
    changing it changes nothing in the record."""

    id: int
    thread_id: str
    turn_id: str | None  # None only for a note that belongs to no turn
    kind: str
    payload: dict
    created_at: str


@dataclass(frozen=True)
class ToolRequest:
    """A tool request that has no result. `still_open` says whether one can still be
    recorded: True while the reply that made the request is the end of the conversation
    (the request is waiting for approval, or its turn was cut short moments ago), False
    once the conversation has moved on."""

    request: dict  # as recorded
    entry_id: int
    turn_id: str
    still_open: bool

    @property
    def id(self) -> str:
        return self.request["id"]

    @property
    def name(self) -> str:
        return self.request["name"]


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _entry(row: sqlite3.Row) -> Entry:
    return Entry(
        id=row["id"],
        thread_id=row["thread_id"],
        turn_id=row["turn_id"],
        kind=row["kind"],
        payload=json.loads(row["payload"]),
        created_at=row["created_at"],
    )


def new_turn_id() -> str:
    """A fresh id for one turn: a user message and everything done to answer it."""
    return uuid.uuid4().hex[:12]


# ---------- what a payload must look like ----------

# Each check is (test, what the field must be). Messages name the field and the type
# that arrived, never the value: a payload is somebody's conversation.
_Check = tuple[Callable[[object], bool], str]


def _is_count(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _is_id(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _or_none(check: _Check) -> _Check:
    test, what = check
    return (lambda value: value is None or test(value), f"{what} or null")


_TEXT: _Check = (lambda value: isinstance(value, str), "a string")
_NAME: _Check = (_is_id, "a non-empty string")
_FLAG: _Check = (lambda value: isinstance(value, bool), "true or false")
_COUNT: _Check = (_is_count, "a whole number, zero or more")
_ENTRY_ID: _Check = (lambda value: _is_count(value) and value >= 1, "an entry id")
_OBJECT: _Check = (lambda value: isinstance(value, dict), "an object")
_LIST: _Check = (lambda value: isinstance(value, list), "a list")
_FENCE: _Check = (
    lambda value: (
        isinstance(value, list)
        and len(value) == 2
        and all(isinstance(part, str) for part in value)
    ),
    "a pair of strings",
)

_FIELDS: dict[str, dict[str, _Check]] = {
    USER: {"text": _TEXT, "surface": _NAME},
    ASSISTANT: {
        "text": _TEXT,
        "requests": _LIST,
        "stop_reason": _or_none(_NAME),
        "tokens_read": _or_none(_COUNT),
        "tokens_written": _or_none(_COUNT),
        "interrupted_after": _or_none(_COUNT),
    },
    TOOL: {
        "request_id": _NAME,
        "tool_name": _NAME,
        "result": _TEXT,
        "trusted": _FLAG,
        "fence": _or_none(_FENCE),
        "is_error": _FLAG,
        "ms": _or_none(_COUNT),
    },
    NOTE: {"what": _NAME, "data": _OBJECT},
}
_REQUEST_FIELDS: dict[str, _Check] = {"id": _NAME, "name": _NAME, "arguments": _OBJECT}
_SAID_FIELDS: dict[str, _Check] = {"name": _NAME, "arguments": _OBJECT}
# What a request may hold besides, checked when present.
_REQUEST_OPTIONAL: dict[str, _Check] = {
    "said": _OBJECT,
    "refused": _NAME,
    "outside_text": _FLAG,
    "needless": _FLAG,
    "unsent": _FLAG,
}
# The fields a payload of a kind may hold besides its own, checked when present.
_OPTIONAL: dict[str, dict[str, _Check]] = {
    USER: {
        "attachments": _LIST,
        "voice_input": _FLAG,
        "edit": _FLAG,
        "animate": _FLAG,
        "region": _LIST,
        "pasted": _LIST,
    },
    ASSISTANT: {"attachments": _LIST},
}
_ATTACHMENT_FIELDS: dict[str, _Check] = {
    "id": (files.is_id, "an attachment id"),
    "kind": (lambda value: value in files.KINDS, f"one of {files.KINDS}"),
    "media_type": _NAME,
}

# What the data of a known note must hold. It may hold more; a note that is not listed
# here may hold anything.
_NOTE_DATA: dict[str, dict[str, _Check]] = {
    "summary": {"text": _NAME, "through": _ENTRY_ID},
    "shortened": {"through": _ENTRY_ID},
    "cleared": {},
    "approval_requested": {"request_id": _NAME},
    "approval_granted": {"request_id": _NAME},
    "approval_denied": {"request_id": _NAME},
    "at_once": {"request_id": _NAME},
    "can_undo": {"request_id": _NAME},
    "undone": {"request_id": _NAME},
    "cancelled": {},
    "scope": {"tools": _LIST},
    "notepad": {"text": _NAME},
    # The origin cue of a harvested-note ask: which thread the fact came from, the person
    # it is about, the note proposed (the floor's own distilled words), and the user's
    # verbatim sentence it was grounded in (`evidence`). The model never reads it; the
    # Inbox surfaces it as the item's `about`, so the card shows where the fact came from.
    "people_harvest": {
        "source_thread": _NAME,
        "subject": _TEXT,
        "note": _TEXT,
        "evidence": _TEXT,
    },
}
_APPROVAL_NOTES = ("approval_requested", "approval_granted", "approval_denied")


def _check_fields(
    where: str,
    value: object,
    fields: dict[str, _Check],
    *,
    exact: bool = True,
    optional: dict[str, _Check] | None = None,
) -> None:
    if not isinstance(value, dict):
        raise RecordError(f"{where} must be an object, got {type(value).__name__}")
    missing = sorted(fields.keys() - value.keys())
    if missing:
        raise RecordError(f"{where} is missing {missing}")
    allowed = fields | (optional or {})
    unknown = sorted(str(key) for key in value.keys() - allowed.keys())
    if exact and unknown:
        raise RecordError(f"{where} has fields it should not have: {unknown}")
    for name, (test, what) in allowed.items():
        if name in value and not test(value[name]):
            got = type(value[name]).__name__
            raise RecordError(f"{where}.{name} must be {what}, got {got}")


def _check_request(request: object, fields: dict[str, _Check]) -> None:
    _check_fields("a tool request", request, fields, optional=_REQUEST_OPTIONAL)
    if "said" in request:
        _check_fields("what a tool request said", request["said"], _SAID_FIELDS)


def validate_payload(kind: str, payload: dict) -> None:
    """Raise `RecordError` unless `payload` is what an entry of `kind` holds: exactly
    the fields listed in the module docstring, each of the right type. Every entry
    passes through here on its way in, so a reader of the record (the context builder
    first of all) never has to defend against a half-shaped entry."""
    if kind not in KINDS:
        raise RecordError(f"kind must be one of {KINDS}, got {kind!r}")
    _check_fields(
        f"a {kind} payload", payload, _FIELDS[kind], optional=_OPTIONAL.get(kind)
    )
    if "attachments" in payload:
        _check_attachments(payload["attachments"])
    if kind == USER:
        if payload.get("animate") and (
            payload.get("edit")
            or len(payload.get("attachments", [])) != 1
            or not payload["text"].strip()
        ):
            raise RecordError("animation needs one source picture and instructions")
        if payload.get("edit") and not (
            payload.get("attachments") and payload["text"].strip()
        ):
            raise RecordError(
                "an explicit edit needs a source picture and instructions"
            )
        if "region" in payload and not (
            payload.get("edit") and files.valid_region(payload["region"])
        ):
            raise RecordError("a region needs an edit and valid picture bounds")
    if kind == ASSISTANT:
        for request in payload["requests"]:
            _check_request(request, _REQUEST_FIELDS)
        ids = [request["id"] for request in payload["requests"]]
        if len(set(ids)) != len(ids):
            raise RecordError("two tool requests of one reply share an id")
        stopped_at = payload["interrupted_after"]
        if stopped_at is not None and stopped_at > len(payload["text"]):
            raise RecordError(
                "an assistant payload says more text was delivered than it holds"
            )
    elif kind == NOTE and payload["what"] in _NOTE_DATA:
        what = payload["what"]
        _check_fields(
            f"the data of a {what} note", payload["data"], _NOTE_DATA[what], exact=False
        )


def _check_attachments(attached: list) -> None:
    """A message's files: at least one, each ``{"id", "kind", "media_type"}``, no id
    twice."""
    if not attached:
        raise RecordError("a message's attachments are left out when there are none")
    for each in attached:
        _check_fields("an attachment", each, _ATTACHMENT_FIELDS)
    ids = [each["id"] for each in attached]
    if len(set(ids)) != len(ids):
        raise RecordError("two attachments of one message share an id")


def _with_attachments(payload: dict, attached: Sequence[dict]) -> dict:
    """`payload`, with ``"attachments"`` when `attached` holds any."""
    return {**payload, "attachments": list(attached)} if attached else payload


# ---------- adding entries ----------


def _existing(db: sqlite3.Connection, thread_id: str) -> None:
    """For a write that must never bring a deleted thread back (code recording a step
    behind a list shown, while the chat may be deleted at any moment): the thread has
    its row in the index, not left ``deleted`` by an older version; else RecordError.
    Checked inside the write's own transaction, so a delete lands wholly before it (and
    the write is refused) or wholly after it (and erases it)."""
    row = db.execute(
        "SELECT status FROM conversations WHERE thread_id = ?", (thread_id,)
    ).fetchone()
    if row is None or row["status"] == "deleted":
        raise RecordError(f"thread {thread_id!r} is not there: it was deleted")


def _insert(
    db: sqlite3.Connection,
    thread_id: str,
    turn_id: str | None,
    kind: str,
    payload: dict,
    stamp: str,
) -> Entry:
    """Validate and store one entry on an open connection; return it as stored."""
    if not _is_id(thread_id):
        raise RecordError("thread_id must be a non-empty string")
    if not (_is_id(turn_id) or (turn_id is None and kind == NOTE)):
        raise RecordError(f"a {kind} entry needs a turn_id (a non-empty string)")
    validate_payload(kind, payload)
    try:
        stored = json.dumps(payload, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise RecordError(f"a {kind} payload must be plain JSON data") from exc
    cur = db.execute(
        "INSERT INTO thread_entries (thread_id, turn_id, kind, payload, created_at) "
        "VALUES (?, ?, ?, ?, ?)",
        (thread_id, turn_id, kind, stored, stamp),
    )
    return Entry(
        id=int(cur.lastrowid),
        thread_id=thread_id,
        turn_id=turn_id,
        kind=kind,
        payload=json.loads(stored),  # exactly what a later read returns
        created_at=stamp,
    )


def append_user(
    thread_id: str,
    turn_id: str,
    text: str,
    *,
    surface: str,
    voice_input: bool | None = None,
    attachments: Sequence[dict] = (),
    edit: bool = False,
    animate: bool = False,
    region: files.Region | None = None,
    pasted: Sequence[str] = (),
    now: str | None = None,
    db_path: Path = APP_DB_PATH,
) -> Entry:
    """Record a message from the user. `turn_id` is the id of the turn it starts
    (`new_turn_id()`); `surface` is where it came from; `attachments` are the files it
    carries, `pasted` the texts pasted into it (see the module docstring). The thread's
    index row is brought up to date in the same transaction (`store.message_added`): a
    message with no text is named there by its picture (`attachments.MARKER`)."""
    stamp = now or _now()
    payload = _with_attachments({"text": text, "surface": surface}, attachments)
    if voice_input is not None:
        payload["voice_input"] = voice_input
    if edit:
        payload["edit"] = True
    if animate:
        payload["animate"] = True
    if region is not None:
        payload["region"] = list(region)
    if pasted:
        payload["pasted"] = list(pasted)
    with store.connect(db_path) as db:
        entry = _insert(db, thread_id, turn_id, USER, payload, stamp)
        shown = text
        if not text.strip() and files.pictures(attachments):
            shown = files.MARKER
        store.message_added(db, thread_id, USER, shown, stamp)
        return entry


def append_assistant(
    thread_id: str,
    turn_id: str,
    text: str,
    *,
    requests: Sequence[dict] = (),
    stop_reason: str | None,
    tokens_read: int | None = None,
    tokens_written: int | None = None,
    interrupted_after: int | None = None,
    attachments: Sequence[dict] = (),
    existing: bool = False,
    now: str | None = None,
    db_path: Path = APP_DB_PATH,
) -> Entry:
    """Record one reply of the model, with the files it carries (`attachments`, as a
    user message's).

    `requests` are the operations it asked for, in the order it asked, each
    ``{"name": ..., "arguments": {...}}`` with what a request may hold besides (the
    module docstring). The record gives each one an id,
    ``<turn_id>:<n>`` with `n` counting the turn's requests from 1, and returns the
    entry so the caller can read those ids back (`entry.payload["requests"]`). A result
    is later recorded against that id.

    `stop_reason`, `tokens_read` and `tokens_written` are what the model server reported
    for the call. `interrupted_after` is None when the whole reply reached the user;
    when the reply was stopped, it is how many characters of `text` had reached them.

    The thread's index row is brought up to date in the same transaction
    (`store.message_added`). With `existing`, only in a thread that is still there
    (`_existing`).
    """
    stamp = now or _now()
    with store.connect(db_path) as db:
        db.execute("BEGIN IMMEDIATE")  # number the requests and add them as one step
        if existing:
            _existing(db, thread_id)
        already = sum(
            len(json.loads(row["payload"])["requests"])
            for row in db.execute(
                "SELECT payload FROM thread_entries "
                "WHERE thread_id = ? AND turn_id = ? AND kind = 'assistant'",
                (thread_id, turn_id),
            )
        )
        numbered = []
        for offset, request in enumerate(requests, start=1):
            _check_request(request, _SAID_FIELDS)
            numbered.append({"id": f"{turn_id}:{already + offset}", **request})
        payload = {
            "text": text,
            "requests": numbered,
            "stop_reason": stop_reason,
            "tokens_read": tokens_read,
            "tokens_written": tokens_written,
            "interrupted_after": interrupted_after,
        }
        payload = _with_attachments(payload, attachments)
        entry = _insert(db, thread_id, turn_id, ASSISTANT, payload, stamp)
        store.message_added(db, thread_id, ASSISTANT, text, stamp)
        return entry


_RESULT_GOES_HERE = "\x00the result goes here\x00"


def fence_for(tool_name: str, nonce: str | None = None) -> list[str] | None:
    """The opening and closing text of the untrusted-data fence (`security.fence`)
    around a result of the tool `tool_name`, or None when layer b is off. It depends on
    the name only, not on the tool list: whether a result is trusted is settled by the
    caller (the turn loop, when the tool ran), and a tool that has left the list since
    still gets its untrusted result fenced.

    Why the fence is stored with the result and not made when the request for the
    model is built: the fence carries a random marker (so text inside it cannot fake
    the closing line), and a request has to come out the same every time it is built.
    Making the fence once, when the result arrives, keeps both. It also means an old
    result keeps the fence it was first shown with if the wording changes later. What
    is rendered more than once gives the marker (`security.nonce_of` its text).
    """
    if not security.LAYER_B:
        return None
    wrapped = security.fence(tool_name, _RESULT_GOES_HERE, nonce)
    opening, found, closing = wrapped.partition(_RESULT_GOES_HERE)
    if not found or _RESULT_GOES_HERE in closing:
        raise RecordError(
            "security.fence no longer puts a result between one opening and one "
            "closing text; fence_for has to change with it"
        )
    return [opening, closing]


def _request_rows(db: sqlite3.Connection, thread_id: str) -> sqlite3.Cursor:
    """The thread's assistant entries, newest first."""
    return db.execute(
        "SELECT id, turn_id, payload FROM thread_entries "
        "WHERE thread_id = ? AND kind = 'assistant' ORDER BY id DESC",
        (thread_id,),
    )


def _find_request(
    db: sqlite3.Connection, thread_id: str, request_id: str
) -> tuple[sqlite3.Row, dict] | None:
    """The assistant entry that made `request_id`, and the request itself."""
    for row in _request_rows(db, thread_id):
        for request in json.loads(row["payload"])["requests"]:
            if request["id"] == request_id:
                return row, request
    return None


def _last_spoken_id(db: sqlite3.Connection, thread_id: str) -> int:
    """The id of the thread's newest user or assistant entry (0 if there is none)."""
    row = db.execute(
        "SELECT MAX(id) AS id FROM thread_entries "
        "WHERE thread_id = ? AND kind IN ('user', 'assistant')",
        (thread_id,),
    ).fetchone()
    return row["id"] or 0


def append_tool_result(
    thread_id: str,
    request_id: str,
    result: str,
    *,
    trusted: bool,
    is_error: bool = False,
    ms: int | None = None,
    now: str | None = None,
    db_path: Path = APP_DB_PATH,
) -> Entry:
    """Record the result of one tool request, in full.

    Also the way to record that a request did NOT run: the user declined it, a guard
    refused it, the turn was cancelled first. `result` then says so and `ms` stays None.

    The tool's name and the turn come from the request; the fence names the tool as
    the model asked for it. `trusted` is False when the
    result holds text written by somebody other than the user (a web page, an email, a
    document): such a result gets the fence `security.fence` gives it, made
    once, here (see `fence_for`). A tool that reads text written by others (its
    `outside_text`) can not be recorded as trusted.

    Refused, loudly: a request id this thread never made; a request that already has
    its result (each request ends with exactly one); and a request whose reply is no
    longer the end of the conversation.
    """
    with store.connect(db_path) as db:
        db.execute("BEGIN IMMEDIATE")  # check and add as one step
        found = _find_request(db, thread_id, request_id)
        if found is None:
            raise RecordError(
                f"thread {thread_id!r} has no tool request {request_id!r}"
            )
        asked, request = found
        if asked["id"] != _last_spoken_id(db, thread_id):
            raise RecordError(
                f"request {request_id!r} can no longer get a result: the conversation "
                "has moved on since the reply that made it"
            )
        answered = db.execute(
            "SELECT 1 FROM thread_entries WHERE thread_id = ? AND kind = 'tool' "
            "AND id > ? AND json_extract(payload, '$.request_id') = ?",
            (thread_id, asked["id"], request_id),
        ).fetchone()
        if answered:
            raise RecordError(f"request {request_id!r} already has its result")
        name = request["name"]
        tool = registry.get(name)
        if trusted and tool is not None and tool.outside_text:
            raise RecordError(
                f"{name!r} reads text written by others (its outside_text); "
                "its result can not be recorded as trusted"
            )
        payload = {
            "request_id": request_id,
            "tool_name": name,
            "result": result,
            "trusted": trusted,
            "fence": None if trusted else fence_for(builder.as_said(request)[0]),
            "is_error": is_error,
            "ms": ms,
        }
        return _insert(db, thread_id, asked["turn_id"], TOOL, payload, now or _now())


def append_note(
    thread_id: str,
    turn_id: str | None,
    what: str,
    data: dict | None = None,
    *,
    existing: bool = False,
    now: str | None = None,
    db_path: Path = APP_DB_PATH,
) -> Entry:
    """Record something the system did. `turn_id` is the turn it belongs to, or None.
    With `existing`, only in a thread that is still there (`_existing`).

    Notes the context builder acts on, and what is checked for them here:

    * ``summary`` ``{"text", "through"}``: entries up to and including id `through` are
      from now on shown as this text. `through` must be an entry of this thread, and
      not earlier than the previous summary's.
    * ``shortened`` ``{"through"}``: tool results, and what was on the screen, up to and
      including id `through` are from now on shown in short form. `through` must be an
      entry of this thread.
    * ``approval_requested`` / ``approval_granted`` / ``approval_denied``
      ``{"request_id"}``: the request must be one this thread made, have no result,
      and its reply must still be the end of the conversation. It is asked about at
      most once, and a decision needs that question and is recorded at most once
      (`_check_approval_note`).

    Any other `what` is stored as given.
    """
    payload = {"what": what, "data": {} if data is None else data}
    with store.connect(db_path) as db:
        db.execute("BEGIN IMMEDIATE")  # check and add as one step
        if existing:
            _existing(db, thread_id)
        validate_payload(NOTE, payload)
        if what in ("summary", "shortened"):
            through = payload["data"]["through"]
            exists = db.execute(
                "SELECT 1 FROM thread_entries WHERE thread_id = ? AND id = ?",
                (thread_id, through),
            ).fetchone()
            if not exists:
                raise RecordError(
                    f"a {what} note can only reach back to an entry of its thread; "
                    f"{through} is not one"
                )
        if what == "summary":
            previous = _latest_note(db, thread_id, "summary")
            if previous and previous.payload["data"]["through"] > through:
                raise RecordError(
                    "a summary can not cover less than the summary before it"
                )
        if what in _APPROVAL_NOTES:
            _check_approval_note(db, thread_id, what, payload["data"]["request_id"])
        return _insert(db, thread_id, turn_id, NOTE, payload, now or _now())


def _check_approval_note(
    db: sqlite3.Connection, thread_id: str, what: str, request_id: str
) -> None:
    """A decision is taken exactly once, and only while it can still matter.

    The question (``approval_requested``) is asked once, of a request that has no
    result, while the reply that made it is still the end of the conversation. The
    answer (``approval_granted`` / ``approval_denied``) is recorded once, for a request
    that was asked about, has no result and whose reply is still the end. Because the
    turn engine writes the answer before it runs anything, a second answer to the same
    question (a double click, two windows, a retry after a restart) is refused here,
    inside the same transaction as the write, before the tool can run a second time.
    """
    found = _find_request(db, thread_id, request_id)
    if found is None:
        raise RecordError(f"thread {thread_id!r} has no tool request {request_id!r}")
    asked, _ = found
    if asked["id"] != _last_spoken_id(db, thread_id):
        raise RecordError(
            f"a {what} note for {request_id!r} comes too late: the conversation has "
            "moved on since the reply that made the request"
        )
    answered = db.execute(
        "SELECT 1 FROM thread_entries WHERE thread_id = ? AND kind = 'tool' "
        "AND id > ? AND json_extract(payload, '$.request_id') = ?",
        (thread_id, asked["id"], request_id),
    ).fetchone()
    if answered:
        raise RecordError(f"request {request_id!r} already has its result")
    noted = {
        row[0]
        for row in db.execute(
            "SELECT json_extract(payload, '$.what') FROM thread_entries "
            "WHERE thread_id = ? AND kind = 'note' AND id > ? "
            "AND json_extract(payload, '$.data.request_id') = ?",
            (thread_id, asked["id"], request_id),
        )
    }
    if what == "approval_requested":
        if "approval_requested" in noted:
            raise RecordError(f"approval for {request_id!r} was already asked for")
        return
    if "approval_requested" not in noted:
        raise RecordError(f"approval for {request_id!r} was never asked for")
    if noted & {"approval_granted", "approval_denied"}:
        raise RecordError(f"request {request_id!r} has already been decided")


# ---------- reading ----------


def entries(
    thread_id: str, *, after: int = 0, db_path: Path = APP_DB_PATH
) -> list[Entry]:
    """The thread's entries in the order they happened; with `after`, only those
    recorded after the entry with that id."""
    with store.connect(db_path) as db:
        return entries_in(db, thread_id, after=after)


def entries_in(db: sqlite3.Connection, thread_id: str, *, after: int) -> list[Entry]:
    """`entries`, on an open connection."""
    rows = db.execute(
        "SELECT * FROM thread_entries WHERE thread_id = ? AND id > ? ORDER BY id",
        (thread_id, after),
    ).fetchall()
    return [_entry(row) for row in rows]


def turn_entries(
    thread_id: str, turn_id: str, *, db_path: Path = APP_DB_PATH
) -> list[Entry]:
    """The entries of one turn, in order."""
    with store.connect(db_path) as db:
        rows = db.execute(
            "SELECT * FROM thread_entries WHERE thread_id = ? AND turn_id = ? "
            "ORDER BY id",
            (thread_id, turn_id),
        ).fetchall()
        return [_entry(row) for row in rows]


def messages(thread_id: str, *, db_path: Path = APP_DB_PATH) -> list[store.Message]:
    """What the user and the assistant said in the thread, in order: every user message,
    and every reply whose text is not empty, as `store.Message` (its `id` is the entry's).

    Tool results and notes are never in it. A tool result can hold text written by
    strangers (a web page, an email), and this list is what the retirement recap and the
    memory distiller read. A reply that only asked for a tool has no text and is left out.
    A reply that was stopped counts as far as it reached the user (`interrupted_after`)
    and no further: what the user never saw was not said. A message's pictures are
    each a marker after its text (`attachments.plain`), never their bytes. `own` is the
    message without the long texts the person pasted into it.
    """
    with store.connect(db_path) as db:
        rows = db.execute(
            "SELECT id, thread_id, kind, created_at, "
            "json_extract(payload, '$.text') AS text, "
            "json_extract(payload, '$.interrupted_after') AS reached, "
            "json_extract(payload, '$.attachments') AS attached, "
            "json_extract(payload, '$.pasted') AS pasted "
            "FROM thread_entries "
            "WHERE thread_id = ? AND kind IN ('user', 'assistant') ORDER BY id",
            (thread_id,),
        ).fetchall()
    said = []
    for row in rows:
        text = row["text"]
        if row["kind"] == ASSISTANT and row["reached"] is not None:
            text = text[: row["reached"]]
        if row["attached"] is not None:
            text = files.plain(text, json.loads(row["attached"]))
        pasted = json.loads(row["pasted"] or "[]")
        own = notes.own_words(text, pasted) if notes.of_others(pasted) else text
        if row["kind"] == USER or text:
            said.append(
                store.Message(
                    id=row["id"],
                    thread_id=row["thread_id"],
                    role=row["kind"],
                    content=text,
                    created_at=row["created_at"],
                    own=own,
                )
            )
    return said


def stats(thread_id: str, *, db_path: Path = APP_DB_PATH) -> dict:
    """How big the thread is, as ``{"context_tokens", "turns", "summaries"}``:
    `context_tokens` is ``tokens_read + tokens_written`` of its most recent reply that
    carries the model server's counts (None when none does), `turns` how many messages
    the user has sent, `summaries` how many ``summary`` notes it holds."""
    with store.connect(db_path) as db:
        latest = db.execute(
            "SELECT json_extract(payload, '$.tokens_read') AS read, "
            "json_extract(payload, '$.tokens_written') AS written "
            "FROM thread_entries WHERE thread_id = ? AND kind = 'assistant' "
            "AND json_extract(payload, '$.tokens_read') IS NOT NULL "
            "ORDER BY id DESC LIMIT 1",
            (thread_id,),
        ).fetchone()
        counts = db.execute(
            "SELECT COUNT(*) FILTER (WHERE kind = 'user') AS turns, "
            "COUNT(*) FILTER (WHERE kind = 'note' "
            "AND json_extract(payload, '$.what') = 'summary') AS summaries "
            "FROM thread_entries WHERE thread_id = ?",
            (thread_id,),
        ).fetchone()
    return {
        "context_tokens": (
            None if latest is None else latest["read"] + (latest["written"] or 0)
        ),
        "turns": counts["turns"],
        "summaries": counts["summaries"],
    }


def _latest_note(db: sqlite3.Connection, thread_id: str, what: str) -> Entry | None:
    row = db.execute(
        "SELECT * FROM thread_entries WHERE thread_id = ? AND kind = 'note' "
        "AND json_extract(payload, '$.what') = ? ORDER BY id DESC LIMIT 1",
        (thread_id, what),
    ).fetchone()
    return _entry(row) if row else None


def latest_note(
    thread_id: str, what: str, *, db_path: Path = APP_DB_PATH
) -> Entry | None:
    """The thread's most recent note named `what`, or None."""
    with store.connect(db_path) as db:
        return _latest_note(db, thread_id, what)


def unanswered_requests(
    thread_id: str, *, db_path: Path = APP_DB_PATH
) -> list[ToolRequest]:
    """Every tool request of the thread that has no result, in the order they were
    made. The ones with `still_open` set can still get one (see `ToolRequest`): after a
    restart these are the requests waiting for approval, or left behind by a turn that
    was cut short."""
    with store.connect(db_path) as db:
        answered = {
            row[0]
            for row in db.execute(
                "SELECT json_extract(payload, '$.request_id') FROM thread_entries "
                "WHERE thread_id = ? AND kind = 'tool'",
                (thread_id,),
            )
        }
        end = _last_spoken_id(db, thread_id)
        return [
            ToolRequest(
                request=request,
                entry_id=row["id"],
                turn_id=row["turn_id"],
                still_open=row["id"] == end,
            )
            for row in reversed(_request_rows(db, thread_id).fetchall())
            for request in json.loads(row["payload"])["requests"]
            if request["id"] not in answered
        ]


# ---------- removal ----------


def delete_thread(thread_id: str, *, db_path: Path = APP_DB_PATH) -> int:
    """Remove every entry of one thread, and nothing else. Returns how many there
    were. A whole thread leaves the record here, when the owner's delete rule expires
    a thread's text (`store.delete_thread_content`), and when the user deletes a chat
    (`store.delete_chat`); a single turn when its message is taken back
    (`take_back.erase`). An entry is never changed."""
    with store.connect(db_path) as db:
        cur = db.execute("DELETE FROM thread_entries WHERE thread_id = ?", (thread_id,))
        return cur.rowcount
