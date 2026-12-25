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
for (`Runs.settle`). What the turn changed for every chat is worked out before ``done``
too (`reading.turn_ended`): what the person erased is in no file by then. An ended run
can still be joined for `KEEP_SECONDS`.

In a personal app the worker then takes the notes of what the person said, first of all
(`Runs._take_notes`, `assistant.notebook`): the next chat begins with them. One message
after another, those of earlier turns first when they were not come to. How far the chat
is read is kept in the database, so nothing is owed in memory, and what the app was closed
on is caught up with at its next start (`Runs.catch_up`). The chat is `noting` from the
turn's ``done`` until its notes are through. They never hold it up: a call that gave the
model to a person's call is made again once the model is free, and once the chat is needed
(`Run.needed`) the rest is left to the next turn's end.

A call that has just begun can not make way, though: the model hears nothing for the three
seconds it reads. In a spoken talk that is as long as the person's next words, and their
answer would wait for it. So a turn's first call is made at once, while its answer is
being spoken, unless they already say more (`Runs._saying_more`); any further one, and the
chat's name, only when it is not the person's turn to speak (`Runs._theirs`).

After an answer in the open first meeting it is asked, before the notes, whether the
person said goodbye with their message, which ends the meeting (`Runs._ask_goodbye`).
The page wants to know that while the answer is still being spoken: it asks where the
meeting stands once the answer is out, and is answered when it is told
(`Runs.wait_for_goodbye`).

A run that gave its chat the first reply with text also gives the chat a written name
(`titles`): the chat is `naming` from that turn's ``done`` until the name is written,
after the notes and in a pause, once no person's call has had the model for a moment. The
model writes both in its other place, so it still holds the chat. A naming call that gave
the model to a person's call (`gateway.Preempted`: another chat was opened, this one is
read again) is made again in the next pause. When the chat's next message comes first, the
name is owed, and written after that turn.

A spoken message can be sent `open`: the person may still be speaking. Its turn runs as
any other, but waits before a step that changes something, asks a question or sends
something out of the Mac until the message is `OPEN_SECONDS` old (`Runs._may_act`); from
the first such step on it is settled. Until then it can be taken back
(`Runs.take_back`), also after its ``done``: its work and its speech are stopped, and the
turn is erased, so the chat is as if the message had never been sent
(`conversations.take_back`). Its stream ends with ``done``, ``stopped: "taken_back"``.
The work after its answer waits for the speech to be read to its end, or, with no speech
being read, until `FOLLOW_SECONDS` after its ``done``.

A chat held for its delete or its save (`hold`) starts no turn until it is released.
While Splash is away (a video is being made: `media.keeper`), no turn starts and no
question is answered; that is decided under the same lock that registers a run, so the
keeper's wait for the running turns sees every turn that started.

A spoken message (`Runs.start` with ``speak``) or a voiced decision (`Runs.answer`
with a fresh client ID) gets a `speech.Speech` while speaking is available. It
hears each message as it is published, and which tool the model has named, without
changing the agent or its record.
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
import math
import threading
import time
from collections.abc import AsyncIterator, Callable, Iterator, Sequence
from contextvars import copy_context
from dataclasses import dataclass, replace
from pathlib import Path

from assistant import meeting, notebook, surface, volatile
from assistant.agent import engine, goodbye, notes, reading, security, snapshot
from assistant.api import labels, narration
from assistant.api.speech import Speech
from assistant.conversations import record, take_back, titles
from assistant.conversations import store as conversations
from assistant.events import Event
from assistant.models import gateway
from assistant.today import chat_context
from assistant.trace import recorder
from assistant.voice.tts import DEFAULT_TTS, TTSConfig

log = logging.getLogger(__name__)
log.addFilter(volatile.public_record)

KEEP_SECONDS = 60.0  # how long an ended run can still be joined
HEARTBEAT_SECONDS = 10.0  # the longest silence on a stream before a comment line
SHUTDOWN_SECONDS = 10.0  # how long shutdown waits for each stopped turn's record
OPEN_SECONDS = 1.5  # the age an open message reaches before anything is done for it
FOLLOW_SECONDS = 4.0  # how long after an open run's `done` the work after it waits
NAME_SECONDS = 60.0  # how long the naming of a chat is tried when it has to make way
NOTES_SECONDS = 60.0  # ...and how long the notes of one message are
PAUSE_SECONDS = 8.0  # how long nobody talks before it is not the person's turn any more
SPEAKS_ON_SECONDS = 1.0  # how long Splash is still heard when a call may begin
TOLD_SECONDS = 10.0  # how long the page waits to be told that somebody said goodbye
_TURN_SECONDS = 0.1  # how often a worker that waits for its moment looks again
TAKEN_BACK = {"stopped": "taken_back"}  # the ``done`` of a turn taken back


def settings() -> engine.Settings:
    """A web turn's settings: every surface's (`surface.settings`), the whole menu, and
    a change the app can put back is made at once, since the page shows it with an Undo
    (`agent.changes`).

    Any other tool that changes something asks first: the turn's stream ends at the
    question (`_messages`), and the question waits in the record until it is answered
    (`Runs.answer`) or a message is sent instead. Only the person can send an email.
    A menu cut down to the tools that only read was tried first: the model, told nothing of it, kept
    reaching for the missing tools and the turn ended as a repeat."""
    return replace(surface.settings(), at_once=True)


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
    request id, from its ``tool_call`` on. For a change made without a question that is
    its ``change`` instead, the part of the turn it is read back as (`engine.turns`). A
    list or an item a tool showed is its ``show`` (`snapshot.show`), items a tool changed
    its ``changed`` (``{"refs"}``), a change of before that was taken back its ``undone``
    (``{"request_id", "undo"}``). A
    background job a tool started (a picture) is its ``job``, whose data is the job.
    The answer's sources, from the turn's ``citations``, are its ``sources``: everything
    the turn read, each with whether the answer cites it (none when it read nothing).
    The sentence a turn ends with is
    left out (the screen says how a turn ended in its own words), except one written at
    the turn, which names what only the backend knows (``"written"``: a model that can
    not see the message's pictures, and those that can): it is a ``delta`` with
    ``"ending": true``. A tool the model has named while it still writes the request is
    a ``naming`` with the sentence for that (`labels.naming`), none when there is no
    such sentence. A question ends the turn's stream: its ``decision``, then ``done`` with
    ``needs_decision``. In the run of an `answer`, the answered request's events say
    what became of it: its ``tool_call`` is shown for a yes only (the change being
    made), and its ``tool_result`` becomes its ``outcome``, which carries the fact line
    of a change that was made, to be spoken (``spoken``); the page does not draw it; and
    ``undo`` when the change can be undone. ``back``, there and in a ``change``, is
    spoken too: what is said of the wrong change it was made in place of."""
    answered = answer is not None and event.data.get("request_id") == answer.request_id
    if event.kind == "delta":
        if event.data.get("ending"):
            if event.data.get("written"):
                return [("delta", {"text": event.text, "ending": True})]
            return []  # the screen says how a turn ended in its own words
        after = {"after_receipt": True} if event.data.get("after_receipt") else {}
        return [("delta", {"text": event.text, **after})]
    if event.kind == "naming":
        label = labels.naming(event.text, event.data["what"])
        return [("naming", {"label": label})] if label is not None else []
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
            outcome = {
                "request_id": answer.request_id,
                "outcome": ("done" if ok else "failed") if answer.yes else "declined",
            }
            for key in ("spoken", "back", "undo"):
                if key in event.data:
                    outcome[key] = event.data[key]
            return [("outcome", outcome)]
        if "change" in event.data:
            change = {
                "change": event.data["change"],
                "outcome": "done",
                "undo": event.data.get("undo"),
            }
            if "back" in event.data:
                change["back"] = event.data["back"]
            return [("change", change)]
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
    if event.kind in ("show", "changed", "undone"):
        return [(event.kind, event.data)]
    if event.kind == "job":
        return [("job", event.data["job"])]
    if event.kind == "citations":
        return [("sources", {"sources": event.data["sources"]})]
    if event.kind == "done":
        return [("done", {"stopped": event.data.get("stopped")})]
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
    included).

    `open` says that the message can be taken back while it is not `settled`; `before`
    is how the chat stood before it (None for a run that is not open), and `owed` whether
    a name was owed to the chat then. `hurry` wakes what waits on an open run: it was
    taken back or stopped, or its chat is needed. `needed` is set only then: another run
    begins there, the message is taken back, the chat is held, or the app ends. `told` is
    clear only while it is being asked whether they said goodbye with the message."""

    def __init__(
        self,
        thread_id: str,
        text: str,
        client_id: str | None,
        answer: Answer | None = None,
        speech: Speech | None = None,
        before: take_back.Mark | None = None,
        owed: bool = False,
    ) -> None:
        self.thread_id = thread_id
        self.text = text
        self.client_id = client_id
        self.answer = answer
        self.speech = speech
        self.before = before
        self.owed = owed
        self.started = time.monotonic()
        self.settled = False
        self.taken = False
        self.hurry = threading.Event()
        self.needed = threading.Event()
        self.named = False  # its worker wrote the chat's name
        self.trace_id: str | None = None  # of its trace, once it is written
        self.stop_asked = False
        self.ended_at: float | None = None
        self.finished = threading.Event()
        self.drained = threading.Event()
        self.over = threading.Event()
        self.told = threading.Event()
        self.told.set()
        self._messages: list[Message] = []
        self._waiting: list[tuple[asyncio.AbstractEventLoop, asyncio.Event]] = []
        self._lock = threading.Lock()

    def yield_to_synthesis(self) -> None:
        """The work after the answer waits here: for the speech to be read to its end,
        and, of an open message with no speech being read, `FOLLOW_SECONDS`."""
        read = self.speech is not None and self.speech.yield_to_synthesis()
        if self.open and not read and self.ended_at is not None:
            left = self.ended_at + FOLLOW_SECONDS - time.monotonic()
            self.hurry.wait(max(0.0, left))

    def leave_to_the_chat(self) -> None:
        """Its chat is needed: the work after the answer ends as soon as it can."""
        self.needed.set()
        self.hurry.set()

    @property
    def open(self) -> bool:
        return self.before is not None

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
    ) -> None:
        self.db_path = db_path
        self.speaking = speaking
        self.away = away
        self.turn_settings = turn_settings
        self.on_change = on_change
        self.scoped_answer = scoped_answer
        self._runs: dict[str, Run] = {}
        self._naming: set[str] = set()  # chats whose written name is on its way
        # chats whose naming gave the model to a person: named after their next turn
        self._owed_names: set[str] = set()
        # chats whose notes are on their way, each with the run whose worker takes them
        self._noting: dict[str, Run] = {}
        self._pen = threading.Lock()  # one worker takes notes at a time
        self._heard_at = -math.inf  # when a next message was last heard to begin
        self._ending = threading.Event()  # the app ends
        # chats held for a delete or a save under way, with why: "deleting" or "saving"
        self._held: dict[str, str] = {}
        self._taking: set[str] = set()  # chats whose latest message is being taken back
        # the end (`Run.over`) of the run that started each picture or video job not yet
        # let start (`job_held`): only the event, so a job cancelled before it was let
        # start leaves no run behind
        self._jobs: dict[str, threading.Event] = {}
        self._lock = threading.Lock()

    def _get(self, thread_id: str) -> Run | None:
        """Under the lock: drop the runs past their keep time, then the thread's. A run
        whose worker is still at work (a summary after the answer, the chat's name) is
        kept, so a delete can wait for it (`settle`) and what comes next can hurry it."""
        now = time.monotonic()
        for kept, run in list(self._runs.items()):
            if (
                run.ended_at is not None
                and now - run.ended_at >= KEEP_SECONDS
                and run.over.is_set()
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
        when no turn runs, no chat is held for its delete or its save and no message is
        being taken back; True when it ran."""
        with self._lock:
            if (
                self._held
                or self._taking
                or any(not run.ended for run in self._runs.values())
            ):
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

    def begins(self) -> None:
        """The person has begun to say their next message, in this chat or a new one."""
        self._heard_at = time.monotonic()

    def noting(self, thread_id: str) -> bool:
        """True while notes of what was said in the chat are on their way."""
        with self._lock:
            return thread_id in self._noting

    def wait_for_goodbye(self, thread_id: str | None) -> None:
        """Return once it is told whether the person said goodbye with the last message of
        the chat (`_ask_goodbye`), after `TOLD_SECONDS` at most."""
        run = None if thread_id is None else self.get(thread_id)
        if run is not None:
            run.told.wait(TOLD_SECONDS)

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
        when a turn runs there or its message is being taken back (``"busy"``) or it is
        held already (why it is). An open message there is settled."""
        with self._lock:
            run = self._get(thread_id)
            if thread_id in self._taking or (run is not None and not run.ended):
                return "busy"
            if thread_id in self._held:
                return self._held[thread_id]
            self._held[thread_id] = reason
            if run is not None:
                run.settled = True
                run.leave_to_the_chat()
            return "held"

    def release(self, thread_id: str, *, gone: bool) -> None:
        """End the chat's hold. When the chat is `gone`, its run kept for joining is
        dropped too, since there is nothing left to join, and its words leave the model
        server's memory (`reading.gone`)."""
        with self._lock:
            self._held.pop(thread_id, None)
            if gone:
                self._runs.pop(thread_id, None)
        if gone:
            reading.gone(thread_id)

    def settle(self, thread_id: str) -> bool:
        """For a chat held for its delete, before it is erased: stop the work the
        engine still does in it while nobody waits, and wait for its end: first what the
        chat's run does after its answer, then the summaries and read-aheads of others
        (`engine.settle_background`), each at most `SHUTDOWN_SECONDS`. So nothing that
        work writes (a summary, its model-call record) lands after the erase. False when
        it did not end in time."""
        run = self.get(thread_id)
        if run is not None and not self._drained(run):
            return False
        return engine.settle_background(thread_id, timeout=SHUTDOWN_SECONDS)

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
        pasted: Sequence[str] = (),
        voice_input: bool | None = None,
        open: bool = False,
    ) -> Run | str:
        """The run a message belongs to: the one `client_id` started on this thread
        (running, or still joinable), else a new turn answering `text` and the files it
        carries (`attachments`, as its record holds them) with what it says is on the
        person's screen (`screen`, as `engine.run_turn` takes it), read aloud too
        in `voice` when audio was requested (`speak`) and `speaking()` is true; the
        speech of the chat's run before it is cancelled. With nothing started:
        ``"away"`` while `away()`, ``"busy"`` while another message's turn runs there
        or the chat is held for its delete or its save. `voice_input` says whether the
        message was spoken; whether the answer is read aloud is a separate choice.
        `pasted` are the texts the person pasted into it.
        `open`: it can be taken back (`take_back`)."""
        with self._lock:
            if thread_id in self._held or thread_id in self._taking:
                return "busy"
            run = self._get(thread_id)
            if run is not None and run.answer is None and run.client_id == client_id:
                return run
            if self.away():
                return "away"
            if run is not None and not run.ended:
                return "busy"
            if run is not None:
                run.leave_to_the_chat()
                if run.speech is not None:
                    run.speech.cancel()
            speech = (
                Speech(time.monotonic(), voice, request=text)
                if speak and self.speaking()
                else None
            )
            before = take_back.mark(thread_id, db_path=self.db_path) if open else None
            owed = thread_id in self._owed_names
            run = Run(
                thread_id, text, client_id, speech=speech, before=before, owed=owed
            )
            run.publish("turn", {"thread_id": thread_id, "client_id": client_id})
            self._runs[thread_id] = run
        options = self.turn_settings()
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
                before_summary=run.yield_to_synthesis if speech or open else None,
                before_acting=(lambda: self._may_act(run)) if open else None,
                attachments=attachments,
                screen=screen,
                **({"edit": True, "region": region} if edit else {}),
                **({"animate": True} if animate else {}),
                **({"pasted": pasted} if pasted else {}),
                db_path=self.db_path,
            )
        self._begin(run, stream)
        return run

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
            if thread_id in self._held or thread_id in self._taking:
                return "busy"
            previous = self._get(thread_id)
            run = Run(
                thread_id,
                "yes" if yes else "no",
                client_id,
                answer=Answer(request_id, yes),
            )
            try:
                stream = engine.resolve_approval(
                    thread_id,
                    request_id,
                    yes,
                    settings=self.turn_settings(),
                    before_summary=run.yield_to_synthesis if client_id else None,
                    db_path=self.db_path,
                )
            except engine.ApprovalError:
                return "decided"
            if previous is not None and not previous.ended:
                return "busy"
            if previous is not None:
                previous.needed.set()
                if previous.speech is not None:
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
        if self.scoped_answer is None:
            reading.turn_begins(run.thread_id, db_path=self.db_path)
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
            run.hurry.set()
        engine.cancel(thread_id)
        return True

    def _may_act(self, run: Run) -> bool:
        """Before a step that can not be undone, on the open run's worker: wait until its
        message is `OPEN_SECONDS` old. True settles it: it can not be taken back any
        more. False when it was taken back or stopped."""
        run.hurry.wait(max(0.0, run.started + OPEN_SECONDS - time.monotonic()))
        with self._lock:
            if run.taken or run.stop_asked:
                return False
            run.settled = True
            return True

    def take_back(self, thread_id: str, client_id: str) -> bool:
        """Take back the message `client_id`, when it is the chat's latest, was sent
        `open` and is not settled: its speech and its work are stopped, its worker is
        waited for as a delete does (`settle`), and its turn is erased
        (`conversations.take_back`). No turn starts in the chat meanwhile. False when it
        stands: also when its worker did not end in time, which stops it only."""
        with self._lock:
            run = self._get(thread_id)
            if (
                run is None
                or not run.open
                or run.client_id != client_id
                or run.settled
                or run.taken
                or thread_id in self._held
            ):
                return False
            run.taken = True
            self._taking.add(thread_id)
            run.leave_to_the_chat()
            if run.speech is not None:
                run.speech.cancel()
        try:
            if not self._drained(run):
                log.warning("the turn taken back in %s did not stop in time", thread_id)
                with self._lock:
                    run.taken, run.settled = False, True
                    run.stop_asked = True
                return False
            take_back.erase(
                thread_id,
                run.before,
                named=run.named,
                trace_id=run.trace_id,
                db_path=self.db_path,
            )
            with self._lock:
                self._runs.pop(thread_id, None)
                self._naming.discard(thread_id)
                if run.owed:
                    self._owed_names.add(thread_id)
            return True
        finally:
            with self._lock:
                self._taking.discard(thread_id)

    @staticmethod
    def _drained(run: Run) -> bool:
        """Cancel the run's work until its worker has read the generator to its end, at
        most `SHUTDOWN_SECONDS`. Asked again and again: a cancel that comes before the
        turn holds its thread, or before its summary began, does not reach it."""
        deadline = time.monotonic() + SHUTDOWN_SECONDS
        while time.monotonic() < deadline:
            engine.cancel(run.thread_id)
            if run.drained.wait(0.05):
                return True
        return False

    def stop_all(self) -> None:
        """Stop every running turn and every run's speech, and wait for each turn to
        be recorded as stopped (at most `SHUTDOWN_SECONDS` each)."""
        self._ending.set()
        with self._lock:
            for run in self._runs.values():
                if run.speech is not None:
                    run.speech.cancel()
            live = [run for run in self._runs.values() if not run.ended]
            for run in live:
                run.stop_asked = True
            for run in self._runs.values():
                run.leave_to_the_chat()
        for run in live:
            engine.cancel(run.thread_id)
        for run in live:
            if not run.finished.wait(SHUTDOWN_SECONDS):
                log.warning("the turn in thread %s did not stop in time", run.thread_id)

    def _work(self, run: Run, stream: Iterator[Event]) -> None:
        """The worker: read the run's events to the end of its generator, then ask whether
        the first meeting is over, take the notes of what was said, and name the chat when
        this run gave it its first reply with text; then the run is `over`. One taken back
        ends with nothing done after its generator. A spoken run's speech hears each
        message as it is published, the ``done`` that always ends the run included. A job a
        ``job`` message names is the run's from then on (`job_held`)."""
        try:
            self._read(run, stream)
        finally:
            run.told.set()
            self._notes_through(run)
            run.over.set()

    def _read(self, run: Run, stream: Iterator[Event]) -> None:
        events: list[Event] = []
        asked: dict[str, object] = {}  # each request's arguments, by its id
        # The trial keeps its transcript without copying it into diagnostics
        # or sending old answers to a title model.
        regular_chat = self.scoped_answer is None and volatile.current.get() is None
        answered = regular_chat and self._replied(run.thread_id, otherwise=True)
        naming = changed = noting = asking = False
        try:
            for event in stream:
                if run.ended:
                    continue  # the loop's work after the answer: nobody is shown it
                events.append(event)
                if run.stop_asked or run.taken:
                    # again on every event: a stop that came before the turn held its
                    # thread did not reach it
                    engine.cancel(run.thread_id)
                for message in _messages(event, asked, run.answer):
                    if message[0] == "done" and regular_chat:
                        # before done is published: from done on, the chat may be
                        # deleted, and its trace must not land after that
                        self._trace(run, events)
                        if not answered or self._owes_name(run.thread_id):
                            # so the screen's read of the list at the turn's end
                            # already says a name is on its way
                            naming = self._begin_naming(run.thread_id)
                        noting = self._begin_notes(run)
                        asking = self._begin_asking(run)
                    if message[0] == "done":
                        changed = self._turn_ended(run.thread_id)
                        if run.taken:
                            message = ("done", TAKEN_BACK)
                    if message[0] == "job":
                        with self._lock:
                            self._jobs[message[1]["id"]] = run.over
                    self._publish(run, *message)
                    if message[0] == "changed":
                        self.on_change()
                if run.speech is not None:
                    self._say_what_starts(run, event)
        except Exception:
            if run.ended:
                log.exception("the loop failed after the answer in %s", run.thread_id)
            else:
                log.exception("the turn in thread %s failed", run.thread_id)
        finally:
            run.drained.set()
        if run.taken:
            if not run.ended:
                self._publish(run, "done", TAKEN_BACK)
            return
        if not run.ended:  # it raised, or ended without done: no reader waits forever
            changed = self._turn_ended(run.thread_id)
            noting = regular_chat and self._begin_notes(run)
            self._publish(run, "done", {"stopped": "model_error"})
        if naming or changed or noting or asking:
            # The model shares the same chip as speech generation.
            # A response is often still being synthesized after its last token.
            run.yield_to_synthesis()
        if asking:
            self._ask_goodbye(run)
        if changed:
            reading.ready(run.thread_id, db_path=self.db_path)
        if noting:
            self._take_notes(run)
            self._notes_through(run)
        if asking and self._ended(run):
            reading.over(run.thread_id, db_path=self.db_path)
        if naming and not run.taken:
            self._name(run)

    def _turn_ended(self, thread_id: str) -> bool:
        """What the turn that ends in the chat changed for every chat
        (`reading.turn_ended`): whether the chat has to be read again."""
        return self.scoped_answer is None and reading.turn_ended(
            thread_id, db_path=self.db_path
        )

    @staticmethod
    def _publish(run: Run, event: str, data: dict) -> None:
        """Publish a message of the run, and hand it to the run's speech."""
        message_id = run.publish(event, data)
        if run.speech is not None:
            run.speech.hear(event, data, message_id)

    @staticmethod
    def _say_what_starts(run: Run, event: Event) -> None:
        """Tell the run's speech of the tool the model has named, so it can say what
        Splash does now, also where the screen gets no message for it; and of a web
        look-up as it begins after the yes it waited for."""
        if event.kind == "naming":
            run.speech.named(event.text, event.data["what"])
        elif (
            event.kind == "tool_call"
            and event.text in security.WEB
            and run.answer is not None
            and event.data["request_id"] == run.answer.request_id
            and run.answer.yes
        ):
            run.speech.named("web", None)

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
        True when it is. A meeting's chat keeps the name it was made with."""
        if self._is_a_meeting(thread_id) or not self._replied(
            thread_id, otherwise=False
        ):
            return False
        with self._lock:
            self._naming.add(thread_id)
        return True

    def _is_a_meeting(self, thread_id: str) -> bool:
        try:
            return meeting.opening(thread_id, db_path=self.db_path) is not None
        except Exception:
            log.exception("how the chat %s opened could not be read", thread_id)
            return False

    def _owes_name(self, thread_id: str) -> bool:
        """Whether the chat's naming gave the model to a person's call (`_name`)."""
        with self._lock:
            return thread_id in self._owed_names

    def _name(self, run: Run) -> None:
        """Write the chat's name (`titles.name`) and end `naming`. A failure is
        logged: the title it has stays, and the turn and its record are as they were.
        To have made way until the next message (`gateway.Preempted`) is no failure:
        nothing is written, and the name is owed to the chat's next turn
        (`_owes_name`). Nothing is written either once the run was taken back."""
        thread_id, owed = run.thread_id, False
        try:
            title = self._in_a_pause(
                lambda: titles.name(thread_id, db_path=self.db_path),
                NAME_SECONDS,
                run.needed,
            )
            if title is not None:
                with self._lock:
                    if not run.taken:
                        conversations.set_title(thread_id, title, db_path=self.db_path)
                        run.named = True
        except gateway.Preempted:
            owed = True
            log.info("the chat %s gave the model to a person; named later", thread_id)
        except Exception:
            log.exception("the name of the chat %s was not written", thread_id)
        finally:
            with self._lock:
                if not run.taken:  # else `take_back` puts both as they were
                    self._naming.discard(thread_id)
                    if owed:
                        self._owed_names.add(thread_id)
                    else:
                        self._owed_names.discard(thread_id)

    def _in_a_pause[T](
        self, job: Callable[[], T], seconds: float, needed: threading.Event
    ) -> T:
        """What a `job` of Splash's own returns, done in a pause (`gateway.wait_unwanted`)
        that is not the person's turn, since a call that has begun holds up their next
        words for a moment. One that gave the model to a person's call is done again in
        the next. `gateway.Preempted` is raised `seconds` from now, or once `needed`."""
        until = time.monotonic() + seconds
        while self._wait_for_a_moment(needed) and gateway.wait_unwanted(until, needed):
            with contextlib.suppress(gateway.Preempted):
                return job()
        raise gateway.Preempted("a job of Splash's own")

    def _begin_asking(self, run: Run) -> bool:
        """At the done of a turn: whether its chat is the open first meeting, so the
        worker asks whether they said goodbye (`_ask_goodbye`); it is not `told` yet from
        here."""
        open_in = meeting.State(meeting.TALKING, run.thread_id)
        try:
            if meeting.state(self.db_path) != open_in:
                return False
        except Exception:
            log.exception("where the first meeting stands could not be read")
            return False
        run.told.clear()
        return True

    def _ask_goodbye(self, run: Run) -> None:
        """Ask whether they said goodbye with the message just answered (`meeting.leaves`),
        and end the meeting when they did. Not once the chat is needed: they said more, or
        took it back. When it can not be told the talk goes on, as after any message."""
        try:
            if run.needed.is_set():
                return
            turn_id = meeting.leaves(run.thread_id, db_path=self.db_path)
            if turn_id is None:
                return
            with self._lock:
                if not run.needed.is_set():
                    meeting.end(run.thread_id, turn_id, db_path=self.db_path)
        except gateway.Preempted:
            log.info("the question about a goodbye gave the model to a person")
        except Exception:
            log.exception("whether they said goodbye could not be told")
        finally:
            run.told.set()

    def _ended(self, run: Run) -> bool:
        """Whether the first meeting ended in the run's chat, and nobody said more."""
        try:
            stands = meeting.state(self.db_path)
        except Exception:
            log.exception("where the first meeting stands could not be read")
            return False
        done = meeting.State(meeting.DONE, run.thread_id)
        return stands == done and not run.needed.is_set()

    def _theirs(self) -> bool:
        """Whether it is the person's turn to speak, or their answer is under way: a call
        that begins now would hold them up. In a spoken talk it is their turn from just
        before Splash's last sound until nobody has said anything for `PAUSE_SECONDS`.
        What they type is not known before they send it."""
        with self._lock:
            runs = list(self._runs.values())
        if any(not run.ended for run in runs):
            return True
        now, spoken = time.monotonic(), [run for run in runs if run.speech is not None]
        last = max(spoken, key=lambda run: run.started, default=None)
        if last is None:
            return now - self._heard_at < PAUSE_SECONDS
        until = last.speech.heard_until()
        if until >= now + SPEAKS_ON_SECONDS and self._heard_at < last.started:
            return False
        return now - max(until, self._heard_at) < PAUSE_SECONDS

    def _saying_more(self) -> bool:
        """Whether they have begun their next message since they sent the last one."""
        with self._lock:
            sent = [run.started for run in self._runs.values()]
        return self._heard_at > max(sent, default=-math.inf)

    def _wait_for_a_moment(self, needed: threading.Event) -> bool:
        """Wait until it is not the person's turn (`_theirs`). False once `needed`."""
        while self._theirs():
            if needed.wait(_TURN_SECONDS):
                return False
        return not needed.is_set()

    def _begin_notes(self, run: Run) -> bool:
        """At the done of a turn: whether a message of its chat waits for its notes,
        which the worker then takes; the chat is `noting` from here."""
        try:
            if not notebook.waits(run.thread_id, db_path=self.db_path):
                return False
        except Exception:
            log.exception("whether notes are to be taken could not be read")
            return False
        with self._lock:
            self._noting[run.thread_id] = run
        return True

    def _notes_through(self, run: Run) -> None:
        """The chat is `noting` no more, unless a later run of it is."""
        with self._lock:
            if self._noting.get(run.thread_id) is run:
                del self._noting[run.thread_id]

    def _take_notes(self, run: Run) -> None:
        """Take the notes of every message of the chat that waits for them, until it is
        needed, also while another chat's are taken. A failure is logged; the messages
        not come to are read after the next turn."""
        try:
            self._note_all(run.thread_id, run.needed, lambda: run.taken)
        except gateway.Preempted:
            log.info("the notes of a talk gave the model to a person; taken later")
        except Exception:
            log.exception("the notes of a talk were not taken")

    def read_instructions(self) -> None:
        """Have the model read what the small jobs after an answer begin with, unless it
        is kept (`gateway.read_instructions`): on a new Mac, and after an update of the
        app, the first of each would do that in the middle of a talk. For a thread of its
        own, as the app starts. One that finds no pause, or fails, does it then."""
        for job in (goodbye, notes, titles):
            try:
                self._in_a_pause(
                    lambda job=job: gateway.read_instructions(
                        job.PURPOSE, job.INSTRUCTIONS
                    ),
                    NOTES_SECONDS,
                    self._ending,
                )
            except gateway.Preempted:
                log.info("what the %s begin with is read with the first", job.PURPOSE)
            except Exception:
                log.exception("what the %s begin with was not read", job.PURPOSE)

    def catch_up(self) -> None:
        """Take the notes that wait in the chats of the last days: people say the last
        thing of the day and close the app. For a thread of its own, as the app starts.
        One that made way for a person is taken when the model is free again; a chat that
        fails is logged and left to its next turn."""
        try:
            chats = notebook.left_over(db_path=self.db_path)
        except Exception:
            log.exception("the chats with notes to take could not be read")
            return
        for thread_id in chats:
            while self._wait_for_a_moment(self._ending):
                try:
                    self._note_all(thread_id, self._ending, lambda: False)
                except gateway.Preempted:
                    continue
                except Exception:
                    log.exception("the notes of an earlier talk were not taken")
                break

    def _note_all(
        self, thread_id: str, needed: threading.Event, taken: Callable[[], bool]
    ) -> None:
        """Take the notes of the chat's messages that wait for them, oldest first, until
        none does or `needed` is set: the first at once, unless they already say more,
        any other when it holds nobody up. One that gave the model to a person's call is
        taken again, as any job is (`_in_a_pause`), for `NOTES_SECONDS`; then it raises
        `gateway.Preempted`."""
        more = not self._saying_more() or self._wait_for_a_moment(needed)
        until = time.monotonic() + NOTES_SECONDS
        while more:
            try:
                more = self._note_next(thread_id, needed, taken)
            except gateway.Preempted:
                if not gateway.wait_unwanted(until, needed, lane="alongside"):
                    raise
            else:
                until = time.monotonic() + NOTES_SECONDS
            more = more and self._wait_for_a_moment(needed)

    def _note_next(
        self, thread_id: str, needed: threading.Event, taken: Callable[[], bool]
    ) -> bool:
        """Take the notes of the chat's next message (`notes.take`), once no other worker
        takes any; whether another one waits. Nothing once `needed` is set while it waits,
        and nothing is kept of a message that was `taken` back meanwhile."""
        while not self._pen.acquire(timeout=_TURN_SECONDS):
            if needed.is_set():
                return False
        try:
            if needed.is_set():
                return False
            message = notebook.next_message(thread_id, db_path=self.db_path)
            if message is None:
                return False
            found = notes.take(message.lines, message.before, message.said, message.day)
            if taken():
                return False
            notebook.keep(message, found, db_path=self.db_path)
            return notebook.waits(thread_id, db_path=self.db_path)
        finally:
            self._pen.release()

    @staticmethod
    def _trace(run: Run, events: list[Event]) -> None:
        """Record the turn's trace, labelled with its chat. A trace is for looking back:
        one that can not be written is logged, and the turn goes on."""
        try:
            traced = recorder.capture(run.text, events, thread_id=run.thread_id)
            run.trace_id = traced.get("turn_id")
        except Exception:
            log.exception("the trace of the turn in %s was not written", run.thread_id)
