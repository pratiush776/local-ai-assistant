"""The turns the web app runs. A turn belongs to the backend, not to the request that
started it.

A run is a turn started by a message (`Runs.start`, `engine.run_turn`), or the rest of a
turn that waited on a question, continued by its answer (`Runs.answer`,
`engine.resolve_approval`). Its engine generator is read on a worker thread of its own.
Each event it yields becomes zero, one or two stream messages (`_messages`), numbered
from 1 and kept in the run's memory, and the readers waiting on the run are woken. A stream
response is a reader of those messages from some index (`Run.read`): a reader that goes
away changes nothing, and the turn runs to its end and is recorded. Only `Runs.stop`
(`engine.cancel`) stops a turn: the engine's generator is never closed early, since a
generator closed before ``done`` records the turn as stopped.

At the engine's ``done`` the turn's trace is captured, labelled with its chat, and then
the run publishes ``done`` and ends: a chat may be deleted from ``done`` on, and its
trace is on disk by then. The worker then reads the generator to its end without
publishing (the summary the loop writes after an answer), which a delete stops and waits
for (`Runs.settle`). An ended run can still be joined for `KEEP_SECONDS`.

A run that gave its chat the first reply with text also gives the chat a written name
(`titles`): the chat is `naming` from that turn's ``done`` until the name is written,
after the generator's end; then the chat is read ahead again, since the naming call
had the model read something else. A naming call that gave the model to a person's call
(`gateway.Preempted`) leaves the chat's name owed: it is written after the chat's next
turn.

A chat held for its delete or its save (`hold`) starts no turn until it is released.
While Splash is away (a video is being made: `media.keeper`), no turn starts and no
question is answered; that is decided under the same lock that registers a run, so the
keeper's wait for the running turns sees every turn that started.

A spoken message (`Runs.start` with ``speak``) or a voiced decision (`Runs.answer`
with a fresh client ID) gets a `speech.Speech` while speaking is available. It
hears each message as it is published without changing the agent or its record.
A stop or the next run in the chat cancels speech, which may still be playing
after the turn has ended.

A picture or a video a run started (its ``job`` message) does not start while that run's
worker is still at work (the turn, the work after its answer and the chat's naming:
`Run.over`), nor while the answer of the chat's run is still being spoken
(`Speech.over`): `job_held`, which the media worker asks.
"""

import asyncio
import contextlib
import logging
import threading
import time
from collections.abc import AsyncIterator, Callable, Iterator, Sequence
from contextvars import copy_context
from dataclasses import dataclass, replace
from pathlib import Path

from assistant import surface, volatile
from assistant.agent import engine, snapshot
from assistant.api import labels, narration
from assistant.api.meeting import Meeting
from assistant.api.speech import Speech
from assistant.conversations import record, titles
from assistant.conversations import store as conversations
from assistant.events import Event
from assistant.models import gateway
from assistant.today import chat_context
from assistant.trace import recorder
from assistant.voice.prompt import speech_instruction
from assistant.voice.tts import DEFAULT_TTS, TTSConfig

log = logging.getLogger(__name__)
log.addFilter(volatile.public_record)

KEEP_SECONDS = 60.0  # how long an ended run can still be joined
HEARTBEAT_SECONDS = 10.0  # the longest silence on a stream before a comment line
SHUTDOWN_SECONDS = 10.0  # how long shutdown waits for each stopped turn's record


def settings() -> engine.Settings:
    """A web turn's settings: every surface's (`surface.settings`), the whole menu.

    Nothing the user owns changes without their decision: a tool that changes
    something asks first, the turn's stream ends at the question (`_messages`), and the
    question waits in the record until it is answered (`Runs.answer`) or a message is
    sent instead. Drafts need approval too. Only the person can send them.
    A menu cut down to the tools that only read was tried first: the model, told nothing of it, kept
    reaching for the missing tools and the turn ended as a repeat."""
    return surface.settings()


@dataclass(frozen=True)
class Message:
    """One message of a turn's stream: its number in the turn, its kind, its data."""

    id: int
    event: str
    data: dict


@dataclass(frozen=True)
class Answer:
    """The answer a run continues its turn with: the question's request id, and yes or
    no."""

    request_id: str
    yes: bool


def _messages(
    event: Event, asked: dict[str, object], answer: Answer | None = None
) -> list[tuple[str, dict]]:
    """The stream messages an engine event becomes, none for one the screen does not
    get. A tool's ``tool_call`` carries the sentence of its work named from its
    arguments (`labels.label`), and its ``tool_result`` the line it leaves
    (`labels.line`): the arguments of each request of the run are kept in `asked`, by
    request id, from its ``tool_call`` on. A list or an item a tool showed is its
    ``show`` (`snapshot.show`), items a tool changed its ``changed`` (``{"refs"}``). A
    background job a tool started (a picture) is its ``job``, whose data is the job.
    The answer's sources, from the turn's ``citations``, are its ``sources``: everything
    the turn read, each with whether the answer cites it (none when it read nothing).
    The sentence a turn ends with is
    left out (the screen says how a turn ended in its own words), except one written at
    the turn, which names what only the backend knows (``"written"``: a model that can
    not see the message's pictures, and those that can): it is a ``delta`` with
    ``"ending": true``. Code's line for a step that only changed the screen, sent
    while the model is asked once more, is its ``early``; a spoken run's speech says it
    at once, and not again in the ``delta`` of a turn that ends on it (`Speech.hear`). A
    question ends the turn's stream: its ``decision``, then ``done`` with
    ``needs_decision``. In the run of an `answer`, the answered request's events say
    what became of it: its ``tool_call`` is shown for a yes only (the change being
    made), and its ``tool_result`` becomes its ``outcome``. A ``done`` of a turn that ended on the changes made on a yes, with
    nothing more after them, carries their fact lines as a sentence to be spoken
    (``spoken``), which the page does not draw."""
    answered = answer is not None and event.data.get("request_id") == answer.request_id
    if event.kind == "delta":
        if event.data.get("ending"):
            if event.data.get("written"):
                return [("delta", {"text": event.text, "ending": True})]
            return []  # the screen says how a turn ended in its own words
        return [("delta", {"text": event.text})]
    if event.kind == "early":
        return [("early", {"text": event.text})]
    if event.kind == "tool_call":
        args = event.data.get("args")
        asked[event.data["request_id"]] = args
        if answered and not answer.yes:
            return []
        return [
            ("tool_call", {"name": event.text, "label": labels.label(event.text, args)})
        ]
    if event.kind == "tool_result":
        ok = event.data["ok"]
        if answered:
            outcome = ("done" if ok else "failed") if answer.yes else "declined"
            return [("outcome", {"request_id": answer.request_id, "outcome": outcome})]
        args = asked.get(event.data["request_id"])
        return [
            (
                "tool_result",
                {
                    "name": event.text,
                    "ok": ok,
                    "line": labels.line(event.text, args, ok),
                },
            )
        ]
    if event.kind in ("show", "changed"):
        return [(event.kind, event.data)]
    if event.kind == "job":
        return [("job", event.data["job"])]
    if event.kind == "citations":
        return [("sources", {"sources": event.data["sources"]})]
    if event.kind == "done":
        done = {"stopped": event.data.get("stopped")}
        if "spoken" in event.data:  # for a voice: the fact lines of the changes made
            done["spoken"] = event.data["spoken"]
        return [("done", done)]
    if event.kind == "approval_request":
        return [
            ("decision", event.data["decision"]),
            ("done", {"stopped": "needs_decision"}),
        ]
    return []  # model_call, compaction, status


class Run:
    """One run of a turn the web app started: the messages of its stream so far, and
    the readers waiting for the next one. It ends with its ``done`` message. `text` is
    the message it answers, or the answer it continues its turn with; `client_id` is
    the message's (None for an unvoiced answer's run); `answer` is the answer (None for a
    message's run); `speech` its answer read aloud (None when it is not). `drained` is
    set once its worker has read the engine's generator to the end (the work after the
    answer included); `over` once its worker has ended (the chat's naming after it
    included)."""

    def __init__(
        self,
        thread_id: str,
        text: str,
        client_id: str | None,
        answer: Answer | None = None,
        speech: Speech | None = None,
        voice_input: bool = False,
    ) -> None:
        self.voice_input = voice_input
        self.decision_id: str | None = None
        self.thread_id = thread_id
        self.text = text
        self.client_id = client_id
        self.answer = answer
        self.speech = speech
        self.stop_asked = False
        self.ended_at: float | None = None
        self.finished = threading.Event()
        self.drained = threading.Event()
        self.over = threading.Event()
        self._messages: list[Message] = []
        self._waiting: list[tuple[asyncio.AbstractEventLoop, asyncio.Event]] = []
        self._lock = threading.Lock()

    def yield_to_synthesis(self) -> None:
        if self.speech:
            self.speech.yield_to_synthesis()

    @property
    def ended(self) -> bool:
        return self.finished.is_set()

    def publish(self, event: str, data: dict) -> int:
        """Add the next message, and wake every reader waiting for one; its id. ``done``
        ends the run. Called from the worker thread: a reader is woken on its own event
        loop."""
        with self._lock:
            message_id = len(self._messages) + 1
            self._messages.append(Message(message_id, event, data))
            if event == "decision":
                self.decision_id = data["request_id"]
            if event == "done":
                self.ended_at = time.monotonic()
                self.finished.set()
            waiting, self._waiting = self._waiting, []
        for loop, woken in waiting:
            with contextlib.suppress(RuntimeError):  # that reader's loop has closed
                loop.call_soon_threadsafe(woken.set)
        return message_id

    async def read(self, after: int) -> AsyncIterator[Message | None]:
        """The messages after the first `after`, as they come, up to ``done``; None
        after each `HEARTBEAT_SECONDS` without one. It waits without blocking the
        event loop, and stopping it changes nothing in the run."""
        loop = asyncio.get_running_loop()
        index = after
        while True:
            woken = asyncio.Event()
            with self._lock:
                fresh = self._messages[index:]
                ended = self.finished.is_set()
                if not fresh and not ended:
                    self._waiting.append((loop, woken))
            if fresh:
                index += len(fresh)
                for message in fresh:
                    yield message
                continue
            if ended:
                return
            try:
                await asyncio.wait_for(woken.wait(), HEARTBEAT_SECONDS)
            except TimeoutError:
                yield None
            finally:
                with self._lock, contextlib.suppress(ValueError):
                    self._waiting.remove((loop, woken))


class Runs:
    """The web app's turns by thread: at most one live run per thread, and the runs that
    ended less than `KEEP_SECONDS` ago. One lock guards it. A spoken message's answer
    is read aloud only when `speaking()` says so as its run starts. While `away()`, no
    run starts (`start`, `answer`). `on_change()` is called, on the run's worker, after
    each ``changed`` message a turn publishes (the copy of the mail is brought up to
    date behind it)."""

    def __init__(
        self,
        db_path: Path,
        *,
        speaking: Callable[[], bool] = lambda: False,
        away: Callable[[], bool] = lambda: False,
        turn_settings: Callable[[], engine.Settings] = settings,
        on_change: Callable[[], None] = lambda: None,
        scoped_answer: Callable[[str, str], str] | None = None,
        introduction: Meeting | None = None,
    ) -> None:
        self.db_path = db_path
        self.speaking = speaking
        self.away = away
        self.turn_settings = turn_settings
        self.on_change = on_change
        self.scoped_answer = scoped_answer
        self.introduction = introduction
        self._runs: dict[str, Run] = {}
        self._naming: set[str] = set()  # chats whose written name is on its way
        # chats whose naming gave the model to a person: named after their next turn
        self._owed_names: set[str] = set()
        # chats held for a delete or a save under way, with why: "deleting" or "saving"
        self._held: dict[str, str] = {}
        # the end (`Run.over`) of the run that started each picture or video job not yet
        # let start (`job_held`): only the event, so a job cancelled before it was let
        # start leaves no run behind
        self._jobs: dict[str, threading.Event] = {}
        self._lock = threading.Lock()

    def _get(self, thread_id: str) -> Run | None:
        """Under the lock: drop the runs past their keep time, then the thread's. A run
        whose generator is still being read (a summary after the answer) is kept, so a
        delete can wait for it (`settle`)."""
        now = time.monotonic()
        for kept, run in list(self._runs.items()):
            if (
                run.ended_at is not None
                and now - run.ended_at >= KEEP_SECONDS
                and run.drained.is_set()
            ):
                del self._runs[kept]
        return self._runs.get(thread_id)

    def get(self, thread_id: str) -> Run | None:
        """The thread's run, live or still joinable, or None."""
        with self._lock:
            return self._get(thread_id)

    def running(self, thread_id: str) -> bool:
        run = self.get(thread_id)
        return run is not None and not run.ended

    def any_running(self) -> bool:
        """True while a turn the web app started is running, in any thread."""
        with self._lock:
            return any(not run.ended for run in self._runs.values())

    def when_idle(self, work: Callable[[], None]) -> bool:
        """Run `work` under the lock, so no turn starts while it runs (`start` waits),
        when no turn runs and no chat is held for its delete or its save; True when it
        ran."""
        with self._lock:
            if self._held or any(not run.ended for run in self._runs.values()):
                return False
            work()
            return True

    def job_held(self, thread_id: str, job_id: str) -> str | None:
        """Why the job `job_id` of the chat `thread_id` may not start yet: ``"turn"``
        while the worker of the run that started it is at work (`Run.over`),
        ``"speech"`` while the answer of the chat's run is still being spoken
        (`Speech.over`); None once neither holds it (from then on it is not asked about
        again). A job no ``job`` message has named yet is the chat's run's: the run that
        made it has not published it yet."""
        with self._lock:
            current = self._runs.get(thread_id)
            over = self._jobs.get(job_id, None if current is None else current.over)
        if over is None:
            return None
        if not over.is_set():
            return "turn"
        speech = None if current is None else current.speech
        if speech is not None and not speech.over():
            return "speech"
        with self._lock:
            self._jobs.pop(job_id, None)
        return None

    def speech_over(self, thread_id: str) -> bool:
        """Whether nothing of the chat's run is being spoken (`Speech.over`)."""
        run = self.get(thread_id)
        return run is None or run.speech is None or run.speech.over()

    def naming(self, thread_id: str) -> bool:
        """True while the chat's written name is on its way."""
        with self._lock:
            return thread_id in self._naming

    def held(self, thread_id: str) -> str | None:
        """Why the chat is held (`hold`): ``"deleting"`` or ``"saving"``; None when it
        is not."""
        with self._lock:
            return self._held.get(thread_id)

    def deleting(self, thread_id: str) -> bool:
        """True while a delete of the chat is under way."""
        return self.held(thread_id) == "deleting"

    def hold(self, thread_id: str, reason: str) -> str:
        """Hold the chat for its delete or its save (`reason`: ``"deleting"`` or
        ``"saving"``), so no turn starts in it meanwhile: ``"held"``. Nothing is held
        when a turn runs there (``"busy"``) or it is held already (why it is)."""
        with self._lock:
            run = self._get(thread_id)
            if run is not None and not run.ended:
                return "busy"
            if thread_id in self._held:
                return self._held[thread_id]
            self._held[thread_id] = reason
            return "held"

    def release(self, thread_id: str, *, gone: bool) -> None:
        """End the chat's hold. When the chat is `gone`, its run kept for joining is
        dropped too: there is nothing left to join."""
        with self._lock:
            self._held.pop(thread_id, None)
            if gone:
                self._runs.pop(thread_id, None)

    def settle(self, thread_id: str) -> bool:
        """For a chat held for its delete, before it is erased: stop the work the
        engine still does in it after an answer (the summaries, a read-ahead:
        `engine.cancel`), and wait for the chat's run to read its generator to the end,
        at most `SHUTDOWN_SECONDS`, so nothing that work writes (a summary's model-call
        record) lands after the erase. False when it did not end in time."""
        engine.cancel(thread_id)
        run = self.get(thread_id)
        return run is None or run.drained.wait(SHUTDOWN_SECONDS)

    def start(
        self,
        thread_id: str,
        text: str,
        client_id: str,
        speak: bool = False,
        voice: TTSConfig = DEFAULT_TTS,
        attachments: Sequence[dict] = (),
        screen: snapshot.Snapshot
        | snapshot.NoScreen
        | chat_context.Selection
        | None = snapshot.NO_SCREEN,
        edit: bool = False,
        animate: bool = False,
        region: tuple[float, float, float, float] | None = None,
        voice_input: bool | None = None,
    ) -> Run | str:
        """The run a message belongs to: the one `client_id` started on this thread
        (running, or still joinable), else a new turn answering `text` and the files it
        carries (`attachments`, as its record holds them) with what it says is on the
        person's screen (`screen`, as `engine.run_turn` takes it), read aloud too
        in `voice` when audio was requested (`speak`) and `speaking()` is true; the
        speech of the chat's run before it is cancelled. With nothing started:
        ``"away"`` while `away()`, ``"busy"`` while another message's turn runs there
        or the chat is held for its delete or its save. Voice input gets conversational
        phrasing. Audio output is a separate preference."""
        with self._lock:
            if thread_id in self._held:
                return "busy"
            run = self._get(thread_id)
            if run is not None and run.answer is None and run.client_id == client_id:
                return run
            if self.away():
                return "away"
            if run is not None and not run.ended:
                return "busy"
            if run is not None and run.speech is not None:
                run.speech.cancel()
            speech = (
                Speech(time.monotonic(), voice, request=text)
                if speak and self.speaking()
                else None
            )
            # Older clients only signal a spoken message by requesting audio.
            spoken = voice_input if voice_input is not None else speech is not None
            run = Run(thread_id, text, client_id, speech=speech, voice_input=spoken)
            run.publish("turn", {"thread_id": thread_id, "client_id": client_id})
            self._runs[thread_id] = run
        options = self._options(
            run, allow_reaction=not attachments and not edit and not animate
        )
        if self.scoped_answer is not None:
            stream = engine.run_scoped_answer(
                thread_id,
                text,
                self.scoped_answer,
                voice_input=voice_input,
                db_path=self.db_path,
            )
        elif (
            speech is not None
            and not options.first_run
            and not attachments
            and not edit
            and not animate
            and (line := narration.performance(text, voice)) is not None
        ):
            # Keep the same thread lock, history, cancellation and terminal events.
            # A text model cannot perform (and can incorrectly deny) a vocal cue.
            stream = engine.run_scoped_answer(
                thread_id,
                text,
                lambda *_: line,
                voice_input=voice_input,
                db_path=self.db_path,
            )
        else:
            stream = engine.run_turn(
                thread_id,
                text,
                surface="web",
                voice_input=voice_input,
                settings=options,
                before_summary=run.yield_to_synthesis if speech else None,
                attachments=attachments,
                screen=screen,
                **({"edit": True, "region": region} if edit else {}),
                **({"animate": True} if animate else {}),
                db_path=self.db_path,
            )
        self._begin(run, stream)
        return run

    def _options(self, run: Run, *, allow_reaction: bool = False) -> engine.Settings:
        options = self.turn_settings()
        if not run.voice_input:
            return options
        if (
            allow_reaction
            and not options.first_run
            and narration.social_reaction(run.text)
        ):
            return replace(
                options, tools=(), reply_hint=speech_instruction(reaction=True)
            )
        hint = speech_instruction(joke=narration.asks_for_joke(run.text))
        return replace(options, reply_hint=hint)

    def answer(
        self,
        thread_id: str,
        request_id: str,
        yes: bool,
        *,
        client_id: str | None = None,
        voice: TTSConfig = DEFAULT_TTS,
    ) -> Run | str:
        """The run that continues the turn waiting on the question `request_id` with
        its answer (`engine.resolve_approval`). A voice continuation supplies a fresh
        `client_id` to address its own speech reader via a ``turn`` message. An ordinary
        decision keeps its original stream. Both cancel the preceding speech.
        ``"away"`` while `away()`; ``"decided"`` when that
        question is not waiting (answered already, or never asked); ``"busy"`` while a
        turn runs in the chat or it is held for its delete or its save. Nothing is
        started for any of them."""
        with self._lock:
            if self.away():
                return "away"
            if thread_id in self._held:
                return "busy"
            previous = self._get(thread_id)
            # A decision continues the original turn, even after a relaunch or
            # eviction. Its optional audio client id only controls playback.
            run = Run(
                thread_id,
                "yes" if yes else "no",
                client_id,
                answer=Answer(request_id, yes),
                voice_input=(
                    previous.voice_input
                    if previous and previous.decision_id == request_id
                    else record.approval_voice_input(
                        thread_id, request_id, db_path=self.db_path
                    )
                ),
            )
            try:
                stream = engine.resolve_approval(
                    thread_id,
                    request_id,
                    yes,
                    settings=self._options(run),
                    before_summary=run.yield_to_synthesis if client_id else None,
                    db_path=self.db_path,
                )
            except engine.ApprovalError:
                return "decided"
            if previous is not None and not previous.ended:
                return "busy"
            if previous is not None and previous.speech is not None:
                previous.speech.cancel()
            if client_id and self.speaking():
                run.speech = Speech(time.monotonic(), voice, request="")
            if client_id:
                run.publish("turn", {"thread_id": thread_id, "client_id": client_id})
            self._runs[thread_id] = run
        self._begin(run, stream)
        return run

    def _begin(self, run: Run, stream: Iterator[Event]) -> None:
        """Read `stream`, the run's engine generator, on a worker thread (`_work`)."""
        worker = threading.Thread(
            target=copy_context().run,
            args=(self._work, run, stream),
            name=f"turn-{run.thread_id}",
            daemon=True,
        )
        worker.start()

    def stop(self, thread_id: str) -> bool:
        """Stop the thread's running turn (`engine.cancel`), and its run's speech, which
        may still be going after the turn has ended. False when no turn runs."""
        with self._lock:
            run = self._get(thread_id)
            if run is not None and run.speech is not None:
                run.speech.cancel()
            if run is None or run.ended:
                return False
            run.stop_asked = True
        engine.cancel(thread_id)
        return True

    def stop_all(self) -> None:
        """Stop every running turn and every run's speech, and wait for each turn to
        be recorded as stopped (at most `SHUTDOWN_SECONDS` each)."""
        with self._lock:
            for run in self._runs.values():
                if run.speech is not None:
                    run.speech.cancel()
            live = [run for run in self._runs.values() if not run.ended]
            for run in live:
                run.stop_asked = True
        for run in live:
            engine.cancel(run.thread_id)
        for run in live:
            if not run.finished.wait(SHUTDOWN_SECONDS):
                log.warning("the turn in thread %s did not stop in time", run.thread_id)

    def _work(self, run: Run, stream: Iterator[Event]) -> None:
        """The worker: read the run's events to the end of its generator, then name
        the chat when this run gave it its first reply with text; then the run is
        `over`. A spoken run's speech hears each message as it is published, the
        ``done`` that always ends the run included. A job a ``job`` message names is
        the run's from then on (`job_held`)."""
        try:
            self._read(run, stream)
        finally:
            run.over.set()

    def _read(self, run: Run, stream: Iterator[Event]) -> None:
        events: list[Event] = []
        asked: dict[str, object] = {}  # each request's arguments, by its id
        # The trial keeps its transcript without copying it into diagnostics
        # or sending old answers to a title or read-ahead model.
        regular_chat = self.scoped_answer is None and volatile.current.get() is None
        thread = (
            conversations.get_thread(run.thread_id, db_path=self.db_path)
            if regular_chat and self.introduction is not None
            else None
        )
        meeting = bool(thread and thread.meeting)
        answered = (
            regular_chat
            and not meeting
            and self._replied(run.thread_id, otherwise=True)
        )
        naming = False
        try:
            for event in stream:
                if run.ended:
                    continue  # the loop's work after the answer: nobody is shown it
                events.append(event)
                if run.stop_asked:
                    # again on every event: a stop that came before the turn held its
                    # thread did not reach it
                    engine.cancel(run.thread_id)
                for message in _messages(event, asked, run.answer):
                    if message[0] == "done" and meeting:
                        if (
                            run.answer is None
                            and not message[1].get("stopped")
                            and not run.stop_asked
                        ):
                            try:
                                self.introduction.answered(
                                    run.thread_id,
                                    run.speech.yield_to_synthesis
                                    if run.speech
                                    else None,
                                )
                            except Exception:  # noqa: BLE001 - no private data in logs
                                log.warning("Could not start introductory note review")
                    elif message[0] == "done" and regular_chat:
                        # before done is published: from done on, the chat may be
                        # deleted, and its trace must not land after that
                        self._trace(run, events)
                        if not answered or self._owes_name(run.thread_id):
                            # so the screen's read of the list at the turn's end
                            # already says a name is on its way
                            naming = self._begin_naming(run.thread_id)
                    if message[0] == "job":
                        with self._lock:
                            self._jobs[message[1]["id"]] = run.over
                    self._publish(run, *message)
                    if message[0] == "changed":
                        self.on_change()
        except Exception:
            if run.ended:
                log.exception("the loop failed after the answer in %s", run.thread_id)
            else:
                log.exception("the turn in thread %s failed", run.thread_id)
        finally:
            run.drained.set()
        if not run.ended:  # it raised, or ended without done: no reader waits forever
            self._publish(run, "done", {"stopped": "model_error"})
        if naming:
            # The title model shares the same chip as speech generation.
            # A response is often still being synthesized after its last token.
            run.yield_to_synthesis()
            self._name(run.thread_id)

    @staticmethod
    def _publish(run: Run, event: str, data: dict) -> None:
        """Publish a message of the run, and hand it to the run's speech."""
        message_id = run.publish(event, data)
        if run.speech is not None:
            run.speech.hear(event, data, message_id)

    def _replied(self, thread_id: str, *, otherwise: bool) -> bool:
        """True when the chat holds a reply with text (`record.messages`); `otherwise`
        when the record could not be read, which is logged."""
        try:
            said = record.messages(thread_id, db_path=self.db_path)
        except Exception:
            log.exception("the replies of the chat %s could not be read", thread_id)
            return otherwise
        return any(message.role == "assistant" for message in said)

    def _begin_naming(self, thread_id: str) -> bool:
        """At the done of a turn that began with no reply in the chat: when the chat
        holds one now, this turn gave it its first, and the chat is `naming` from here.
        True when it is."""
        if not self._replied(thread_id, otherwise=False):
            return False
        with self._lock:
            self._naming.add(thread_id)
        return True

    def _owes_name(self, thread_id: str) -> bool:
        """Whether the chat's naming gave the model to a person's call (`_name`)."""
        with self._lock:
            return thread_id in self._owed_names

    def _name(self, thread_id: str) -> None:
        """Write the chat's name (`titles.name`), end `naming`, then read the chat ahead
        again, unless a turn runs in it by then. A failure is logged: the title it has
        stays, and the turn and its record are as they were. A naming call that gave the
        model to a person's call (`gateway.Preempted`) is no failure: nothing is
        written, and the name is owed to the chat's next turn (`_owes_name`)."""
        owed = False
        try:
            title = titles.name(thread_id, db_path=self.db_path)
            if title is not None:
                conversations.set_title(thread_id, title, db_path=self.db_path)
        except gateway.Preempted:
            owed = True
            log.info("the chat %s gave the model to a person; named later", thread_id)
        except Exception:
            log.exception("the name of the chat %s was not written", thread_id)
        finally:
            with self._lock:
                self._naming.discard(thread_id)
                if owed:
                    self._owed_names.add(thread_id)
                else:
                    self._owed_names.discard(thread_id)
        if self.running(thread_id):
            return  # a read-ahead would wait on the turn's own calls
        try:
            engine.read_ahead(
                thread_id, settings=self.turn_settings(), db_path=self.db_path
            )
        except Exception:
            log.exception("reading ahead the chat %s failed", thread_id)

    @staticmethod
    def _trace(run: Run, events: list[Event]) -> None:
        """Record the turn's trace, labelled with its chat. A trace is for looking back:
        one that can not be written is logged, and the turn goes on."""
        try:
            recorder.capture(run.text, events, thread_id=run.thread_id)
        except Exception:
            log.exception("the trace of the turn in %s was not written", run.thread_id)
