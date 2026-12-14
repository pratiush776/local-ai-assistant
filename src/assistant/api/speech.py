"""The spoken side of a run: its answer read aloud, in pieces made as each sentence is
synthesized, beside its stream. The turn itself does not know it is spoken.

A run started by a spoken message (`Runs.start` with ``speak``) gets a `Speech`. The run's
worker hands it each message as it is published (`hear`): the text written is fed to
a `voice.Speaker` as it streams, a look-up releases what was said before it, and the
turn's ``done`` ends it (a stop cancels it). One reader takes its pieces as audio
(`read`); a piece is synthesized only when that reader pulls for it, so a reader that
goes away stops the synthesis after at most the piece in flight.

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

PLAY_MARGIN_SECONDS = 3.0  # added to a speech's audio for the page's own delays
PLAY_CAP_SECONDS = 60.0  # the longest a speech is taken to play after its reading ended


class _TimedSpeaker(voice.Speaker):
    """A speaker that notes when it took its latest item off its queue: the synthesis
    of that item's first piece starts there (`Speaker.chunks`)."""

    taken_at = 0.0

    def _take(self):
        taken = super()._take()
        self.taken_at = time.monotonic()
        return taken


class Speech:
    """The speech of one run, from `started` (the run's start, `time.monotonic`), in
    `config`'s voice, style and pace."""

    def __init__(self, started: float, config: voice.TTSConfig) -> None:
        self.started = started
        # The page wakes its output device as the person presses: no silence added.
        self.speaker = _TimedSpeaker(lead_silence_s=0, tail_silence_s=0, config=config)
        self._lock = threading.Lock()
        self._claimed = False
        self._played = False
        self._audio_s = 0.0  # the audio read so far
        self._read_end: float | None = None  # when its reading ended (`time.monotonic`)
        self._claimed_at = 0.0  # when a reader took it (`time.monotonic`)
        self._reading = False  # True once its reader began reading it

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

    def hear(self, event: str, data: dict) -> None:
        """A message of the run, as it is published: a ``delta``'s text is spoken, a
        ``tool_call`` releases what was written before it, and ``done`` ends the speech
        (a stopped turn's is cancelled)."""
        if event == "delta":
            self.speaker.feed(data["text"])
        elif event == "tool_call":
            self.speaker.flush()
        elif event == "done":
            if data.get("stopped") == "cancelled":
                self.speaker.cancel()
            else:
                self.speaker.end()

    def cancel(self) -> None:
        """Stop the speech now: nothing more is synthesized, and its reader ends."""
        self.speaker.cancel()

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
        piece before it being ready.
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
                with self._lock:
                    self._audio_s += chunk.duration_s
                seq += 1
                yield {
                    "seq": seq,
                    "sample_rate": chunk.sample_rate,
                    "pcm": base64.b64encode(chunk.pcm.astype("<i2").tobytes()).decode(),
                    "text": chunk.text,
                    "audio_ms": round(chunk.duration_s * 1000),
                    "synth_ms": round((ready - began) * 1000),
                    "since_start_ms": round((ready - self.started) * 1000),
                }
        finally:
            with self._lock:
                self._read_end = time.monotonic()
            self.cancel()
