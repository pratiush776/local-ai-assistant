"""The driver: the surface contract of the turn loop (agent/engine.py).

The BACKEND holds the conversation. A surface passes a thread id and a message
(`engine.run_turn`) and gets typed events back; a write waits for the surface's answer
(`engine.resolve_approval`). So this driver holds nothing about a conversation: it
forwards, timestamps and maps the events onto the vocabulary driver.py documents.

Two things about the loop shape what the driver measures:
  - the loop keeps working after `done` when a summary of the oldest turns is due, and
    says so with a `compaction` event. The driver reads the stream to its end, records
    those events too, and reports how long that took (`busy_after_s`); the turn's own
    time (`duration_s`) still ends at `done`, which is when the user had the answer.
  - thinking is a fixed level for the run (off, low or high).

`EngineDriver` takes the two entry points as arguments, so its logic is tested against
the real loop with a scripted model server. `bootstrap` wires the real backend for a
hermetic run.
"""

import dataclasses
import json
import logging
import time

from ...agent import engine
from ...conversations import record
from ...models import gateway
from ...tools import web as web_tools
from .driver import (
    DRIVER,
    THINKING_SETTINGS,
    ApprovalPolicy,
    SurfaceEvent,
    TurnResult,
    surface_text,
)

log = logging.getLogger(__name__)

# What the loop is told the message came from (the thread record keeps it per message).
SURFACE = "replay"
# The window's last-resort message when a turn raises.
SURFACE_ERROR_TAIL = "\n\n⚠️ Something went wrong on my end. Please try again."
# A turn may pause for approval more than once. Past this many asks the driver denies,
# so a run that keeps proposing writes still ends.
MAX_APPROVALS = 8
PREVIEW_CHARS = 300
# How the tools report that they did NOT do what was asked. Tool results are plain
# strings, so "did the write happen" is read from the text.
_NOT_DONE = (
    "Error",
    "Blocked",
    "The user declined",
    "Tool '",
    "Could not read",
    "No reminder with id",
    "No file with id",
)
# How the loop says a request was NOT run, in its own wording (imported, never copied):
# every "Not run: ..." result, a tool outside the menu, and a declined write.
_NOT_RUN = (
    engine.NOT_RUN_MOVED_ON,
    engine.NOT_RUN_OUT_OF_STEPS,
    engine.NOT_RUN_REPEAT,
    engine.NOT_RUN_CANCELLED,
    engine.NOT_RUN_TIME,
    engine.NOT_AVAILABLE.partition("{")[0],
    engine.DECLINED.partition("{")[0],
)


def _plain(value):
    """A JSON-safe copy (tool arguments come straight from the model)."""
    return json.loads(json.dumps(value, default=str))


def _scalars(data: dict) -> dict:
    out = {}
    for key, value in data.items():
        if isinstance(value, bool | int | float) or value is None:
            out[key] = value
        elif isinstance(value, str):
            out[key] = value[:200]
        elif isinstance(value, list | tuple | dict):
            out[f"n_{key}"] = len(value)
    return out


def normalise(event) -> tuple[str, str, dict]:
    """One loop event -> (kind, text, data) in the vocabulary driver.py documents.
    Bulky or private payloads (retrieved passages, a summary's text) are reduced to
    counts; what the metrics need is kept. A tool result is not ok when the tool says
    it did not do what was asked, or the loop says it did not run it; an approval
    request carries the id the surface answers it by."""
    kind, text, data = event.kind, event.text or "", event.data or {}
    if kind == "delta":
        return kind, text, {}
    if kind == "tool_call":
        return kind, text, {"args": _plain(data.get("args", {}))}
    if kind == "tool_result":
        result = str(data.get("result", ""))
        return (
            kind,
            text,
            {
                "ok": not result.startswith(_NOT_DONE + _NOT_RUN),
                "chars": len(result),
                "preview": result[:PREVIEW_CHARS],
                "ms": data.get("ms"),
            },
        )
    if kind == "approval_request":
        return (
            kind,
            text,
            {
                "args": _plain(data.get("args", {})),
                "tainted": bool(data.get("tainted")),
                "warnings": len(data.get("warnings") or []),
                "request_id": data.get("request_id"),
            },
        )
    if kind == "compaction":
        kept = {k: v for k, v in data.items() if k not in ("history", "summary")}
        return kind, text, {"replaced_history": "history" in data, **_scalars(kept)}
    return kind, text, _scalars(data)


class _Clock:
    def __init__(self) -> None:
        self.started = time.perf_counter()
        self.submitted_at = time.time()

    def now(self) -> float:
        return round(time.perf_counter() - self.started, 6)


class EngineDriver:
    """`run_turn(thread_id, text, ...)` in, events out; the backend holds the thread."""

    name = DRIVER

    def __init__(self, run_turn, resolve_approval, *, settings, db_path=None) -> None:
        self._run_turn = run_turn
        self._resolve = resolve_approval
        self._settings = settings
        # None: pass none, so the loop and the record use their default database (the
        # harness points it into the scratch tree with ASSISTANT_DB_PATH)
        self._where = {} if db_path is None else {"db_path": db_path}

    def open(self, thread_id: str, history: list[dict] | None = None) -> None:
        """Seed the thread record with an earlier conversation, so the loop reads it as
        earlier turns: each user message starts a turn, each assistant message is a
        finished reply in the turn of the user message before it. Assistant messages
        before the first user message have no turn to belong to and are skipped."""
        turn_id = None
        for message in history or []:
            role, content = message["role"], message["content"]
            if role == "user":
                turn_id = record.new_turn_id()
                record.append_user(
                    thread_id, turn_id, content, surface=SURFACE, **self._where
                )
            elif role == "assistant" and turn_id is not None:
                record.append_assistant(
                    thread_id, turn_id, content, stop_reason="stop", **self._where
                )

    def send(self, thread_id: str, text: str, approval: ApprovalPolicy) -> TurnResult:
        text = surface_text(text)
        clock = _Clock()
        events: list[SurfaceEvent] = []
        pieces: list[str] = []  # every delta: what the user saw
        done = None
        t_done = None
        stop_state = None

        def note(kind: str, text: str = "", data: dict | None = None) -> None:
            events.append(SurfaceEvent(clock.now(), kind, text, data or {}))

        asked = 0
        try:
            stream = self._run_turn(
                thread_id, text, surface=SURFACE, settings=self._settings, **self._where
            )
            while stream is not None:
                pause = None
                # Read every stream to its end: after `done` the loop may still write a
                # summary, and after an approval request it closes the turn's part.
                for event in stream:
                    note(*normalise(event))
                    if event.kind == "delta":
                        pieces.append(event.text or "")
                    elif event.kind == "done":
                        done, t_done = event, events[-1].t
                    elif event.kind == "approval_request":
                        pause = event
                stream = None
                if pause is not None:  # a write is waiting: answer it and carry on
                    asked += 1
                    approved = approval == "approve" and asked <= MAX_APPROVALS
                    note("approval_decision", pause.text, {"approved": approved})
                    stream = self._resolve(
                        thread_id,
                        pause.data["request_id"],
                        approved,
                        settings=self._settings,
                        **self._where,
                    )
        except Exception as exc:  # the window's rule for a turn that raises
            log.exception("turn failed")
            stop_state = "surface_error"
            note("error", type(exc).__name__, {"message": str(exc)[:300]})
        ended = clock.now()

        answer = "".join(pieces)
        if stop_state is not None:
            answer += SURFACE_ERROR_TAIL
        elif done is not None:
            stop_state = (done.data or {}).get("stopped")
            if not pieces:
                answer = done.text or ""
        if done is not None and t_done is not None:
            duration, busy_after = t_done, round(ended - t_done, 6)
        else:
            duration, busy_after = (events[-1].t if events else ended), None
        return TurnResult(
            thread_id=thread_id,
            text=text,
            answer=answer,
            events=events,
            submitted_at=clock.submitted_at,
            duration_s=duration,
            stop_state=stop_state,
            held_messages=None,
            busy_after_s=busy_after,
        )

    def close(self) -> None:
        """Nothing to release: the conversation lives in the thread record."""


# ----------------------------- wiring the real backend -----------------------------
def redirect(web) -> tuple[list[str], list[str]]:
    """Serve the two web tools from recorded fixtures (`web`) at the provider seam the
    backend already has, so its own formatting, privacy check and page focusing run as
    in production while nothing leaves the machine. Returns (what was redirected, what
    was absent), as dotted names."""
    applied, absent = [], []
    for attribute, replacement in (
        ("_provider_search", web.search),
        ("_provider_fetch", web.fetch),
        ("_safe_url", web.safe_url),
    ):
        target = f"assistant.tools.web.{attribute}"
        if hasattr(web_tools, attribute):
            setattr(web_tools, attribute, replacement)
            applied.append(target)
        else:
            absent.append(target)
    return applied, absent


def settings_for(thinking: str):
    """The loop's settings for a run: `thinking` as asked, every other limit at the
    loop's own default."""
    if thinking not in THINKING_SETTINGS:
        raise ValueError(f"thinking is one of {', '.join(THINKING_SETTINGS)}")
    return engine.Settings(thinking=thinking)


def bootstrap(web, *, thinking: str) -> tuple[EngineDriver, dict]:
    """Wire the loop for a hermetic run and return its driver.

    - the web tools are served from fixtures (`redirect`);
    - the model server's address and the database reach the loop through the
      environment the worker's parent sets: ASSISTANT_MODEL_SERVER_URL, read by the
      gateway at call time, and ASSISTANT_DB_PATH, read when the loop is imported;
    - the conversation lives in the thread record, in the scratch tree: there is no
      store of the surface's own to wire.
    """
    settings = settings_for(thinking)
    applied, absent = redirect(web)
    model = gateway.primary_model()
    driver = EngineDriver(engine.run_turn, engine.resolve_approval, settings=settings)
    # the builder's settings the loop will use (`Settings.context` None means these)
    context = settings.context or engine.context_settings(model)
    return driver, {
        "redirected": applied,
        "absent": absent,
        "thinking": thinking,
        "engine_settings": dataclasses.asdict(settings),
        "context_settings": dataclasses.asdict(context),
        "model": model,
        "model_server": gateway.server_url(),
        "db_path": str(engine.APP_DB_PATH),
    }
