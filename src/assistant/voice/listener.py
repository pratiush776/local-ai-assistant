"""One in-memory microphone, shared by press-to-talk and hands-free.

Detection never waits for the MLX worker. At most one preview per microphone
runs at a time. Results are collected on the next frame or explicit poll.
"""

import re
from collections import deque
from concurrent.futures import Future
from contextvars import copy_context
from dataclasses import dataclass
from time import monotonic

from . import recognition, runtime, stt, vad

_FRAME = vad.FRAME * 2
_PAD = 300 * 32  # 32 bytes per millisecond of 16 kHz mono PCM16
_PREVIEW = 224 * 32
_MAX_BUFFER = 180 * 32_000
_MAX_TURN = 15 * 60  # fail closed on runaway input, never submit a fragment
# How long the quiet after a turn is, in ms: when its message can be taken back, and when
# the words sound unfinished or the message can not be taken back.
_SHORT_MS = 448
_LONG_MS = 1248
# How long the sound of the last ended turn is kept for `reopen`, in seconds.
KEEP_SECONDS = 6
# How sure the detector is that a frame is speech, from 0 to 1: a turn begins with frames
# over the first, and goes on with frames over the second.
_BEGINS = 0.5
_GOES_ON = 0.35
# A turn is clear when the detector is this sure of its sounding frames, on average, and
# the recognizer of each of its words. A cough, a sneeze or a laugh is often recognized as
# "Yeah." and mostly lies under one of the two; one word of a person's hardly ever does.
_CLEAR = 0.8
_CERTAIN = 0.8


@dataclass
class Decoding:
    future: Future[list[stt.Word]]
    started: float
    endpoint_ms: int = 0
    window_complete: bool = False
    reopened: bool = False
    clear: bool = False


@dataclass(frozen=True)
class Ended:
    """The sound of a turn that ended, as it stood: what `reopen` puts back in front."""

    pcm: bytes
    prefix: list[stt.Word]
    offset: float
    at: float


def _alike(before: str, now: str) -> str:
    """The words `now` begins with that `before` begins with too, as they are written."""
    end = 0
    for word, same in zip(re.finditer(r"\S+", now), before.split(), strict=False):
        if word[0] != same:
            break
        end = word.end()
    return now[:end]


class Listener:
    def __init__(self, mode: str):
        self.mode = mode
        self.patience = "closed"
        self.last: Ended | None = None
        self.probability = vad.Silero()
        self.pending: deque[Decoding] = deque()
        self.preview: Decoding | None = None
        self.candidate: Decoding | None = None
        self.rest = b""
        self._reset()
        runtime.wake()  # the microphone opens: both engines are needed in a moment

    def _reset(self):
        self._discard_candidate()
        if self.preview is not None:
            self.preview.future.cancel()
            self.preview = None
        self.lead = bytearray()
        self.frames: deque[float] = deque(maxlen=5)
        self.sounding: list[float] = []  # of the turn's frames that are speech
        self.pcm = bytearray()
        self.spoken = 0
        self.onset = 0
        self.prefix: list[stt.Word] = []
        self.offset = 0.0
        self.next_preview = 0
        self.partial = ""
        # The words at the start of `partial` that the decoding before it had too.
        self.certain = ""
        self.hearing = False
        # What is heard follows the turn before it (`reopen`), and whether `partial`
        # holds the words of both.
        self.reopened = False
        self.partial_reopened = False

    def cancel(self):
        """Abandon drafts and queued work. A result in flight has no destination."""
        self._reset()
        self.rest = b""
        self.last = None
        self.probability = None  # drop the recurrent state and last samples
        for item in self.pending:
            item.future.cancel()
        self.pending.clear()

    def _submit(self, end: int, endpoint_ms: int = 0) -> Decoding:
        started = monotonic()
        job = runtime.pool.submit(
            copy_context().run,
            recognition.transcribe,
            bytes(self.pcm[:end]),
            self.prefix,
            self.offset,
        )
        return Decoding(
            job, started, endpoint_ms, end == recognition.WINDOW, self.reopened
        )

    def _partial(self):
        if self.preview is None or not self.preview.future.done():
            return
        job = self.preview.future
        advance = self.preview.window_complete
        self.preview = None
        if job.exception() is not None:
            return  # preview failures never promote a partial or skip the final pass
        words = job.result()
        before, self.partial = self.partial, recognition.text_of(words)
        self.certain = _alike(before, self.partial)
        self.partial_reopened = self.reopened
        if advance:
            # A full window was decoded. Advance to its overlap, anchoring the
            # new recognition against this snapshot's words on the next pass.
            self.prefix = words
            self.offset += recognition.STEP / 32_000
            del self.pcm[: recognition.STEP]
            self.spoken -= recognition.STEP
            self.next_preview -= recognition.STEP

    def _schedule_preview(self):
        if not self.hearing or self.preview is not None or self.candidate is not None:
            return
        if len(self.pcm) < self.next_preview or len(self.pcm) - self.spoken > _PAD:
            return
        # Do not let the screen's provisional text build a backlog of MLX jobs.
        end = min(len(self.pcm), recognition.WINDOW)
        interval = 384 * 32 if end < 3 * 32_000 else 640 * 32
        self.next_preview = end + interval
        self.preview = self._submit(end)

    def _frame(self, block: bytes):
        probability = self.probability(block)
        self.frames.append(probability)
        if not self.hearing:
            self.lead.extend(block)
            del self.lead[: max(0, len(self.lead) - (_PAD + 5 * _FRAME))]
            begun = [each >= _BEGINS for each in self.frames]
            if sum(begun) < 3:
                return
            active = (len(begun) - begun.index(True)) * _FRAME
            self.sounding = [each for each in self.frames if each >= _GOES_ON]
            self.pcm = self.lead[-(_PAD + active) :]
            self.spoken = len(self.pcm)
            self.onset = self.spoken - active
            self.next_preview = self.onset + _PREVIEW
            self.hearing = True
            return

        self.pcm.extend(block)
        if (
            len(self.pcm) > _MAX_BUFFER
            or self.offset + len(self.pcm) / 32_000 > _MAX_TURN
        ):
            raise OverflowError("Microphone turn limit")
        if probability >= _GOES_ON:
            self.sounding.append(probability)
            self.spoken = len(self.pcm)
            self._discard_candidate()
        elif self.mode == "handsfree":
            quiet = len(self.pcm) - self.spoken
            # Decode the identical final window while waiting for the pause.
            # Never publish it before the endpoint, even when MLX is idle.
            if quiet >= _PAD and self.candidate is None:
                if self.preview is not None:
                    self.preview.future.cancel()
                    self.preview = None
                self.candidate = self._submit(self.spoken + _PAD)
            if quiet >= _SHORT_MS * 32 and quiet >= self._endpoint() * 32:
                self._finish()

    def _discard_candidate(self):
        if self.candidate is not None:
            self.candidate.future.cancel()
            self.candidate = None

    def _endpoint(self) -> int:
        if self.patience != "open":
            return _LONG_MS
        text, job = "", self.candidate
        if job is not None and job.future.done() and job.future.exception() is None:
            text = recognition.text_of(job.future.result())
        return _LONG_MS if recognition.unfinished(text or self.partial) else _SHORT_MS

    def _reopen(self):
        """Put the last ended turn back in front of what is being heard now.

        Nothing changes when none is kept, when nothing is being heard, or when the start
        of what is being heard is no longer held.
        """
        last = self.last
        if last is None or not self.hearing or self.offset:
            return
        self.last = None
        if self.preview is not None:  # of the second part alone
            self.preview.future.cancel()
            self.preview = None
        self._discard_candidate()
        self.pcm = bytearray(last.pcm) + self.pcm
        self.spoken += len(last.pcm)
        self.onset += len(last.pcm)
        self.next_preview = 0
        self.prefix, self.offset = last.prefix, last.offset
        self.reopened = True

    def _finish(self):
        if len(self.pending) >= 4:
            raise OverflowError("Microphone queue limit")
        if self.hearing:
            if self.preview is not None:
                self.preview.future.cancel()
                self.preview = None
            delay = (len(self.pcm) - self.spoken) // 32
            if self.candidate is not None:
                result, self.candidate = self.candidate, None
                result.started = monotonic()
                result.endpoint_ms = delay
            else:
                result = self._submit(min(len(self.pcm), self.spoken + _PAD), delay)
            result.clear = sum(self.sounding) >= _CLEAR * len(self.sounding)
            self.pending.append(result)
            if self.mode == "handsfree":
                self.last = Ended(
                    bytes(self.pcm), self.prefix, self.offset, monotonic()
                )
        else:
            # A held microphone with no speech still deserves a terminal event.
            silent = Future()
            silent.set_result([])
            self.pending.append(Decoding(silent, monotonic()))
        self._reset()

    def _result(self):
        if not self.pending or not self.pending[0].future.done():
            return None
        item = self.pending.popleft()
        text = ""
        clear = False
        error = None
        try:
            words = item.future.result()
            text = recognition.text_of(words)
            clear = item.clear and all(each.sure >= _CERTAIN for each in words)
            if not text:
                error = "silence"
        except Exception:  # noqa: BLE001 - never reflect decoder errors in API responses
            error = "failed"
        return {
            "text": text,
            "reopened": item.reopened,
            "ms": round((monotonic() - item.started) * 1000),
            "endpoint_ms": item.endpoint_ms,
            "clear": clear,
            "error": error,
        }

    def feed(
        self,
        pcm: bytes,
        *,
        finish: bool = False,
        patience: str = "closed",
        reopen: bool = False,
    ) -> dict:
        """Feed arbitrary whole samples. A zero-byte poll just collects results.

        `patience`: "open" while the message can be taken back, so a turn may end early.
        `reopen`: the turn that ended last goes on (`_reopen`).
        """
        self.patience = patience
        self._partial()
        if self.last is not None and monotonic() - self.last.at >= KEEP_SECONDS:
            self.last = None
        if reopen:
            self._reopen()
        data = self.rest + pcm
        end = len(data) // _FRAME * _FRAME
        for start in range(0, end, _FRAME):
            self._frame(data[start : start + _FRAME])
        self.rest = data[end:]
        if finish:
            if self.rest:
                self._frame(self.rest.ljust(_FRAME, b"\0"))
                self.rest = b""
            if self.hearing or not self.pending:
                self._finish()
        else:
            self._schedule_preview()
        final = self._result()
        return {
            "hearing": self.hearing,
            "candidate": not self.hearing
            and any(each >= _BEGINS for each in self.frames),
            "partial": self.partial,
            # A turn that goes on an earlier one repeats words that were sent.
            "certain": "" if self.reopened else self.certain,
            "reopened": self.partial_reopened,
            "pending": bool(self.pending),
            "final": final,
        }
