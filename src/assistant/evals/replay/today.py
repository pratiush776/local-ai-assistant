"""The driver for today's backend: the GUI's glue, reproduced.

Today the SURFACE holds the conversation. After each turn the GUI keeps two things — the
user's text and the final visible answer — and hands that list back to `respond()` on the
next turn (gui/app.py: chat_fn, _stream_frames, _apply_event, _finish). Tool calls and
their results exist only inside the turn that made them. That flattening is the main root
cause the diagnosis found, so the baseline has to reproduce it faithfully: the baseline is
"today's product", not "today's model".

This is the only module in the replay package that knows about `respond()`. `bootstrap`
wires the real backend for a hermetic run. `TodayDriver` itself takes the two entry points
as arguments, so its logic is tested against a scripted stand-in with no backend at all.
"""

import importlib
import json
import logging
import time

from .driver import (  # surface_text lives in driver.py; imported here as before
    ApprovalPolicy,
    SurfaceEvent,
    TurnResult,
    surface_text,
)

log = logging.getLogger(__name__)

# The GUI's last-resort message when a turn raises (gui/app.py, _stream_frames).
SURFACE_ERROR_TAIL = "\n\n⚠️ Something went wrong on my end. Please try again."
# A turn may pause for approval more than once. Past this many asks the driver denies,
# so a run that keeps proposing writes still ends.
MAX_APPROVALS = 8
PREVIEW_CHARS = 300
# How today's tools report that they did NOT do what was asked. Tool results are plain
# strings today, so "did the write happen" is read from the text. A typed result in the
# future contract would replace this list.
_NOT_DONE = (
    "Error",
    "Blocked",
    "The user declined",
    "Tool '",
    "Could not read",
    "No reminder with id",
    "No file with id",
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
    """One backend event -> (kind, text, data) in the vocabulary driver.py documents.
    Bulky or private payloads (the agent's working state, retrieved passages) are reduced
    to counts; what the metrics need is kept."""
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
                "ok": not result.startswith(_NOT_DONE),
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
            },
        )
    if kind == "compaction":
        kept = {k: v for k, v in data.items() if k not in ("history", "summary")}
        return kind, text, {"replaced_history": "history" in data, **_scalars(kept)}
    return kind, text, _scalars(data)


class _Turn:
    """The GUI's per-turn render context, minus the rendering."""

    def __init__(self) -> None:
        self.started = time.perf_counter()
        self.submitted_at = time.time()
        self.answer = ""  # every streamed piece, glued together
        self.final = ""  # what the user ends up seeing, and what is kept
        self.history: list[dict] | None = None  # set when a compaction replaces it
        self.stop_state: str | None = None
        self.events: list[SurfaceEvent] = []
        self.raw: list = []

    def now(self) -> float:
        return round(time.perf_counter() - self.started, 6)

    def note(self, kind: str, text: str = "", data: dict | None = None) -> None:
        self.events.append(SurfaceEvent(self.now(), kind, text, data or {}))

    def consume(self, stream):
        """Fold an event stream into the turn. Returns the approval_request event if the
        run paused for a write, else None (gui/app.py: _stream_frames + _apply_event)."""
        try:
            for event in stream:
                self.raw.append(event)
                self.note(*normalise(event))
                if event.kind == "approval_request":
                    return event
                self._apply(event)
        except Exception as exc:  # the GUI's own last-resort backstop, reproduced
            log.exception("turn failed")
            self.final = self.answer + SURFACE_ERROR_TAIL
            self.stop_state = "surface_error"
            self.note("error", type(exc).__name__, {"message": str(exc)[:300]})
        return None

    def _apply(self, event) -> None:
        if event.kind == "compaction":
            if "history" in event.data:
                self.history = event.data["history"]
        elif event.kind == "delta":
            self.answer += event.text
            self.final = self.answer
        elif event.kind == "timing":
            # the agent loop's stop reason (step limit, time, repeat, model error) rides
            # out on the timing event
            if event.data.get("stopped"):
                self.stop_state = str(event.data["stopped"])
        elif event.kind == "done":
            if not self.answer:
                self.final = event.text
            if event.data.get("label") == "error" and self.stop_state is None:
                self.stop_state = "model_error"  # the router's model call failed


class TodayDriver:
    """`respond(text, held_history)` in, events out; the driver holds the history."""

    name = "today"

    def __init__(
        self, respond, respond_resume, *, on_turn_start=None, on_turn_finish=None
    ) -> None:
        self._respond = respond
        self._resume = respond_resume
        self._on_turn_start = on_turn_start
        self._on_turn_finish = on_turn_finish
        self._held: dict[str, list[dict]] = {}

    def open(self, thread_id: str, history: list[dict] | None = None) -> None:
        self._held[thread_id] = [
            {"role": m["role"], "content": m["content"]} for m in history or []
        ]

    def held(self, thread_id: str) -> list[dict]:
        """The history the surface holds for this thread (for tests and debugging)."""
        return list(self._held[thread_id])

    def send(self, thread_id: str, text: str, approval: ApprovalPolicy) -> TurnResult:
        clean = self._held[thread_id]
        text = surface_text(text)
        turn = _Turn()
        if self._on_turn_start is not None:
            self._on_turn_start()

        stream = self._respond(text, clean, force_escalate=False, use_memory=True)
        pause = turn.consume(stream)
        asked = 0
        while pause is not None:  # a write is waiting: answer it and carry on
            asked += 1
            approved = approval == "approve" and asked <= MAX_APPROVALS
            turn.note("approval_decision", pause.text, {"approved": approved})
            stream = self._resume(
                pause.data["state"],
                pause.text,
                pause.data["args"],
                approved,
                tainted=pause.data.get("tainted", False),
                resume=pause.data.get("resume"),
            )
            pause = turn.consume(stream)
        duration = turn.events[-1].t if turn.events else turn.now()

        # gui/app.py _finish: keep the user text and the final visible answer, nothing
        # else. A compaction event that carried a history replaces what was held.
        base = turn.history if turn.history is not None else clean
        self._held[thread_id] = base + [
            {"role": "user", "content": text},
            {"role": "assistant", "content": turn.final},
        ]
        if self._on_turn_finish is not None:
            self._on_turn_finish(text, turn.final, turn.raw)
        return TurnResult(
            thread_id=thread_id,
            text=text,
            answer=turn.final,
            events=turn.events,
            submitted_at=turn.submitted_at,
            duration_s=duration,
            stop_state=turn.stop_state,
            held_messages=len(self._held[thread_id]),
        )

    def close(self) -> None:
        self._held.clear()


# ----------------------------- wiring the real backend -----------------------------
# Where today's code keeps the model server's address: module constants, some of them
# copied by value at import. The model gateway will replace all of them with one
# environment setting (ASSISTANT_MODEL_SERVER_URL, set by the worker's parent), after
# which none of these attributes exist and the loop below changes nothing.
_ADDRESS_CONSTANTS = (
    ("assistant.models.ollama", "OLLAMA_URL", "/api/chat"),
    ("assistant.agent.loop", "OLLAMA_URL", "/api/chat"),
    ("assistant.deliberation", "OLLAMA_URL", "/api/chat"),
    ("assistant.router.decide", "OLLAMA_URL", "/api/chat"),
    ("assistant.knowledge.rag", "OLLAMA_URL", "/api/"),
)


def _module(name: str):
    try:
        return importlib.import_module(name)
    except ImportError:
        return None


# The GUI's Settings holds a standing switch for thinking effort (gui/app.py, the Settings
# handler). Auto leaves the choice to the difficulty classifier, turn by turn; the other
# positions override it for every turn. A run holds the switch in one position throughout.
THINKING_SETTINGS = ("auto", "off", "low", "high")


def set_thinking(setting: str) -> None:
    """Put the Settings switch for thinking effort in one of its positions, the way the
    GUI does."""
    if setting not in THINKING_SETTINGS:
        raise ValueError(f"thinking is one of {', '.join(THINKING_SETTINGS)}")
    deliberation = importlib.import_module("assistant.deliberation")
    deliberation.FORCED = None if setting == "auto" else setting


def redirect(model_server_url: str, web) -> tuple[list[str], list[str]]:
    """The hermetic wiring every driver's backend shares, for everything its tools use:

    - every model address kept in a module constant is pointed at `model_server_url`
      (the gateway itself reads ASSISTANT_MODEL_SERVER_URL, which the worker's parent
      sets);
    - the two web tools are served from recorded fixtures (`web`) at the provider seam
      the backend already has, so its own formatting, privacy check and page focusing
      run as in production while nothing leaves the machine.

    Returns (what was redirected, what was absent), as dotted names."""
    base = model_server_url.rstrip("/")
    applied, absent = [], []
    for module_name, attribute, path in _ADDRESS_CONSTANTS:
        module = _module(module_name)
        target = f"{module_name}.{attribute}"
        if module is not None and hasattr(module, attribute):
            setattr(module, attribute, base + path)
            applied.append(target)
        else:
            absent.append(target)

    websearch = _module("assistant.agent.websearch")
    for attribute, replacement in (
        ("_provider_search", web.search),
        ("_provider_fetch", web.fetch),
        ("_safe_url", web.safe_url),
    ):
        target = f"assistant.agent.websearch.{attribute}"
        if websearch is not None and hasattr(websearch, attribute):
            setattr(websearch, attribute, replacement)
            applied.append(target)
        else:
            absent.append(target)
    return applied, absent


def bootstrap(
    model_server_url: str, web, *, thinking: str = "auto"
) -> tuple[TodayDriver, dict]:
    """Wire today's backend for a hermetic run and return its driver.

    - every model call is redirected to `model_server_url` (the wire tap);
    - the two web tools are served from recorded fixtures at the provider seam the
      backend already has, so its own formatting, privacy check and page focusing run
      as in production while nothing leaves the machine;
    - the Settings switch for thinking effort is put where the run asked (`thinking`);
    - the turn is persisted the way the GUI persists it (thread record, then trace).
    """
    set_thinking(thinking)
    applied, absent = redirect(model_server_url, web)

    # `from assistant import respond` yields a function (the package rebinds the name),
    # so the module is loaded by its full name.
    backend = importlib.import_module("assistant.respond")
    store = _module("assistant.conversations.store")
    record = _module("assistant.conversations.record")
    trace = _module("assistant.trace")
    current: dict = {}

    def on_turn_start() -> None:
        # chat_fn binds the turn to the thread it started in
        if store is not None:
            current["thread_id"] = store.ensure_current_thread()

    def on_turn_finish(text: str, final: str, raw_events: list) -> None:
        # _finish: durable history first, then the diagnostic trace
        if record is not None and "thread_id" in current:
            try:
                turn = record.new_turn_id()
                record.append_user(current["thread_id"], turn, text, surface="gui")
                record.append_assistant(
                    current["thread_id"], turn, final, stop_reason="stop"
                )
            except Exception:  # as the GUI: never lose the turn over this
                log.exception("could not persist conversation turn")
        if trace is not None:
            trace.capture(text, raw_events)

    driver = TodayDriver(
        backend.respond,
        backend.respond_resume,
        on_turn_start=on_turn_start,
        on_turn_finish=on_turn_finish,
    )
    return driver, {"redirected": applied, "absent": absent, "thinking": thinking}


# ------------------- are the labels true against today's tools? -------------------
# evidence type -> (the tool a look-up of that kind uses, its arguments)
_LOOKUPS = {
    "calendar_day": lambda item, question: ("list_events", {"date": item["date"]}),
    "calendar_event": lambda item, question: ("find_event", {"title": item["title"]}),
    "unread_emails": lambda item, question: ("get_unread_emails", {}),
    "email": lambda item, question: ("get_email", {"email_id": item["id"]}),
    "email_search": lambda item, question: ("search_emails", {"query": item["query"]}),
    "reminders": lambda item, question: ("list_reminders", {}),
    "web_page": lambda item, question: ("web_fetch", {"url": item["url"]}),
    "web_search": lambda item, question: ("web_search", {"query": item["query"]}),
    # files and documents are reached by searching with the user's own words
    "file": lambda item, question: ("deep_search", {"query": question}),
    "document": lambda item, question: ("deep_search", {"query": question}),
}


def check_labels_with_tools(threads: list, matches) -> list[dict]:
    """Run every read turn's look-up through today's own tools, one row per look-up.

    threads.verify_labels reasons from the persona files; this asks the code that will
    actually answer. A look-up is `ok` when the tool's output holds every answer string
    the label names — or, for a file or document (whose stored passages are worded
    differently from the source file), when the search over all files, given the user's
    own question, returns at least one passage from that file. Call it inside a scratch
    tree after `bootstrap`; file look-ups need the embedding model."""
    tools = importlib.import_module("assistant.agent.tools")
    rag = importlib.import_module("assistant.knowledge.rag")
    rows = []
    for thread in threads:
        for number, turn in enumerate(thread.turns, 1):
            if not turn.needs_tool or turn.write is not None:
                continue
            for item in turn.evidence:
                tool, arguments = _LOOKUPS[item["type"]](item, turn.user)
                row = {
                    "thread": thread.id,
                    "turn": number,
                    "evidence": item["type"],
                    "tool": tool,
                    "ok": False,
                    "detail": "",
                }
                rows.append(row)
                try:
                    output = tools.run_tool(tool, arguments)
                except Exception as exc:  # noqa: BLE001 — a failed look-up is a row
                    row["detail"] = f"{type(exc).__name__}: {exc}"[:200]
                    continue
                text = str(output)
                if item["type"] in ("file", "document"):
                    found = getattr(output, "data", None) or {}
                    ids = [e.id for e in found.get("evidence", [])]
                    sources = rag.sources_for_chunks(ids) if ids else {}
                    ranks = [
                        rank
                        for rank, chunk in enumerate(ids, 1)
                        if str(sources.get(chunk, "")).endswith("/" + item["name"])
                    ]
                    row["ok"] = bool(ranks)
                    row["detail"] = (
                        f"{len(ranks)} of {len(ids)} passages are from {item['name']} "
                        f"(best rank {ranks[0]}); {len(text)} characters returned"
                        if ranks
                        else f"none of {len(ids)} passages is from {item['name']}"
                    )
                    continue
                if item["type"] == "web_search":
                    # an answer may sit on a result's page rather than in its snippet
                    for line in text.splitlines():
                        if line.startswith("http"):
                            page = tools.run_tool("web_fetch", {"url": line})
                            text += "\n" + str(page)
                missing = [a for a in item.get("answer", []) if not matches(a, text)]
                row["ok"] = not missing and not text.startswith("Error")
                row["detail"] = (
                    f"missing {missing}" if missing else f"{len(text)} characters"
                )
    return rows
