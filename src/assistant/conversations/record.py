"""The thread record: the one account of what happened in a conversation.

A thread is a list of entries in the order they happened. Entries are only ever added.
What the model is shown is built from this list (see `assistant.context.builder`), so
the list has to hold everything the assistant did, not only what it said: the tools it
asked for and what each one returned. A history that keeps the sentences and drops the
tool use teaches the model to answer a request to act with a sentence.

Four kinds of entry, the same four things a chat model's own conversation format has:

``user``
    ``{"text", "surface"}``. `surface` is where the message came from ("gui", "cli",
    "voice", ...): any non-empty string.

``assistant``
    ``{"text", "requests", "stop_reason", "tokens_read", "tokens_written",
    "interrupted_after"}``. One reply of the model. `text` is the visible text.
    `requests` are the tools it asked for, each ``{"id", "name", "arguments"}``; the
    record assigns the id. `tokens_read` and `tokens_written` are the model server's own
    counts for the call that produced this reply (None when it did not report them).
    `interrupted_after` is None when the reply reached the user in full, otherwise the
    number of characters of `text` that had reached the user when it was stopped.

``tool``
    ``{"request_id", "tool_name", "result", "trusted", "fence", "is_error", "ms"}``. The
    result of one request, in full, however long. A request that was declined, or that a
    guard refused, gets a result saying so: a request never has more than one result.
    `ms` is how long the tool ran (None when it did not run). `fence` is described at
    `fence_for`.

``note``
    ``{"what", "data"}``. Something the system did. One shape for all of them: a name
    and an object. Known today: ``summary`` (``text``, ``through``), ``cleared``
    (``through``), ``approval_requested`` / ``approval_granted`` / ``approval_denied``
    (``request_id``), ``cancelled``, and ``migrated`` (written by the migration below).
    A name this module has never heard of is stored as it is, so a new note needs no
    change here.

Three rules about order are checked when an entry is added, because the context builder's
guarantees and the turn engine's approvals rest on them:

* A result is recorded only while the reply that asked for it is still the end of the
  conversation (nothing but results and notes after it). Once the conversation has
  moved on, an unanswered request stays unanswered for good, so what the model was
  shown in its place never has to be rewritten later.
* A ``summary`` or ``cleared`` note can only reach back over entries that exist. It can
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
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from ..agent import security
from ..storage import APP_DB_PATH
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

    id: str
    name: str
    arguments: dict
    entry_id: int
    turn_id: str
    still_open: bool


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

# What the data of a known note must hold. It may hold more; a note that is not listed
# here may hold anything.
_NOTE_DATA: dict[str, dict[str, _Check]] = {
    "summary": {"text": _NAME, "through": _ENTRY_ID},
    "cleared": {"through": _ENTRY_ID},
    "approval_requested": {"request_id": _NAME},
    "approval_granted": {"request_id": _NAME},
    "approval_denied": {"request_id": _NAME},
    "cancelled": {},
    "migrated": {"through_message": _COUNT},
}
_APPROVAL_NOTES = ("approval_requested", "approval_granted", "approval_denied")


def _check_fields(
    where: str, value: object, fields: dict[str, _Check], *, exact: bool = True
) -> None:
    if not isinstance(value, dict):
        raise RecordError(f"{where} must be an object, got {type(value).__name__}")
    missing = sorted(fields.keys() - value.keys())
    if missing:
        raise RecordError(f"{where} is missing {missing}")
    unknown = sorted(str(key) for key in value.keys() - fields.keys())
    if exact and unknown:
        raise RecordError(f"{where} has fields it should not have: {unknown}")
    for name, (test, what) in fields.items():
        if not test(value[name]):
            got = type(value[name]).__name__
            raise RecordError(f"{where}.{name} must be {what}, got {got}")


def validate_payload(kind: str, payload: dict) -> None:
    """Raise `RecordError` unless `payload` is what an entry of `kind` holds: exactly
    the fields listed in the module docstring, each of the right type. Every entry
    passes through here on its way in, so a reader of the record (the context builder
    first of all) never has to defend against a half-shaped entry."""
    if kind not in KINDS:
        raise RecordError(f"kind must be one of {KINDS}, got {kind!r}")
    _check_fields(f"a {kind} payload", payload, _FIELDS[kind])
    if kind == ASSISTANT:
        for request in payload["requests"]:
            _check_fields("a tool request", request, _REQUEST_FIELDS)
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


# ---------- adding entries ----------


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
    now: str | None = None,
    db_path: Path = APP_DB_PATH,
) -> Entry:
    """Record a message from the user. `turn_id` is the id of the turn it starts
    (`new_turn_id()`); `surface` is where it came from. The thread's index row is
    brought up to date in the same transaction (`store.message_added`)."""
    stamp = now or _now()
    with store.connect(db_path) as db:
        entry = _insert(
            db, thread_id, turn_id, USER, {"text": text, "surface": surface}, stamp
        )
        store.message_added(db, thread_id, USER, text, stamp)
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
    now: str | None = None,
    db_path: Path = APP_DB_PATH,
) -> Entry:
    """Record one reply of the model.

    `requests` are the tools it asked for, in the order it asked, each
    ``{"name": ..., "arguments": {...}}``. The record gives each one an id,
    ``<turn_id>:<n>`` with `n` counting the turn's requests from 1, and returns the
    entry so the caller can read those ids back (`entry.payload["requests"]`). A result
    is later recorded against that id.

    `stop_reason`, `tokens_read` and `tokens_written` are what the model server reported
    for the call. `interrupted_after` is None when the whole reply reached the user;
    when the reply was stopped, it is how many characters of `text` had reached them.

    The thread's index row is brought up to date in the same transaction
    (`store.message_added`).
    """
    stamp = now or _now()
    with store.connect(db_path) as db:
        db.execute("BEGIN IMMEDIATE")  # number the requests and add them as one step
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
            _check_fields(
                "a tool request",
                request,
                {name: _REQUEST_FIELDS[name] for name in ("name", "arguments")},
            )
            numbered.append({"id": f"{turn_id}:{already + offset}", **request})
        payload = {
            "text": text,
            "requests": numbered,
            "stop_reason": stop_reason,
            "tokens_read": tokens_read,
            "tokens_written": tokens_written,
            "interrupted_after": interrupted_after,
        }
        entry = _insert(db, thread_id, turn_id, ASSISTANT, payload, stamp)
        store.message_added(db, thread_id, ASSISTANT, text, stamp)
        return entry


_RESULT_GOES_HERE = "\x00the result goes here\x00"


def fence_for(tool_name: str) -> list[str] | None:
    """The opening and closing text `security.wrap_untrusted` puts around a result of
    `tool_name`, or None when it leaves such a result as it is.

    Why the fence is stored with the result and not made when the request for the
    model is built: the fence carries a random marker (so text inside it cannot fake
    the closing line), and a request has to come out the same every time it is built.
    Making the fence once, when the result arrives, keeps both. It also means an old
    result keeps the fence it was first shown with if the wording changes later.
    """
    wrapped = security.wrap_untrusted(tool_name, _RESULT_GOES_HERE)
    if wrapped == _RESULT_GOES_HERE:
        return None
    opening, found, closing = wrapped.partition(_RESULT_GOES_HERE)
    if not found or _RESULT_GOES_HERE in closing:
        raise RecordError(
            "security.wrap_untrusted no longer puts a result between one opening and "
            "one closing text; fence_for has to change with it"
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

    The tool's name and the turn come from the request. `trusted` is False when the
    result holds text written by somebody other than the user (a web page, an email, a
    document): such a result gets the fence `security.wrap_untrusted` gives it, made
    once, here (see `fence_for`). A tool on `security.UNTRUSTED_READERS` can not be
    recorded as trusted.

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
        if trusted and name in security.UNTRUSTED_READERS:
            raise RecordError(
                f"{name!r} reads text written by others (security.UNTRUSTED_READERS); "
                "its result can not be recorded as trusted"
            )
        payload = {
            "request_id": request_id,
            "tool_name": name,
            "result": result,
            "trusted": trusted,
            "fence": None if trusted else fence_for(name),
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
    now: str | None = None,
    db_path: Path = APP_DB_PATH,
) -> Entry:
    """Record something the system did. `turn_id` is the turn it belongs to, or None.

    Notes the context builder acts on, and what is checked for them here:

    * ``summary`` ``{"text", "through"}``: entries up to and including id `through` are
      from now on shown as this text. `through` must be an entry of this thread, and
      not earlier than the previous summary's.
    * ``cleared`` ``{"through"}``: tool results up to and including id `through` are
      from now on shown in short form. `through` must be an entry of this thread.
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
        validate_payload(NOTE, payload)
        if what in ("summary", "cleared"):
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
    and no further: what the user never saw was not said.
    """
    with store.connect(db_path) as db:
        rows = db.execute(
            "SELECT id, thread_id, kind, created_at, "
            "json_extract(payload, '$.text') AS text, "
            "json_extract(payload, '$.interrupted_after') AS reached "
            "FROM thread_entries "
            "WHERE thread_id = ? AND kind IN ('user', 'assistant') ORDER BY id",
            (thread_id,),
        ).fetchall()
    said = []
    for row in rows:
        text = row["text"]
        if row["kind"] == ASSISTANT and row["reached"] is not None:
            text = text[: row["reached"]]
        if row["kind"] == USER or text:
            said.append(
                store.Message(
                    id=row["id"],
                    thread_id=row["thread_id"],
                    role=row["kind"],
                    content=text,
                    created_at=row["created_at"],
                )
            )
    return said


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
                id=request["id"],
                name=request["name"],
                arguments=request["arguments"],
                entry_id=row["id"],
                turn_id=row["turn_id"],
                still_open=row["id"] == end,
            )
            for row in reversed(_request_rows(db, thread_id).fetchall())
            for request in json.loads(row["payload"])["requests"]
            if request["id"] not in answered
        ]


# ---------- removal: whole threads only ----------


def delete_thread(thread_id: str, *, db_path: Path = APP_DB_PATH) -> int:
    """Remove every entry of one thread, and nothing else. Returns how many there
    were. Entries leave the record only a whole thread at a time: here, and when the
    owner's delete rule expires a thread's text (`store.delete_thread_content`). A
    single entry can be neither changed nor removed."""
    with store.connect(db_path) as db:
        cur = db.execute("DELETE FROM thread_entries WHERE thread_id = ?", (thread_id,))
        return cur.rowcount


# ---------- bringing over the old stored messages ----------

SKIPPED_ALREADY_COPIED = "copied by an earlier run"
SKIPPED_UNKNOWN_ROLE = "role is neither user nor assistant"
SKIPPED_MALFORMED = "no thread id, or text or time that is not a string"
SKIPPED_THREAD_CARRIED_ON = "its thread already has newer entries in the record"


@dataclass
class MigrationReport:
    """What `migrate_conversation_messages` did."""

    threads: int = 0  # threads that have messages in the old table
    threads_copied_into: int = 0  # ...of which this run added entries to
    messages: int = 0  # messages in the old table
    copied: int = 0  # ...of which this run copied
    turns: int = 0  # turn ids this run generated
    skipped: dict[str, int] = field(default_factory=dict)  # why -> how many

    def skip(self, why: str) -> None:
        self.skipped[why] = self.skipped.get(why, 0) + 1

    def __str__(self) -> str:
        skipped = "; ".join(f"{n} skipped ({why})" for why, n in self.skipped.items())
        return (
            f"{self.messages} messages in {self.threads} threads: {self.copied} copied "
            f"into {self.threads_copied_into} threads as {self.turns} turns"
            + (f"; {skipped}" if skipped else "")
        )


def migrate_conversation_messages(
    *, surface: str = "gui", now: str | None = None, db_path: Path = APP_DB_PATH
) -> MigrationReport:
    """Copy the old `conversation_messages` rows into the record as ``user`` and
    ``assistant`` entries, and say what was done.

    * Nothing is lost or reordered: every user and assistant message becomes one entry
      with the same text and the same time, in the old order. A row that is neither (or
      that is not text at all) is left out and counted in the report with the reason.
    * A user message and the assistant message right after it share one turn id,
      ``migrated-<id of the user message>``. An assistant message with no user message
      right before it gets a turn of its own.
    * The old table is only read. It is not changed and not removed.
    * Running it again adds nothing. Each thread gets a ``migrated`` note holding the id
      of the last old message copied, and a later run copies only messages after that
      one (so it also picks up messages the old code stored in the meantime).
    * It only ever adds to the end of a thread, so it never adds to a thread whose
      record has other entries at its end (the thread was already used through the
      record): the old messages would land after newer ones. They are left where they
      are and counted in the report.
    * All of it happens in one transaction: a failure part-way leaves no half-copied
      thread behind.

    The old table never said which surface a message came from; the GUI was its only
    writer, hence the default `surface`. Old replies carry no tool requests and no
    token counts, because the old table never had them.
    """
    report = MigrationReport()
    stamp = now or _now()
    with store.connect(db_path) as db:
        has_old_table = db.execute(
            "SELECT 1 FROM sqlite_master "
            "WHERE type = 'table' AND name = 'conversation_messages'"
        ).fetchone()
        if not has_old_table:
            return report
        db.execute("BEGIN IMMEDIATE")
        # Per thread: the last old id an earlier run copied; whether the record has
        # gone on since; the last old id and how many this run copied; and the turn of
        # a user message that is still waiting for its reply.
        copied_through: dict[str, int] = {}
        carried_on: dict[str, bool] = {}
        last_copied: dict[str, int] = {}
        copied_here: dict[str, int] = {}
        open_turn: dict[str, str | None] = {}
        rows = db.execute(
            "SELECT id, thread_id, role, content, created_at "
            "FROM conversation_messages ORDER BY id"
        ).fetchall()
        for row in rows:
            report.messages += 1
            thread_id = row["thread_id"]
            if not (
                _is_id(thread_id)
                and isinstance(row["content"], str)
                and isinstance(row["created_at"], str)
            ):
                report.skip(SKIPPED_MALFORMED)
                continue
            if thread_id not in copied_through:
                done = _latest_note(db, thread_id, "migrated")
                copied_through[thread_id] = (
                    done.payload["data"]["through_message"] if done else 0
                )
                newest = db.execute(
                    "SELECT MAX(id) AS id FROM thread_entries WHERE thread_id = ?",
                    (thread_id,),
                ).fetchone()["id"]
                carried_on[thread_id] = newest != (done.id if done else None)
                report.threads += 1
            if row["role"] not in (USER, ASSISTANT):
                report.skip(SKIPPED_UNKNOWN_ROLE)
                continue
            # The turn id depends only on the old rows, so a later run pairs a reply
            # with its user message even when the two were copied by different runs.
            starts_turn = row["role"] == USER or open_turn.get(thread_id) is None
            turn_id = f"migrated-{row['id']}" if starts_turn else open_turn[thread_id]
            open_turn[thread_id] = turn_id if row["role"] == USER else None
            if row["id"] <= copied_through[thread_id]:
                report.skip(SKIPPED_ALREADY_COPIED)
                continue
            if carried_on[thread_id]:
                report.skip(SKIPPED_THREAD_CARRIED_ON)
                continue
            if row["role"] == USER:
                payload = {"text": row["content"], "surface": surface}
            else:
                payload = {
                    "text": row["content"],
                    "requests": [],
                    "stop_reason": None,
                    "tokens_read": None,
                    "tokens_written": None,
                    "interrupted_after": None,
                }
            _insert(db, thread_id, turn_id, row["role"], payload, row["created_at"])
            report.copied += 1
            if starts_turn:
                report.turns += 1
            last_copied[thread_id] = row["id"]
            copied_here[thread_id] = copied_here.get(thread_id, 0) + 1
        for thread_id, through_message in last_copied.items():
            data = {
                "from": "conversation_messages",
                "through_message": through_message,
                "copied": copied_here[thread_id],
            }
            _insert(
                db, thread_id, None, NOTE, {"what": "migrated", "data": data}, stamp
            )
        report.threads_copied_into = len(last_copied)
    return report
