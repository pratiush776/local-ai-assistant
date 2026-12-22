"""What the turn engine (`assistant.agent.engine`) and what Splash was shown
(`assistant.agent.snapshot`) both need of a chat before they record something new in
it: the lock held by whatever writes a step into the chat (a part of a turn, a
summary's note), whether a question waits in it, and the results that settle the
requests an earlier turn left open (`settle_earlier`). Both import this module; it
imports neither.
"""

import json
import threading
from pathlib import Path

from assistant import volatile
from assistant.context import builder
from assistant.conversations import record
from assistant.tools import registry

# ---------- what a request an earlier turn left open is answered with ----------

NOT_RUN_MOVED_ON = (
    "Not run: the user sent a new message before this request was settled."
)
# The request was waiting for the user's decision, and the user sent a new message
# instead. The model reads its own request again in full beside one instruction: on the
# owner's "at four ... actually, five" it then asked again with only the time changed in
# 27 of 30 tries (16 of 30 with the plain sentence above; a shorter form did worse), and
# a change of subject was never taken for a correction.
NOT_DECIDED = (
    "Not run. The request was {request}, and the user answered with a new message "
    "instead of deciding. If that message corrects the request, ask again with the "
    "same arguments, changing only what the user corrected. If it asks for something "
    "else, do that instead."
)
# A request approved and started whose result was never recorded (the process stopped
# between the decision and the result): it may have run.
UNCERTAIN_AFTER_APPROVAL = (
    "This was approved and started, but its result was not recorded: it may or may "
    "not have run. Check before doing it again."
)

# ---------- one lock per chat ----------

# One lock per thread id: held by the part of a turn running on that thread, and by
# code that records a step in it between turns.
_thread_locks: dict[str, threading.Lock] = {}
_thread_locks_lock = threading.Lock()


def thread_lock(thread_id: str) -> threading.Lock:
    if privacy := volatile.current.get():
        return privacy.thread_lock
    with _thread_locks_lock:
        return _thread_locks.setdefault(thread_id, threading.Lock())


# ---------- the questions waiting, and the requests left open ----------


def undecided(thread_id: str, waiting: record.ToolRequest, db_path: Path) -> bool:
    """Approval was asked for `waiting` and not yet given or refused."""
    notes = {
        e.payload["what"]
        for e in record.turn_entries(thread_id, waiting.turn_id, db_path=db_path)
        if e.kind == "note" and e.payload["data"].get("request_id") == waiting.id
    }
    return "approval_requested" in notes and not (
        {"approval_granted", "approval_denied"} & notes
    )


def question_waits(thread_id: str, db_path: Path) -> bool:
    """Whether a request of the thread waits for the user's decision (approval asked,
    not given or refused, no result, its reply still the end of the conversation):
    exactly when the engine's `pending_approval` names one."""
    return any(
        waiting.still_open and undecided(thread_id, waiting, db_path)
        for waiting in record.unanswered_requests(thread_id, db_path=db_path)
    )


def trusted(name: str) -> bool:
    """Whether a result of the tool `name` may be recorded as trusted: the tool is
    unknown, or it does not read text written by others."""
    tool = registry.get(name)
    return tool is None or not tool.outside_text


def _as_asked(name: str, arguments: dict) -> str:
    """A request on one line, `name(key="value", ...)`, as the model is shown it again.
    A value too long to repeat is pointed at where it stands in full, in the request
    itself just above."""

    def shown(value: object) -> str:
        text = json.dumps(value, ensure_ascii=False)
        return text if len(text) <= 200 else '"(as in the request above)"'

    given = ", ".join(f"{key}={shown(value)}" for key, value in arguments.items())
    return f"{name}({given})"


def settle_earlier(thread_id: str, db_path: Path) -> None:
    """D3 step 1. A request left open by an earlier turn (it was waiting for
    approval, or that turn was cut short) gets a result saying it was not run, before
    anything else: the record accepts no result once the conversation moves on, and
    the model must never read a request without one. One that was waiting for the
    user's decision is given back in full with what to do about the new message
    (`NOT_DECIDED`): the message may be a correction of it. One that was approved has no
    result because the process stopped between the decision and the result: it may
    have run, and its result says so (`UNCERTAIN_AFTER_APPROVAL`). If that left the
    earlier turn without its ``cleared`` note, it gets one now, as if it had ended
    normally, so none of its results (a stranger's text least of all) stays in full.

    The note stops before the results written here. They are written for the turn
    that is starting, which has to read them whole (a short form keeps the first
    characters only, and would cut the instruction off a longer request), and they
    are closed with that turn, like its own results."""
    reach = record.entries(thread_id, db_path=db_path)
    for waiting in record.unanswered_requests(thread_id, db_path=db_path):
        if waiting.still_open:
            approved = any(
                e.kind == "note"
                and e.payload["what"] == "approval_granted"
                and e.payload["data"].get("request_id") == waiting.id
                for e in record.turn_entries(
                    thread_id, waiting.turn_id, db_path=db_path
                )
            )
            if approved:
                said = UNCERTAIN_AFTER_APPROVAL
            elif undecided(thread_id, waiting, db_path):
                request = _as_asked(*builder.as_said(waiting.request))
                said = NOT_DECIDED.format(request=request)
            else:
                said = NOT_RUN_MOVED_ON
            record.append_tool_result(
                thread_id,
                waiting.id,
                said,
                trusted=trusted(waiting.name),
                is_error=True,
                db_path=db_path,
            )
    entries = record.entries(thread_id, db_path=db_path)
    cleared = max(
        (
            e.payload["data"]["through"]
            for e in entries
            if e.kind == "note" and e.payload["what"] == "cleared"
        ),
        default=0,
    )
    if any(e.kind == "tool" and e.id > cleared for e in entries):
        record.append_note(
            thread_id,
            entries[-1].turn_id,
            "cleared",
            {"through": reach[-1].id},
            db_path=db_path,
        )
