"""The spoken side of a run: its answer read aloud, a sentence at a time, beside its
stream. The turn itself does not know it is spoken.

A run started by a spoken message (`Runs.start` with ``speak``) gets a `Speech`. The run's
worker hands it each message as it is published (`hear`): the text written is fed to
a `voice.Speaker` as it streams, a look-up releases what was said before it, and the
turn's ``done`` ends it (a stop cancels it). One reader takes its sentences as audio
(`read`); a sentence is synthesized only when that reader pulls for it, so a reader that
goes away stops the synthesis after at most the sentence in flight.
"""

import asyncio
import base64
import threading
import time
from collections.abc import AsyncIterator

from assistant import voice


class _TimedSpeaker(voice.Speaker):
    """A speaker that notes when it took its latest sentence off its queue: the
    synthesis of that sentence starts there (`Speaker.chunks`)."""

    taken_at = 0.0

    def _take(self):
        taken = super()._take()
        self.taken_at = time.monotonic()
        return taken


class Speech:
    """The speech of one run, from `started` (the run's start, `time.monotonic`)."""

    def __init__(self, started: float) -> None:
        self.started = started
        # The page wakes its output device as the person presses: no silence added.
        self.speaker = _TimedSpeaker(lead_silence_s=0, tail_silence_s=0)
        self._lock = threading.Lock()
        self._claimed = False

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
            return True

    async def read(self) -> AsyncIterator[dict]:
        """The sentences as audio, as they are ready: ``seq`` from 1, the sample rate,
        the samples (base64 of little-endian int16, mono), the sentence, its length,
        the time its synthesis took, and the time from the run's start to its being
        ready. Each sentence is pulled on a worker thread, off the event loop. However
        the reading stops, the speech is cancelled, which wakes a pull still waiting
        for text."""
        chunks = self.speaker.chunks()
        seq = 0
        try:
            while True:
                chunk = await asyncio.to_thread(next, chunks, None)
                if chunk is None:
                    return
                ready = time.monotonic()
                seq += 1
                yield {
                    "seq": seq,
                    "sample_rate": chunk.sample_rate,
                    "pcm": base64.b64encode(chunk.pcm.astype("<i2").tobytes()).decode(),
                    "text": chunk.text,
                    "audio_ms": round(chunk.duration_s * 1000),
                    "synth_ms": round((ready - self.speaker.taken_at) * 1000),
                    "since_start_ms": round((ready - self.started) * 1000),
                }
        finally:
            self.cancel()
