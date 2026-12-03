"""What every surface (the window, the command-line chat) shares.

The turn loop (`agent/engine.py`) answers every message, and holds the conversation in
the thread record. Around it: the loop's thinking setting for this process (`thinking`,
`settings`), what a surface does when it starts (`start`: the door to the outside
servers, then the start-up reading), reading ahead while nobody
waits (`read_ahead_soon`), letting the loop finish its work after the answer without
anybody waiting on it (`finish_in_background`), reading a turn's events so that Ctrl-C
never lands inside the loop (`follow`), the text of the decision card a surface shows
when a turn waits for approval (`format_approval`), and the paid-model command, which
asks Claude directly and records the exchange in the thread (`ask_paid_model`).
"""

import contextlib
import logging
import queue
import textwrap
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import anthropic
import httpx

from . import mcp
from .agent import engine
from .events import MODEL_BUSY_TAIL, Event
from .models import claude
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
    """The loop's settings for a turn starting now."""
    return engine.Settings(thinking=thinking)


def _in_background(target: Callable, *args) -> None:
    threading.Thread(target=target, args=args, daemon=True).start()


def start(thread_id: str | None = None, *, db_path: Path = APP_DB_PATH) -> None:
    """Called once when a surface starts. Says where the conversations live, starts
    the door to the outside servers (`mcp.start`; each problem of its settings is
    logged), and then has the model read the part every request begins with and then
    `thread_id`'s next request (`_read_ahead_at_start`) while the surface comes up: the
    door comes first, so the menu read ahead holds its tools. It never raises: the
    door returns at once and reports what is wrong, and the reading runs on its own
    thread and fails quietly."""
    log.info("conversations in %s", db_path)
    try:
        for problem in mcp.start():
            log.warning("%s", problem)
    except Exception:
        log.exception("the door to the outside servers could not start")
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
    resumed, or a setting changed that makes the model read the whole request again."""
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


def _difference(replaces: dict) -> str:
    """What differs from the proposal a request takes the place of, in a few words:
    a short value as it was and as it is, a long one only named."""

    def short(value) -> str | None:
        text = "nothing" if value is None else str(value)
        return text if len(text) <= 40 and "\n" not in text else None

    parts = []
    for key, change in replaces["changes"].items():
        was, now = short(change["from"]), short(change["to"])
        parts.append(f"{key} changed" if None in (was, now) else f"{key} {was} → {now}")
    return ", ".join(parts) or "nothing changed"


def format_approval(
    name: str,
    args: dict,
    description: str | None = None,
    warnings: list[str] | None = None,
    preview: str | None = None,
    replaces: dict | None = None,
) -> str:
    """The decision card's text for a request waiting for approval: the real argument
    values, never a paraphrase. What it shows is what the user authorizes.

    It walks whatever arguments the request carries, whatever the tool. A value that is
    long or runs over several lines (an email's body, a file's content) is shown in full
    on its own indented lines; a short one sits after its name.

    `description` is the tool's own menu description, shown as a line under the action.
    It is context only: the arguments are what is authorized. `warnings` (the warning a
    sensitive tool carries after a stranger's text was read) come first, above the
    action, so the risk is read before the request. `preview` is a read-only resolve of
    what the request affects (the reminder behind a reminder id), shown beside the
    arguments, never in their place. `replaces` is the proposal this one takes the
    place of (the user answered it with a new message): one line says what differs
    from it, so a correction can be checked at a glance."""
    lines: list[str] = list(warnings or [])
    if lines:
        lines.append("")  # a blank line between the warnings and the request
    lines.append(f"Action: {name}")
    if description:
        lines.append(f"  ({description.strip()})")
    if preview:
        lines.append(f"  target: {preview}")
    if replaces is not None:
        lines.append(f"  instead of the request before it: {_difference(replaces)}")
    for key, value in args.items():
        value = str(value)
        if "\n" in value or len(value) > 60:
            lines.append(f"  {key}:\n{textwrap.indent(value, '    ')}")
        else:
            lines.append(f"  {key}: {value}")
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
