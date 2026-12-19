"""The spoken side of a run: its answer read aloud, in pieces made as each sentence is
synthesized, beside its stream. The turn itself does not know it is spoken.

A run started by a spoken message (`Runs.start` with ``speak``) gets a `Speech`. The run's
worker hands it each message as it is published (`hear`): the text written is fed to
a `voice.Speaker` as it streams, a look-up releases what was said before it, and the
turn's ``done`` ends it (a stop cancels it). Code's line for a step that only changed
the screen (``early``) is released for speech the moment it comes, while the model is
still asked whether there is more: the text the turn then ends on repeats it and is not
spoken again; the model's own words that take its place are spoken after it, and the
next step's line after those, one after another on the speaker's one queue. One reader
takes its pieces as audio (`read`); a piece is synthesized only when that reader pulls
for it, so a reader that goes away stops the synthesis after at most the piece in
flight. The first piece of the words a message started (an ``early`` line, or the
first text of a turn or after a step began) carries that message's id, so the page can
start the words on the screen and their sound together.

Whether the speech is over on the page (`over`): the page says when it finished playing
it or stopped it (`played`); without that word, it is over `PLAY_MARGIN_SECONDS` after
all its audio could have played from the end of its reading (at most
`PLAY_CAP_SECONDS` after that end), at once when no reader took it, and
`PLAY_CAP_SECONDS` after a reader took it when that reader never began reading it. A
reading under way is never over, however long its next piece takes.
"""

import asyncio
import base64
import threading
import time
from collections.abc import AsyncIterator

from assistant import voice
from assistant.api.narration import Narration, caption, delivery
from assistant.voice import pocket

PLAY_MARGIN_SECONDS = 3.0  # added to a speech's audio for the page's own delays
PLAY_CAP_SECONDS = 60.0  # the longest a speech is taken to play after its reading ended


def _trim_start(pcm, rate: int):
    """Keep at least 80 ms before the first detectable sound when available.

    The first Libra piece includes about a quarter second of digital quiet.
    Bound the cut and leave subsequent pauses intact, including Bluetooth
    preroll where old clients add it outside the stream.
    """
    import numpy as np

    # The codec's first few frames contain a faint priming sound. Detect
    # sustained energy over 10 ms instead of clipping at a single peak.
    width = max(1, rate // 100)
    frames = pcm[: len(pcm) // width * width].astype(np.float32).reshape(-1, width)
    active = np.flatnonzero(np.square(frames).mean(axis=1) > 130**2)  # -48 dBFS
    if not len(active):
        return pcm
    # Keep enough queued for the second chunk to arrive even under load.
    cut = min(round(0.14 * rate), max(0, int(active[0]) * width - round(0.08 * rate)))
    if not cut:
        return pcm
    result = pcm[cut:].copy()
    fade = min(len(result), max(1, rate // 250))
    result[:fade] = result[:fade] * np.linspace(0, 1, fade)
    return result


class _TimedSpeaker(voice.Speaker):
    """A speaker that notes when it took its latest item off its queue (the synthesis
    of that item's first piece starts there: `Speaker.chunks`) and how many items it has
    taken (`taken`): the item whose pieces are being made is the `taken`-th."""

    taken_at = 0.0
    taken = 0

    narration: Narration | None = None

    def _segment(self) -> str:
        if self.narration:
            return self.narration.segment(self._raw)
        return super()._segment()

    def _opening_cut(self) -> int | None:
        # Split a spoken opening only when the whole fragment is prose.
        # A colon inside a link, a code block or a numbered list can split it
        # before we know it belongs on screen only.
        if self.narration and (
            self.narration.change
            or any(mark in self._raw for mark in ("[", "`", "|", "<", "\n", "://"))
        ):
            return None
        return super()._opening_cut()

    def _prepare(self, sentence: str) -> str | None:
        return self.narration.prepare(sentence) if self.narration else sentence

    def end(self) -> None:
        # Closing words follow all ordinary text and can never race a cancel.
        with self._cv:
            if self._cancelled or self._ended:
                return
            if self.narration:
                self._new_segment()
                self._queue.extend(self.narration.closing())
            super().end()

    def _take(self):
        with self._cv:  # counted under the lock `released` reads it under
            taken = super()._take()
            if taken is not None:
                self.taken += 1
        self.taken_at = time.monotonic()
        return taken

    def released(self) -> int:
        """How many items it has released for speech so far: the number, from 0, of
        the next item it releases."""
        with self._cv:
            return self.taken + len(self._queue)


class Speech:
    """The speech of one run, from `started` (the run's start, `time.monotonic`), in
    `config`'s voice, style and pace."""

    def __init__(
        self, started: float, config: voice.TTSConfig, *, request: str | None = None
    ) -> None:
        self.started = started
        # The page wakes its output device as the person presses: no silence added.
        expressive = config.expressive and config.voice != pocket.VOICE
        if request and expressive:
            config = delivery(request, config)
        self.speaker = _TimedSpeaker(lead_silence_s=0, tail_silence_s=0, config=config)
        if request is not None:
            self.speaker.narration = Narration(request, expressive)
        self._lock = threading.Lock()
        self._claimed = False
        self._played = False
        self._audio_s = 0.0  # the audio read so far
        self._read_end: float | None = None  # when its reading ended (`time.monotonic`)
        self._claimed_at = 0.0  # when a reader took it (`time.monotonic`)
        self._quiet = threading.Event()
        self._reading = False  # True once its reader began reading it
        # the id of the message whose words each item starts, by the item's number
        self._starts: dict[int, int] = {}
        # the next text written begins new words: at the turn's start, and after a step
        # began or an early line
        self._fresh = True
        # the early line released for speech, while the text after it may repeat it
        self._early: str | None = None

    def played(self) -> None:
        """The page finished playing the speech, or stopped it."""
        with self._lock:
            self._played = True

    def over(self) -> bool:
        """Whether the speech is over on the page (the module's rule)."""
        with self._lock:
            if self._played or not self._claimed:
                return True
            if self._read_end is None:
                if self._reading:
                    return False  # it may still be spoken, however long a piece takes
                # taken by a reader that never began reading it
                return time.monotonic() >= self._claimed_at + PLAY_CAP_SECONDS
            playing = min(self._audio_s + PLAY_MARGIN_SECONDS, PLAY_CAP_SECONDS)
            return time.monotonic() >= self._read_end + playing

    def hear(self, event: str, data: dict, message_id: int) -> None:
        """A message of the run (its id `message_id`), as it is published: a
        ``delta``'s text is spoken, an ``early`` line is released for speech at once, a
        ``tool_call`` releases what was written before it, and ``done`` ends the speech
        (a stopped turn's is cancelled). After an early line, the blank text that sets
        off what follows it is not spoken, nor is text that repeats it (the turn ended
        on it); other text is spoken after it."""
        if event == "early":
            self._starting(message_id)
            self.speaker.feed(data["text"])
            self.speaker.flush()  # released now: nothing more of it is coming
            self._early = data["text"]
            self._fresh = True
        elif event == "delta":
            text = data["text"]
            if self._early is not None:
                if not text.strip():
                    return
                said, self._early = self._early, None
                if text.strip() == said.strip():
                    return
            if self._fresh and text.strip():
                self._starting(message_id)
                self._fresh = False
            self.speaker.feed(text)
        elif event == "tool_call":
            if self.speaker.narration:
                self.speaker.narration.tool(data["name"])
            self.speaker.flush()
            self._early = None
            self._fresh = True
        elif event == "decision" and self.speaker.narration:
            self.speaker.narration.pending = data["title"]
            self.speaker.narration.playful = False
            self.speaker.narration.cue = None
        elif event == "outcome" and self.speaker.narration:
            self.speaker.narration.outcome = data["outcome"]
        elif event == "done":
            if data.get("stopped") == "cancelled":
                self.cancel()
            else:
                if self.speaker.narration:
                    self.speaker.narration.receipt = data.get("spoken", "")
                self.speaker.end()

    def _starting(self, message_id: int) -> None:
        """The words of the message `message_id` are fed next: the next item released
        starts them."""
        with self._lock:
            self._starts[self.speaker.released()] = message_id

    def cancel(self) -> None:
        """Stop the speech now: nothing more is synthesized, and its reader ends."""
        self.speaker.cancel()
        self._quiet.set()

    def yield_to_synthesis(self) -> None:
        """Background work can use the accelerator once the last chunk is made."""
        if self._quiet.wait(0.2):
            return
        with self._lock:
            reading = self._reading
        if reading:
            self._quiet.wait(PLAY_CAP_SECONDS)

    def claim(self) -> bool:
        """Take the speech for one reader. False when it has one already."""
        with self._lock:
            if self._claimed:
                return False
            self._claimed = True
            self._claimed_at = time.monotonic()
            return True

    async def read(self) -> AsyncIterator[dict]:
        """The pieces as audio, as they are ready: ``seq`` from 1, the sample rate, the
        samples (base64 of little-endian int16, mono), the item released (a sentence, or
        the opening clause; on its first piece, "" on later ones), the piece's length, the
        time it took to make, and the time from the run's start to its being ready. An
        item's first piece took from the item leaving the queue; a later one from the
        piece before it being ready. The first piece of the words a message started
        carries that message's id (``event_id``); no other piece does.
        Each piece is pulled on a worker thread, off the event loop. However the reading
        stops, the speech is cancelled, which wakes a pull still waiting for text."""
        with self._lock:
            self._reading = True
        chunks = self.speaker.chunks()
        seq = 0
        ready = 0.0
        try:
            while True:
                chunk = await asyncio.to_thread(next, chunks, None)
                if chunk is None:
                    return
                began = self.speaker.taken_at if chunk.text else ready
                ready = time.monotonic()
                pcm = (
                    _trim_start(chunk.pcm, chunk.sample_rate) if not seq else chunk.pcm
                )
                with self._lock:
                    self._audio_s += len(pcm) / chunk.sample_rate
                    # the item being made is the last one taken: the next is taken only
                    # once this one's pieces have all been read
                    starts = self._starts.get(self.speaker.taken - 1)
                seq += 1
                audio = {
                    "seq": seq,
                    "sample_rate": chunk.sample_rate,
                    "pcm": base64.b64encode(pcm.astype("<i2").tobytes()).decode(),
                    "text": caption(chunk.text),
                    "audio_ms": round(len(pcm) * 1000 / chunk.sample_rate),
                    "synth_ms": round((ready - began) * 1000),
                    "since_start_ms": round((ready - self.started) * 1000),
                }
                if chunk.text and starts is not None:
                    audio["event_id"] = starts
                yield audio
        finally:
            self.finish_reader()

    def finish_reader(self) -> None:
        """Release the waiting synthesis worker even if transport was interrupted."""
        with self._lock:
            if self._read_end is not None:
                return
            self._read_end = time.monotonic()
        self.cancel()
