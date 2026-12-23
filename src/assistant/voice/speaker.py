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
                  synthesis at once, and the turn's opening clause before its sentence ends
                  (below). Thread-safe; ignored once `end`/`cancel` has been called.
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

The opening clause: until this Speaker has released anything, `feed` looks in the segment for
a clause mark (`,` `;` `:` or a dash, followed by whitespace and more text, never inside an
angle-bracket tag) that lies inside the first sentence, within its first `OPENING_WITHIN`
characters, after at least `OPENING_MIN_CHARS` characters and `OPENING_MIN_WORDS` words. The
text up to and including the first such mark is released at once, as an item of its own, and
the rest starts a new segment as after a `flush`. Everything released after that, in any
segment, is whole sentences. The clause is spoken with at most `OPENING_TAIL_S` of silence
after it, so it runs on into the rest as a comma does.
"""

from __future__ import annotations

import logging
import re
import threading
import weakref
from collections import deque
from dataclasses import dataclass
from typing import TYPE_CHECKING

from assistant import volatile

from . import pocket, runtime, tts

if TYPE_CHECKING:
    import numpy as np

log = logging.getLogger(__name__)
log.addFilter(volatile.public_record)

LEAD_SILENCE_S = 0.4  # wake the output device so the first word isn't clipped
TAIL_SILENCE_S = 0.5  # let the player drain the last word before the stream ends

# The opening clause. Its sound (about 1 s at this minimum) must last longer than the rest of
# the sentence takes to arrive and start sounding, or the voice stops after the clause.
OPENING_MIN_CHARS = 15
OPENING_MIN_WORDS = 3
# The near-silence kept after the opening clause's last voiced sound. Spoken on its own, a
# clause ends in a sentence's closing pause: measured on four cut sentences, the opening's end plus the
# rest's start was 0.56-0.80 s of silence, against 0.16-0.64 s at that mark spoken whole. The
# rest's own start (about 0.24 s) is a comma's pause already.
OPENING_TAIL_S = 0.08
# A mark later than this in the sentence is not cut at: the rest would follow so soon that
# the cut saves nothing.
OPENING_WITHIN = 90
# A clause mark, followed by whitespace and then more text: a mark at the end of the text so
# far is not decided on until what follows it has come.
# A dash followed by a digit could be a clock range. Keep the endpoints
# together until the speech formatter can see the entire range.
_CLAUSE_MARK = re.compile(r"(?:[,;:]|(?:[—–]|(?<= )-)(?!\s+\d))(?=\s+\S)")
# How far a `<` may be from its `>` and still be a tag (`tts._ANGLE`).
_TAG_LONGEST = 40


def _in_tag(raw: str, at: int) -> bool | None:
    """Whether `raw[at]` lies inside an angle-bracket tag; None while it can not be known
    yet (a `<` before it is still open and its `>` may yet come)."""
    opened = raw.rfind("<", 0, at)
    if opened == -1 or raw.rfind(">", opened, at) != -1:
        return False
    closed = raw.find(">", at)
    if closed != -1:
        return closed - opened - 1 <= _TAG_LONGEST
    return None if len(raw) - opened - 1 <= _TAG_LONGEST else False


def _opening(raw: str) -> int | None:
    """Where the opening clause of `raw` (a segment's text as fed) ends, just after its mark;
    None when there is none (yet). Shaping for speech is done on the text up to each mark,
    as it would be spoken."""
    for mark in _CLAUSE_MARK.finditer(raw):
        end = mark.end()
        head = tts.clean_for_speech(raw[:end])
        if head is None:
            continue
        if len(head) > OPENING_WITHIN or len(tts.sentences(head)) > 1:
            return None  # past the window, or the first sentence ended before the mark
        tagged = _in_tag(raw, mark.start())
        if tagged is None:
            return None
        before = head[:-1].rstrip()
        if (
            not tagged
            and len(before) >= OPENING_MIN_CHARS
            and len(before.split()) >= OPENING_MIN_WORDS
        ):
            return end
    return None


# The speakers that may still speak: an unload of the engines cancels them (`cancel_all`).
# A speaker leaves once it is cancelled or its chunks have all been read.
_live: weakref.WeakSet[Speaker] = weakref.WeakSet()
_live_lock = threading.Lock()


def cancel_all() -> bool:
    """Cancel every speaker that may still speak. True when there was one."""
    with _live_lock:
        speakers = list(_live)
    for live in speakers:
        live.cancel()
    return bool(speakers)


@dataclass(frozen=True)
class AudioChunk:
    """One piece of the sound of a released item (a sentence, or the turn's opening clause).
    `text` is the item on its first piece and "" on later ones. `text` and `duration_s` let a
    frontend report how much of the answer was actually heard (it tracks its own playback
    position; the module only knows what it has emitted, which runs ahead of the speaker)."""

    sample_rate: int
    pcm: np.ndarray  # int16 mono
    text: str
    duration_s: float


class Speaker:
    """Speaks in `config`'s voice, style and pace."""

    def __init__(
        self,
        *,
        lead_silence_s: float = LEAD_SILENCE_S,
        tail_silence_s: float = TAIL_SILENCE_S,
        config: tts.TTSConfig = tts.DEFAULT_TTS,
    ) -> None:
        self._lead = lead_silence_s
        self._tail = tail_silence_s
        self._config = config
        self._raw = ""  # answer text as fed, before speech-shaping
        self._released = 0  # sentences already queued, so feed only adds the new ones
        self._opened = False  # something was released: no opening clause from here on
        self._clause: str | None = None  # the opening clause, until it is spoken
        self._queue: deque[str] = deque()
        self._ended = False
        self._cancelled = False
        self._emitted = False
        self._cv = threading.Condition()
        with _live_lock:
            _live.add(self)

    def _segment(self, more: bool) -> str:
        """The current text, before normalization for speech. `more`: text may still be
        added to it."""
        return self._raw

    def _opening_cut(self) -> int | None:
        return _opening(self._raw)

    def _prepare(self, sentence: str) -> str | None:
        """Let an adapter select or shape a sentence before it becomes audible."""
        return sentence

    def _sentences(self, *, more: bool = False) -> list[str]:
        if not self._raw:
            return []
        cleaned = tts.clean_for_speech(
            self._segment(more)
        )  # None when it cleans to nothing
        return tts.sentences(cleaned) if cleaned else []

    def _release(self, sentences: list[str]) -> None:
        """Under the lock: queue the segment's `sentences` not queued yet."""
        if len(sentences) > self._released:
            for sentence in sentences[self._released :]:
                item = self._prepare(sentence)
                if item:
                    self._queue.append(item)
            self._released = len(sentences)
            self._opened = True
            self._cv.notify_all()

    def _new_segment(self) -> None:
        """Under the lock: release all of the segment, its held last sentence too, and
        start a new one, so later text splits on its own and can neither re-split nor
        merge with what was released."""
        self._release(self._sentences())
        self._raw = ""
        self._released = 0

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
            if not self._opened:
                cut = self._opening_cut()
                if cut is not None:
                    # the opening clause is a segment of its own; the rest opens the next
                    rest = self._raw[cut:].lstrip()
                    self._raw = self._raw[:cut]
                    queued = len(self._queue)
                    self._new_segment()
                    if len(self._queue) > queued:
                        self._clause = self._queue[-1]
                    self._raw = rest
            # Release every complete sentence but the last: its boundary may still be
            # ambiguous (an abbreviation, a decimal, a tag) until more text arrives.
            self._release(self._sentences(more=True)[:-1])

    def end(self) -> None:
        with self._cv:
            if self._ended or self._cancelled:
                return
            self._release(self._sentences())  # now including the held final sentence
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
            self._new_segment()

    def cancel(self) -> None:
        with self._cv:
            self._cancelled = True
            self._queue.clear()
            self._raw = ""
            self._cv.notify_all()
        with _live_lock:
            _live.discard(self)

    def _idle(self) -> float | None:
        """Under the lock, when there is nothing to speak yet: how long to wait for it at
        most, in seconds; None for as long as it takes. An adapter with something to say
        into a silence queues it here, or returns when it is due."""
        return None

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
                self._cv.wait(self._idle())

    def chunks(self):
        """Yield an AudioChunk per piece. Silent (no yields) when TTS is unavailable."""
        try:
            yield from self._chunks()
        finally:
            with _live_lock:
                _live.discard(self)

    def _chunks(self):
        if not tts.available():
            return
        import numpy as np

        while True:
            nxt = self._take()
            if nxt is None:
                return
            sentence, is_last = nxt
            tail_s = None
            if sentence == self._clause:  # it ends without a sentence's pause
                tail_s, self._clause = OPENING_TAIL_S, None
            sr = tts.SAMPLE_RATE
            text = sentence
            cpu = self._config.voice == pocket.VOICE
            pieces = (
                pocket.stream(sentence)
                if cpu
                else tts._stream_one(sentence, self._config, tail_s)
            )
            try:
                while True:
                    with self._cv:
                        if self._cancelled:  # between pieces: nothing more is made
                            return
                    try:
                        # lazy: one piece per pull, so a transcription can cut in between
                        piece = (
                            pocket.pool.submit(next, pieces, None).result()
                            if cpu
                            else runtime.run(next, pieces, None)
                        )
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
    """One-shot speech-out: yield AudioChunks for `text`: the split into items, lead/tail
    silence and lazy per-piece synthesis of `Speaker.chunks`."""
    speaker = Speaker()
    speaker.feed(text)
    speaker.end()
    yield from speaker.chunks()
