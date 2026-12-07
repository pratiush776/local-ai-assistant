"""Push-style speech-out: the frontend contract.

A `Speaker` turns a stream of answer text into a stream of audio chunks. It is thread-safe,
so one producer feeds text while a consumer drains the audio: in the live app the turn loop
feeds the model's answer as it streams and the player pulls chunks. A sentence is spoken as
pieces made while it is still being synthesized (`tts._stream_one`), and each piece is made
LAZILY — one per pull, on the shared MLX worker — so dropping the consumer (closing `chunks()`)
stops synthesis after at most the piece in flight, which is what lets a spoken interruption
cut in quickly and keeps a transcription from waiting behind a sentence.

Semantics:
- `feed(text)`  — add answer text as it streams; each complete sentence is released for
                  synthesis at once. Thread-safe; ignored once `end`/`cancel` has been called.
- `end()`       — no more text is coming; the held final sentence is released.
- `flush()`     — a segment boundary (a tool call breaks the stream): release the held final
                  sentence now and start a fresh segment, so a later feed can't merge with it.
- `cancel()`    — stop now and drop anything queued.
- `chunks()`    — yield one `AudioChunk` per piece of a sentence's sound, BLOCKING until a
                  piece is ready or `end`/`cancel`. Single-consumer: one drainer per Speaker. A
                  lead-in of silence rides the very first chunk, and a tail of silence follows
                  the last piece of the last sentence as a chunk of its own (a Bluetooth link
                  wakes slowly; a player clips the first and last samples). A failed synth ends
                  the stream rather than breaking the turn.

`feed` releases each complete sentence as it arrives — a sentence is complete once text after its
boundary has been fed — and holds the trailing, possibly unfinished one until more text or
`end()`. So synthesis, and speech, can start mid-answer while the model is still generating.
Speech-shaping (`clean_for_speech`) is applied INSIDE `feed`, on the current segment so far (a
`flush` starts a new one), so a streamed turn splits at exactly the points the one-shot path does;
it is idempotent, so text that was already shaped is unchanged. The final sentence is always
released by `end()`, so the tail follows it. `speak(text)` is the one-shot case: feed it all, end,
and drain.
"""

from __future__ import annotations

import logging
import threading
from collections import deque
from dataclasses import dataclass
from typing import TYPE_CHECKING

from . import runtime, tts

if TYPE_CHECKING:
    import numpy as np

log = logging.getLogger(__name__)

LEAD_SILENCE_S = 0.4  # wake the output device so the first word isn't clipped
TAIL_SILENCE_S = 0.5  # let the player drain the last word before the stream ends


@dataclass(frozen=True)
class AudioChunk:
    """One piece of a spoken sentence. `text` is the sentence on its first piece and "" on
    later ones. `text` and `duration_s` let a frontend report how much of the answer was
    actually heard (it tracks its own playback position; the module only knows what it has
    emitted, which runs ahead of the speaker)."""

    sample_rate: int
    pcm: np.ndarray  # int16 mono
    text: str
    duration_s: float


class Speaker:
    def __init__(
        self,
        *,
        lead_silence_s: float = LEAD_SILENCE_S,
        tail_silence_s: float = TAIL_SILENCE_S,
    ) -> None:
        self._lead = lead_silence_s
        self._tail = tail_silence_s
        self._raw = ""  # answer text as fed, before speech-shaping
        self._released = 0  # sentences already queued, so feed only adds the new ones
        self._queue: deque[str] = deque()
        self._ended = False
        self._cancelled = False
        self._emitted = False
        self._cv = threading.Condition()

    def _sentences(self) -> list[str]:
        if not self._raw:
            return []
        cleaned = tts.clean_for_speech(self._raw)  # None when it cleans to nothing
        return tts.sentences(cleaned) if cleaned else []

    def feed(self, text: str | None) -> None:
        if not text:
            return
        with self._cv:
            if self._ended or self._cancelled:
                return
            if not self._raw:
                # a segment (the turn's start, or after a flush) must not open on
                # whitespace — a newline cleans to a stray period
                text = text.lstrip()
                if not text:
                    return
            self._raw += text
            # Release every complete sentence but the last: its boundary may still be
            # ambiguous (an abbreviation, a decimal, a tag) until more text arrives.
            ready = self._sentences()[:-1]
            if len(ready) > self._released:
                self._queue.extend(ready[self._released :])
                self._released = len(ready)
                self._cv.notify_all()

    def end(self) -> None:
        with self._cv:
            if self._ended or self._cancelled:
                return
            sents = self._sentences()  # now including the held final sentence
            if len(sents) > self._released:
                self._queue.extend(sents[self._released :])
                self._released = len(sents)
            self._ended = True
            self._cv.notify_all()

    def flush(self) -> None:
        """Release the held final sentence NOW and start a new segment: the text fed so far is
        complete (a tool call interrupted the stream), so release all of it, then clear the
        buffer so later text — which arrives from a separate model call, perhaps with no
        separator — splits on its own and can neither re-split nor merge with what was already
        released. More text may still be fed afterwards; `end`/`cancel` still apply."""
        with self._cv:
            if self._ended or self._cancelled:
                return
            sents = (
                self._sentences()
            )  # everything fed so far, including the held last one
            if len(sents) > self._released:
                self._queue.extend(sents[self._released :])
                self._cv.notify_all()
            self._raw = ""  # a clean segment boundary: the next feed starts fresh
            self._released = 0

    def cancel(self) -> None:
        with self._cv:
            self._cancelled = True
            self._queue.clear()
            self._raw = ""
            self._cv.notify_all()

    def _take(self) -> tuple[str, bool] | None:
        """Block for the next (sentence, is_last); None once cancelled, or ended and drained."""
        with self._cv:
            while True:
                if self._cancelled:
                    return None
                if self._queue:
                    sentence = self._queue.popleft()
                    return sentence, (self._ended and not self._queue)
                if self._ended:
                    return None
                self._cv.wait()

    def chunks(self):
        """Yield an AudioChunk per piece. Silent (no yields) when TTS is unavailable."""
        if not tts.available():
            return
        import numpy as np

        while True:
            nxt = self._take()
            if nxt is None:
                return
            sentence, is_last = nxt
            sr = tts.SAMPLE_RATE
            text = sentence
            pieces = tts._stream_one(sentence)
            try:
                while True:
                    with self._cv:
                        if self._cancelled:  # between pieces: nothing more is made
                            return
                    try:
                        # lazy: one piece per pull, so a transcription can cut in between
                        piece = runtime.run(next, pieces, None)
                    except Exception:
                        # a bad sentence ends the stream, never breaks the turn
                        log.exception("TTS synth failed")
                        return
                    with self._cv:
                        # Cancelled while this piece was synthesizing: drop it. Otherwise a
                        # late chunk lands after the player was cleared and restarts the
                        # stale answer.
                        if self._cancelled:
                            return
                    if piece is None:
                        break
                    sr, pcm = piece
                    if not len(pcm):  # silence held back: nothing to play yet
                        continue
                    if not self._emitted and self._lead:
                        pcm = np.concatenate(
                            [np.zeros(int(sr * self._lead), "<i2"), pcm]
                        )
                    self._emitted = True
                    yield AudioChunk(sr, pcm, text, len(pcm) / sr)
                    text = ""
            finally:
                pieces.close()  # stops the synthesis where it is
            if is_last and self._tail:
                tail = np.zeros(int(sr * self._tail), dtype="<i2")
                yield AudioChunk(sr, tail, "", len(tail) / sr)


def speak(text: str | None):
    """One-shot speech-out: yield AudioChunks for `text`: the sentence split, lead/tail
    silence and lazy per-piece synthesis of `Speaker.chunks`."""
    speaker = Speaker()
    speaker.feed(text)
    speaker.end()
    yield from speaker.chunks()
