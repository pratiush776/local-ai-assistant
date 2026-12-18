"""What is put away while a video is made (`Keeper`): the chat models and the voice, which
need the memory the video engine takes. The media worker makes a video inside
`Keeper.making`, and a picture too when the machine file says so
(`machine.Pictures.put_away`).

The order matters. A hold on the models before the turns have ended would fail them, so:

1. **The door closes** (`away`): from now the app refuses a new message, a decision's
   answer and a model switch (`409 {"error": "away"}`), and its background work skips
   its tick (the sweeps, Mail's fetch ahead, the model's read-ahead and warm-ups).
2. **The turns end**: it waits until no turn runs (the turn that asked for the video ends
   right after its result).
3. **The models are put away** (`gateway.put_away`): from now any model call fails at once
   with `gateway.Away`; what was under way already finishes, and then every model this
   process loaded is unloaded (`gateway.release`).
4. **The voice is put away** (`voice.hold`, for the job's kind), whatever the person's
   switch.
5. The video (or the picture) is made.

A cancel or a delete of the job, or the worker stopping, during 2 or 3 ends it there. On
every ending, whatever happened, everything put away comes back, in the reverse order:
the voice is released, the models are brought back and the chosen model is warmed up in
the background (`warm`; not when the app is stopping), and the door opens.
"""

import logging
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager

from assistant import voice, volatile
from assistant.models import gateway

log = logging.getLogger(__name__)

WAIT_SECONDS = 0.2  # how often it looks again while it waits for the turns and calls


class Keeper:
    """The one keeper of the app. `running` says whether a turn runs; `warm` warms the
    chosen chat model up in the background, as at the app's start."""

    def __init__(self, running: Callable[[], bool], warm: Callable[[], None]) -> None:
        self._running = running
        self._warm = warm
        self._lock = threading.Lock()
        self._away: dict | None = None
        self._owner: volatile.Privacy | None = None

    def away(self) -> dict | None:
        """While the door is closed, the job it is closed for: ``{"job_id",
        "thread_id", "kind"}``, its kind ``"video"`` or ``"picture"``; else None.
        Only the session running a private job can see its identifiers."""
        with self._lock:
            if self._away is None:
                return None
            if self._owner is not None and self._owner is not volatile.current.get():
                return {**self._away, "thread_id": "private", "job_id": "private"}
            return dict(self._away)

    @contextmanager
    def making(
        self,
        job_id: str,
        thread_id: str,
        *,
        kind: str,
        ended: Callable[[], bool],
        stopping: threading.Event,
    ) -> Iterator[bool]:
        """Put everything away for the job `job_id` of the chat `thread_id`, of `kind`
        (``"video"`` or ``"picture"``), in the module's order, and yield True; yield
        False when the job `ended` (cancelled or deleted) or the worker is `stopping`
        before everything was put away, and nothing is to be made. Everything comes
        back however the block ends."""
        with self._lock:
            # A cancelled session loses its token before the renderer exits.
            # Keep ownership until the same lock clears the job.
            self._owner = volatile.current.get()
            self._away = {"job_id": job_id, "thread_id": thread_id, "kind": kind}
        held = voiced = False
        try:
            if not self._wait(self._running, ended, stopping):
                yield False
                return
            gateway.put_away()
            held = True
            if not self._wait(lambda: not gateway.settled(), ended, stopping):
                yield False
                return
            gateway.release()
            voice.hold(kind)
            voiced = True
            yield True
        finally:
            self._back(kind, held=held, voiced=voiced, stopping=stopping.is_set())

    @staticmethod
    def _wait(
        busy: Callable[[], bool], ended: Callable[[], bool], stopping: threading.Event
    ) -> bool:
        """Wait while `busy`. False when the job `ended` or the worker is `stopping`
        first."""
        while busy():
            if stopping.is_set() or ended():
                return False
            stopping.wait(WAIT_SECONDS)
        return not (stopping.is_set() or ended())

    def _back(self, kind: str, *, held: bool, voiced: bool, stopping: bool) -> None:
        """Bring back what was put away, each step on its own: one that fails is logged
        and the next is taken all the same, and the door always opens."""
        try:
            if voiced:
                try:
                    voice.release(kind)
                except Exception:
                    log.exception("the voice could not be brought back")
            if held:
                gateway.bring_back()
                if not stopping:  # warmed at a stop, it would stay loaded after it
                    try:
                        self._warm()
                    except Exception:
                        log.exception("the chat model could not be warmed up")
        finally:
            with self._lock:
                self._away = None
                self._owner = None
