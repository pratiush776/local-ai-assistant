"""What every surface (the window, the command-line chat) shares.

The turn loop (`agent/engine.py`) answers every message, and holds the conversation in
the thread record. Around it: the loop's thinking setting for this process (`thinking`,
`settings`), what a surface does when it starts (`start`: the door to the outside
servers, then the start-up reading; from then on the model reads ahead when
`agent/reading.py` is told what happened), letting the loop finish its work after the
answer without anybody waiting on it (`finish_in_background`), reading a turn's events
so that Ctrl-C never lands inside the loop (`follow`), the text of the decision card a
surface shows when a turn waits for approval (`format_approval`), and the paid-model
command, which asks Claude directly and records the exchange in the thread
(`ask_paid_model`).
"""

import contextlib
import logging
import queue
import textwrap
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import httpx

from . import mcp
from .agent import engine, reading
from .events import MODEL_BUSY_TAIL, Event
from .storage import APP_DB_PATH

log = logging.getLogger(__name__)

# The turn loop's thinking setting for this process: "off", "low" or "high". Settings
# in the window changes it; it takes effect on the next message.
#
# Off at start: the owner's decision, by the rule that thinking is on by default only if
# the first response still comes within the target (0.7 s typical, 1.5 s slow end).
# Measured on this loop over the full suite, two repetitions each: off 0.8 s / 1.9 s;
# low 3.2 s / 11.6 s, and the first word of a plain reply goes from 0.7 s to 5.9 s. Low
# gets a few more look-ups right (102 of 110 against 96 of 110): it is one click away.
thinking = "off"

# What the paid-model command adds when its answer could not be kept in the record.
NOT_SAVED = (
    "This answer was not saved to the conversation: the conversation was busy. "
    "The next message will not see it."
)


def settings() -> engine.Settings:
    """The loop's settings for a turn starting now. Room in a long chat waits for
    `agent.reading`, which every surface starts."""
    return engine.Settings(thinking=thinking, room_waits=True)


def _in_background(target: Callable, *args) -> None:
    threading.Thread(target=target, args=args, daemon=True).start()


def start(thread_id: str | None = None, *, db_path: Path = APP_DB_PATH) -> None:
    """Called once when a surface starts. Says where the conversations live, starts
    the door to the outside servers (`mcp.start`; each problem of its settings is
    logged), and then has the model read `thread_id`'s next request, or what a new chat
    begins with (`reading.ready`), while the surface comes up: the door comes first, so
    the menu read ahead holds its tools. It never raises: the door returns at once and
    reports what is wrong, and the reading runs on its own thread and fails quietly."""
    log.info("conversations in %s", db_path)
    try:
        for problem in mcp.start():
            log.warning("%s", problem)
    except Exception:
        log.exception("the door to the outside servers could not start")
    reading.start(settings=settings, db_path=db_path)
    reading.ready(thread_id)


def _drain(stream: Iterator[Event], thread_id: str) -> None:
    try:
        for _ in stream:
            pass
    except Exception:
        log.exception("the loop failed after the answer")
    if reading.turn_ended(thread_id):
        reading.ready(thread_id)


def finish_in_background(stream: Iterator[Event], thread_id: str) -> None:
    """Read the rest of a loop's event stream to its end on a thread of its own (the
    summary of the oldest turns, reading ahead), then what the turn changed for every
    chat (`reading.turn_ended`). A surface calls it at ``done`` of a turn in the chat
    `thread_id`: it never waits on what the loop does after the answer. A failure is
    logged."""
    _in_background(_drain, stream, thread_id)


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
                    finish_in_background(stream, thread_id)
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


def format_approval(decision: dict) -> str:
    """The question a request waiting for approval asks, as text: the decision the
    turn loop keeps with the request (`engine.pending_approval`, web/API.md
    "Decision"), written by the tool from the values it will run with. The warning
    comes first, so the risk is read before the request; then the question; each value
    with what it was, when it was something else; then the note.

    A value that is long or runs over several lines (a draft's text) is shown in full
    on its own indented lines; a short one sits after its label."""

    def shown(label: str, value: str, indent: str) -> str:
        if "\n" in value or len(value) > 60:
            return f"{indent}{label}:\n{textwrap.indent(value, indent + '  ')}"
        return f"{indent}{label}: {value}"

    lines: list[str] = []
    if decision["warning"]:
        lines += [decision["warning"], ""]  # a blank line between it and the question
    lines.append(decision["title"])
    for row in decision["rows"]:
        lines.append(shown(row["label"], row["value"], "  "))
        if row["was"] is not None:
            lines.append(shown("was", row["was"], "    "))
    if decision["note"]:
        lines.append(decision["note"])
    return "\n".join(lines)


def ask_paid_model(
    thread_id: str,
    text: str,
    *,
    surface: str,
    db_path: Path = APP_DB_PATH,
) -> Iterator[Event]:
    """The paid-model command (``/claude`` in the window, ``/escalate`` on the command
    line): `text` answered by the paid model (`models/claude.py`), which reads the
    thread as the user was shown it (`engine.history`) and then `text`, nothing else.

    Events: one ``status``, a ``delta`` per piece of the answer, then one ``done``
    whose text is the answer and whose data names the model and carries the token
    counts (when the model reported them) and the wall-clock time. When the call times
    out or the connection drops, possibly part-way, the answer is what came plus the
    busy sentence (`MODEL_BUSY_TAIL`, also sent as a ``delta``).

    Before ``done`` the exchange is recorded in the thread (`engine.add_exchange`,
    noting which model answered); if the thread stayed busy for the whole wait, a
    warning is logged and one ``status`` event says the answer was not saved. Nothing
    is recorded when the stream is closed before its end."""
    # here: only this command needs them, and every start of the app would wait for them
    import anthropic

    from .models import claude

    started = time.perf_counter()
    history = engine.history(thread_id, db_path=db_path)
    model = claude.MODEL
    yield Event("status", "Asking Claude…")
    answer, stats = "", {}
    try:
        asked = history + [{"role": "user", "content": text}]
        with contextlib.closing(claude.stream(asked)) as pieces:
            for kind, payload in pieces:
                if kind == "delta":
                    answer += payload
                    yield Event("delta", payload)
                elif kind == "stats":
                    stats = payload
    except (httpx.HTTPError, anthropic.APIError) as exc:
        log.warning("the paid model did not answer: %s", type(exc).__name__)
        answer += MODEL_BUSY_TAIL
        yield Event("delta", MODEL_BUSY_TAIL)
    saved = engine.add_exchange(
        thread_id,
        text,
        answer,
        surface=surface,
        answered_by=model,
        settings=settings(),
        db_path=db_path,
    )
    if not saved:
        log.warning("thread %s busy: the paid answer was not recorded", thread_id)
        yield Event("status", NOT_SAVED, {"not_saved": True})
    total_ms = round((time.perf_counter() - started) * 1000)
    yield Event(
        "done", text=answer, data={"model": model, **stats, "total_ms": total_ms}
    )
