"""What every surface (the window, the command-line chat) shares.

Which loop answers is one setting, read once when this module is imported:
``ASSISTANT_LOOP=engine`` (the default, also when it is absent or empty) is the turn loop
(`agent/engine.py`), which holds the conversation in the thread record;
``ASSISTANT_LOOP=legacy`` is the old path (`respond.py`), kept one switch away while the
loop proves itself.

Besides the switch: the loop's thinking setting for this process (`thinking`,
`settings`), what a surface does when it starts (`start`), reading ahead while nobody
waits (`read_ahead_soon`), letting the loop finish its work after the answer without
anybody waiting on it (`finish_in_background`), reading a turn's events so that Ctrl-C
never lands inside the loop (`follow`), and the paid-model command, which stays on the
old path for now (`ask_paid_model`).
"""

import importlib
import logging
import os
import queue
import threading
from collections.abc import Callable, Iterator
from pathlib import Path

from .agent import engine
from .conversations import record
from .events import Event
from .storage import APP_DB_PATH

log = logging.getLogger(__name__)

# The module, not the function the package rebinds the name `respond` to.
_RESP = importlib.import_module("assistant.respond")

LOOPS = ("engine", "legacy")


def _loop_from(value: str | None) -> str:
    """The loop named by ASSISTANT_LOOP: "engine" when it is absent or empty."""
    chosen = (value or "").strip() or "engine"
    if chosen not in LOOPS:
        raise ValueError(
            f"ASSISTANT_LOOP must be 'engine' or 'legacy', not {value!r} "
            "(leave it unset for 'engine')"
        )
    return chosen


LOOP = _loop_from(os.environ.get("ASSISTANT_LOOP"))

# The turn loop's thinking setting for this process: "off", "low" or "high". Settings
# in the window changes it; it takes effect on the next message.
#
# Off at start, by the owner's rule that thinking is on by default only if the first
# response still comes within the target (0.7 s typical, 1.5 s slow end). Measured on
# this loop: off 0.9 s / 1.9 s; low 3.5 s typical, and a plain writing request thought
# for 44 s before its first word. Low gets more look-ups right (25 of 27 against 42 of
# 54 on the look-up-heavy conversations): it is one click away, and the owner's call.
thinking = "off"

# What the paid-model command adds when its answer could not be kept in the record.
NOT_SAVED = (
    "This answer was not saved to the conversation: the conversation was busy. "
    "The next message will not see it."
)


def settings() -> engine.Settings:
    """The loop's settings for a turn starting now."""
    return engine.Settings(thinking=thinking)


def _in_background(target: Callable, *args) -> None:
    threading.Thread(target=target, args=args, daemon=True).start()


def start(thread_id: str | None = None, *, db_path: Path = APP_DB_PATH) -> None:
    """Called once when a surface starts. Carries the messages the old code stored into
    the record (safe to run every time: a second run adds nothing), says which loop
    answers and where the conversations live, and, on the loop, has the model read
    the part every request begins with and then `thread_id`'s next request
    (`_read_ahead_at_start`) while the surface comes up. It never raises because the
    model server is down: the reading runs on its own thread and fails quietly."""
    report = record.migrate_conversation_messages(db_path=db_path)
    # Messages an earlier start already copied are counted as skipped too: that is
    # every start's normal state, not news.
    left_out = set(report.skipped) - {record.SKIPPED_ALREADY_COPIED}
    if report.copied or left_out:
        log.info("carried the old stored messages into the record: %s", report)
    log.info("answering with the %s loop; conversations in %s", LOOP, db_path)
    if LOOP == "engine":
        _in_background(_read_ahead_at_start, thread_id, settings(), db_path)


def _read_ahead(thread_id: str | None, chosen: engine.Settings, db_path: Path) -> None:
    try:
        engine.read_ahead(thread_id, settings=chosen, db_path=db_path)
    except Exception:
        log.exception("reading ahead failed")


def _read_ahead_at_start(
    thread_id: str | None, chosen: engine.Settings, db_path: Path
) -> None:
    """Start-up reading, one after the other: first the part every request begins with
    (the instruction text and the tool menu), then `thread_id`'s next request. Both are
    needed. The model server can take a request up again only from a point where an
    earlier one ended; a new chat's first request ends right after the common part,
    long before the point a long conversation's read-ahead leaves behind, so without
    the first read a new chat would read everything from the top (measured: 6.8 s
    against about 1 s)."""
    _read_ahead(None, chosen, db_path)
    if thread_id is not None:
        _read_ahead(thread_id, chosen, db_path)


def read_ahead_soon(
    thread_id: str | None = None, *, db_path: Path = APP_DB_PATH
) -> None:
    """Have the model read `thread_id`'s next request now, on a thread of its own, with
    the thinking setting of now (the one the next turn will use: a read-ahead with
    another one is wasted). For the moments a surface knows what comes next: a thread
    resumed, or a setting changed that makes the model read the whole request again.
    Does nothing on the old path."""
    if LOOP != "engine":
        return
    _in_background(_read_ahead, thread_id, settings(), db_path)


def _drain(stream: Iterator[Event]) -> None:
    try:
        for _ in stream:
            pass
    except Exception:
        log.exception("the loop failed after the answer")


def finish_in_background(stream: Iterator[Event]) -> None:
    """Read the rest of a loop's event stream to its end on a thread of its own (the
    summary of the oldest turns, reading ahead). A surface calls it at ``done``: it
    never waits on what the loop does after the answer. A failure is logged."""
    _in_background(_drain, stream)


_END = object()


def follow(stream: Iterator[Event], thread_id: str) -> Iterator[Event]:
    """The events of a loop's stream as they come, up to and including ``done`` (the
    rest then goes to `finish_in_background`) or to its end (after an
    ``approval_request``), read on a thread of its own.

    For a surface whose user stops a turn with Ctrl-C: Python raises KeyboardInterrupt
    in the main thread, wherever it is. Were the stream read there, it would land
    inside the loop (most often while the model is answering) and kill the turn without
    recording its end. Here it lands in this generator or in its reader. When this
    generator ends before ``done`` (closed, or interrupted), the turn is cancelled
    (`engine.cancel`): the loop records it as stopped, with what was shown, and its
    remaining events are read to the end in the background."""
    events: queue.SimpleQueue = queue.SimpleQueue()

    def read() -> None:
        try:
            for event in stream:
                events.put(event)
                if event.kind == "done":
                    finish_in_background(stream)
                    break
        except Exception as exc:  # noqa: BLE001 — raised again by the reader below
            events.put(exc)
        finally:
            events.put(_END)

    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    ended = False
    try:
        while True:
            try:
                item = events.get(timeout=0.1)
            except queue.Empty:
                continue
            if item is _END:
                ended = True
                return
            if isinstance(item, Exception):
                ended = True
                raise item
            if item.kind in ("done", "approval_request"):
                ended = True  # the loop's part is over: nothing to cancel any more
                yield item
                return
            yield item
    finally:
        if not ended:
            engine.cancel(thread_id)
            reader.join(5)


def ask_paid_model(
    thread_id: str,
    text: str,
    *,
    surface: str,
    db_path: Path = APP_DB_PATH,
) -> Iterator[Event]:
    """The paid-model command (``/claude`` in the window, ``/escalate`` on the command
    line). It stays on the old path for now: `respond` with the thread's history as it
    was shown, escalation forced, its events handed on unchanged. At its ``done`` the
    exchange is recorded in the thread (`engine.add_exchange`, noting which model
    answered) before ``done`` is handed on; if the thread stayed busy for the whole wait
    a warning is logged and one ``status`` event says the answer was not saved. Nothing
    is recorded when the stream ends without a ``done``."""
    history = engine.history(thread_id, db_path=db_path)
    for event in _RESP.respond(text, history, force_escalate=True):
        if event.kind == "done":
            model = (event.data or {}).get("model") or _RESP.ESCALATE_MODEL
            saved = engine.add_exchange(
                thread_id,
                text,
                event.text,
                surface=surface,
                answered_by=model,
                settings=settings(),
                db_path=db_path,
            )
            if not saved:
                log.warning(
                    "thread %s busy: the paid answer was not recorded", thread_id
                )
                yield Event("status", NOT_SAVED, {"not_saved": True})
        yield event
