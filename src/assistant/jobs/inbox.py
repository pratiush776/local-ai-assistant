"""What the Inbox shows, read from the record alone: the threads background jobs
started (`items`), and the user's decision on a write one of them waits on (`decide`).

An item holds structural facts (what waits, what was decided and what came of it, what
the latest turn showed, how it stopped); the surface decides how to word them.
"""

from dataclasses import dataclass
from pathlib import Path

from .. import surface
from ..agent import engine
from ..conversations import record, store
from ..storage import APP_DB_PATH

# The note kinds that carry an item's origin, surfaced as `about`. A suggestion's is the
# email it came from; a harvest ask's is the conversation and the sentence it came from.
_ORIGIN_NOTES = ("suggestion", "people_harvest")


@dataclass(frozen=True)
class Item:
    """One job thread as the Inbox shows it.

    `waiting` is `engine.pending_approval`: the decision asked of the user, or None.
    `decisions` are the decisions taken in the thread, in order, each ``{"request_id",
    "name", "args", "approved": bool, "result": str | None, "ok": bool | None}``;
    `result` and `ok` are None when the request was approved and no result was
    recorded. `answer` is what the thread's latest turn showed, or "". `stopped` is how
    the latest turn stopped when it did not end naturally (its ``cleared`` note), else
    None. `about` is the item's origin, or {}: for a suggestion, the email it came from
    (``email_id``, ``evidence``); for a harvest ask, the conversation and the user's own
    sentence it came from (``source_thread``, ``subject``, ``note``, ``evidence``,
    ``tainted``). A surface keys on `job_id` to read it."""

    thread_id: str
    job_id: str
    title: str
    created_at: str
    last_at: str
    waiting: dict | None
    decisions: list[dict]
    answer: str
    stopped: str | None
    about: dict


def _ok(result: dict) -> bool:
    """False when the loop recorded the result as an error: a tool that failed, or a
    request that was refused or that the turn stopped before it ran."""
    return not result["is_error"]


def _item(thread: store.Thread, db_path: Path) -> Item:
    entries = record.entries(thread.thread_id, db_path=db_path)
    asked = {
        r["id"]: r
        for e in entries
        if e.kind == "assistant"
        for r in e.payload["requests"]
    }
    results = {e.payload["request_id"]: e.payload for e in entries if e.kind == "tool"}
    notes = [e for e in entries if e.kind == "note"]
    decisions = []
    for note in notes:
        what = note.payload["what"]
        if what not in ("approval_granted", "approval_denied"):
            continue
        request_id = note.payload["data"]["request_id"]
        result = results.get(request_id)
        decisions.append(
            {
                "request_id": request_id,
                "name": asked[request_id]["name"],
                "args": asked[request_id]["arguments"],
                "approved": what == "approval_granted",
                "result": None if result is None else result["result"],
                "ok": None if result is None else _ok(result),
            }
        )
    latest = next((e.turn_id for e in reversed(entries) if e.kind == "user"), None)
    stopped = [
        n.payload["data"]["stopped"]
        for n in notes
        if n.turn_id == latest
        and n.payload["what"] == "cleared"
        and "stopped" in n.payload["data"]
    ]
    shown = engine.history(thread.thread_id, db_path=db_path)
    about = [n.payload["data"] for n in notes if n.payload["what"] in _ORIGIN_NOTES]
    return Item(
        thread_id=thread.thread_id,
        job_id=thread.job_id or "",
        title=thread.title,
        created_at=thread.created_at,
        last_at=thread.last_message_at,
        waiting=engine.pending_approval(thread.thread_id, db_path=db_path),
        decisions=decisions,
        answer=shown[-1]["content"]
        if shown and shown[-1]["role"] == "assistant"
        else "",
        stopped=stopped[-1] if stopped else None,
        about=about[-1] if about else {},
    )


def items(*, limit: int = 50, db_path: Path = APP_DB_PATH) -> list[Item]:
    """The job threads, newest activity first, at most `limit` of them."""
    return [
        _item(thread, db_path)
        for thread in store.list_threads(jobs=True, limit=limit, db_path=db_path)
    ]


def decide(
    thread_id: str,
    request_id: str,
    approved: bool,
    *,
    settings: engine.Settings = engine.DEFAULTS,
    db_path: Path = APP_DB_PATH,
) -> dict:
    """Give the user's decision on the write `request_id` waits on, and return what
    came of it: ``{"name", "approved", "result", "ok"}`` (`ok` is False for an error
    result). The turn goes on with `engine.resolve_approval`; its events are read up to
    the decided request's result, and the rest (the model's closing sentence) is
    written while nobody waits (`surface.finish_in_background`).

    A request that is no longer waiting raises `engine.ApprovalError`. When the thread
    is still busy with another turn after the wait (`settings.turn_seconds`), nothing is
    decided and ``{"busy": True}`` comes back. `settings` are the limits of the turn's
    continuation."""
    stream = engine.resolve_approval(
        thread_id, request_id, approved, settings=settings, db_path=db_path
    )
    handed_on = False
    try:
        for event in stream:
            if event.kind == "done" and event.data.get("stopped") == "busy":
                return {"busy": True}
            if event.kind == "tool_result":
                # the decided request is the first one resolved
                surface.finish_in_background(stream)
                handed_on = True
                result = next(
                    e.payload
                    for e in record.entries(thread_id, db_path=db_path)
                    if e.kind == "tool" and e.payload["request_id"] == request_id
                )
                return {
                    "name": result["tool_name"],
                    "approved": approved,
                    "result": result["result"],
                    "ok": _ok(result),
                }
        raise RuntimeError(f"the decision on {request_id!r} recorded no result")
    finally:
        if not handed_on:
            stream.close()
