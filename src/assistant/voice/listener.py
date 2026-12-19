"""One in-memory microphone, shared by press-to-talk and hands-free.

Detection never waits for the MLX worker. At most one preview per microphone
runs at a time. Results are collected on the next frame or explicit poll.
"""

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


@dataclass
class Decoding:
    future: Future[list[stt.Word]]
    started: float
    endpoint_ms: int = 0
    window_complete: bool = False
    context: int = 0


class Listener:
    def __init__(self, mode: str, vocabulary: tuple[str, ...] = ()):
        self.mode = mode
        self.vocabulary = vocabulary
        self.context = 0
        self.probability = vad.Silero()
        self.pending: deque[Decoding] = deque()
        self.preview: Decoding | None = None
        self.candidate: Decoding | None = None
        self.rest = b""
        self._reset()

    def _reset(self):
        self._discard_candidate()
        if self.preview is not None:
            self.preview.future.cancel()
            self.preview = None
        self.lead = bytearray()
        self.frames = deque(maxlen=5)
        self.pcm = bytearray()
        self.spoken = 0
        self.onset = 0
        self.prefix: list[stt.Word] = []
        self.offset = 0.0
        self.next_preview = 0
        self.partial = ""
        self.hearing = False

    def set_vocabulary(self, names: tuple[str, ...]):
        # Never carry suggestions over a screen change, even if a result is
        # still on its way from the model when a new screen is opened.
        if names != self.vocabulary:
            self.vocabulary = names
            self.context += 1

    def cancel(self):
        """Abandon drafts and queued work. A result in flight has no destination."""
        self._reset()
        self.rest = b""
        self.vocabulary = ()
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
            job, started, endpoint_ms, end == recognition.WINDOW, self.context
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
        self.partial = recognition.text_of(words)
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
        self.frames.append(probability >= 0.5)
        if not self.hearing:
            self.lead.extend(block)
            del self.lead[: max(0, len(self.lead) - (_PAD + 5 * _FRAME))]
            if sum(self.frames) < 3:
                return
            active = (len(self.frames) - self.frames.index(True)) * _FRAME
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
        if probability >= 0.35:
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
            if quiet >= 448 * 32 and quiet >= self._endpoint() * 32:
                self._finish()

    def _discard_candidate(self):
        if self.candidate is not None:
            self.candidate.future.cancel()
            self.candidate = None

    def _endpoint(self) -> int:
        job = self.candidate
        if job is not None and job.future.done() and job.future.exception() is None:
            text = recognition.text_of(job.future.result())
            if recognition.unfinished(text):
                return 1248
            if text.strip():
                return 448 if recognition.complete_question(text) else 640
        return 1248 if recognition.unfinished(self.partial) else 640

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
            self.pending.append(result)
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
        error = check = suggestion = None
        try:
            words = item.future.result()
            text = recognition.text_of(words)
            if text:
                check, suggestion = recognition.review(
                    words, self.vocabulary if item.context == self.context else ()
                )
            else:
                error = "silence"
        except Exception:  # noqa: BLE001 - never reflect decoder errors in API responses
            error = "failed"
        return {
            "text": text,
            "review": check,
            "suggestion": suggestion,
            "ms": round((monotonic() - item.started) * 1000),
            "endpoint_ms": item.endpoint_ms,
            "error": error,
        }

    def feed(self, pcm: bytes, *, finish: bool = False) -> dict:
        """Feed arbitrary whole samples. A zero-byte poll just collects results."""
        self._partial()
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
            "candidate": not self.hearing and any(self.frames),
            "partial": self.partial,
            "pending": bool(self.pending),
            "final": final,
        }
