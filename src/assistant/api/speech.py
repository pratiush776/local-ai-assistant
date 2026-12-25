"""The spoken side of a run: its answer read aloud, in pieces made as each sentence is
synthesized, beside its stream. The turn itself does not know it is spoken.

A run started by a spoken message (`Runs.start` with ``speak``) gets a `Speech`. The run's
worker hands it each message as it is published (`hear`): the text written is fed to
a `voice.Speaker` as it streams, a look-up releases what was said before it, and the
turn's ``done`` ends it (a stop cancels it). One reader takes its pieces as audio
(`read`); a piece is synthesized only when that reader pulls for it, so a reader that
goes away stops the synthesis after at most the piece in flight. The first piece of the
words a message started (the first text of a turn, or after a tool was named or a step
began) carries that message's id, so the page can start the words on the screen and
their sound together.

What code already knows is said at once, so the voice is not silent while Splash works.
When the model names a tool (`Speech.named`) the words it wrote before it are released,
and are the line for it; without any, code has a line of its own (`aloud`). The first
line of a turn is said right away. Once anything was said, a line waits until the voice
has been silent for `QUIET_SECONDS`, and is dropped when other words come first or a
newer line takes its place. A turn that has said nothing and named no tool for as long
says that it is thinking, or that the model is still starting; one whose first sentence
is being written is given until `STILL_SECONDS`. What a look-up on the web
brought is long to read, and has a line too. When the same work goes on after its line,
the voice says so after `STILL_SECONDS` of silence. No line comes twice in a turn, or
after a question was asked, the turn's end or a stop. The change made after a yes is
confirmed with its ``outcome``, before the model has said anything about it. A turn that
ends without its answer says so last (`aloud.ENDINGS`).

Whether the speech is over on the page (`over`): the page says when it finished playing
it or stopped it (`played`); without that word, it is over `PLAY_MARGIN_SECONDS` after
all its audio could have played from the end of its reading (at most
`PLAY_CAP_SECONDS` after that end), at once when no reader took it, and
`PLAY_CAP_SECONDS` after a reader took it when that reader never began reading it. A
reading under way is never over, however long its next piece takes.
"""

import asyncio
import base64
import math
import threading
import time
from collections.abc import AsyncIterator

from assistant import voice
from assistant.agent import security
from assistant.api import aloud
from assistant.api.narration import Narration, caption, delivery
from assistant.models import gateway
from assistant.voice import pocket

QUIET_SECONDS = 3.0  # the silence before a line of code's is said
STILL_SECONDS = 5.0  # ...before one that says the same work goes on (`aloud.STILL`)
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
    taken (`taken`): the item whose pieces are being made is the `taken`-th. With a
    `narration`, it also says code's own lines (`line`, `_idle`), at the times the
    module gives. A line goes straight into the queue: it is no sentence of the answer,
    so `narration` does not see it."""

    narration: Narration | None = None

    def __init__(self, **settings) -> None:
        super().__init__(**settings)
        self.taken_at = 0.0
        self.taken = 0
        # the id of the message whose words each item starts, by the item's number
        self.starts: dict[int, int] = {}
        self._starting: int | None = None  # ...of the words fed next
        self._words = False  # the reply being written has said something itself
        # when the last sound read has been played; at first the turn's start
        self.quiet_since = 0.0
        self._named = False  # the turn has named a tool
        self._lines = True  # false once a question was asked: no line from then on
        self._lines_said: set[str] = set()
        # the `aloud` row of the line that waits; `aloud.STILL` while work goes on whose
        # line was said
        self._waiting: str | None = None

    def _segment(self, more: bool) -> str:
        if self.narration:
            return self.narration.segment(self._raw, more=more)
        return super()._segment(more)

    def _opening_cut(self) -> int | None:
        # Split a spoken opening only when the whole fragment is prose.
        # A colon inside a link, a code block or a numbered list can split it
        # before we know it belongs on screen only. After a change it stays whole: a
        # sentence that repeats the receipt is left out to its end.
        if self.narration and (
            self.narration.change
            or self.narration.outcome
            or any(mark in self._raw for mark in ("[", "`", "|", "<", "\n", "://"))
        ):
            return None
        return super()._opening_cut()

    def _prepare(self, sentence: str) -> str | None:
        return self.narration.prepare(sentence) if self.narration else sentence

    def _release(self, sentences: list[str]) -> None:
        number = self.released()
        super()._release(sentences)
        if self.released() > number:
            self._words = True
            self._waiting = None
            self._start(number)

    def _start(self, number: int) -> None:
        """Under the lock: the words fed last begin with the item `number`."""
        if self._starting is not None:
            self.starts[number], self._starting = self._starting, None

    def starting(self, message_id: int) -> None:
        """The words of the message `message_id` are fed next."""
        with self._cv:
            self._starting = message_id

    def end(self, stopped: str | None = None) -> None:
        """Everything is said. `stopped`: how a turn ended that did not end with its
        answer, which is said last (`aloud.ENDINGS`)."""
        # Closing words follow all ordinary text and can never race a cancel.
        with self._cv:
            if self._cancelled or self._ended:
                return
            if self.narration:
                self._new_segment()
                if closing := self.narration.closing():
                    self._start(self.released())
                    self._queue.extend(closing)
            super().end()
            if ending := aloud.ENDINGS.get(stopped):
                self._queue.append(ending)

    def step(self) -> None:
        """A step begins: the text so far is released, and the reply it came in is
        over."""
        self.flush()
        with self._cv:
            self._words = False

    def confirm(self) -> None:
        """Say the receipt of the change just made."""
        with self._cv:
            if self._cancelled or self._ended:
                return
            if receipt := self.narration.confirm():
                self._waiting = None
                self._queue.extend(receipt)
                self._cv.notify_all()

    def line(self, row: str | None) -> None:
        """Work begins whose line is one of the `aloud` row `row` (None for a tool
        without one). The reply's own words, released before this, are the line when
        there are any."""
        with self._cv:
            self._named = True
            if row is None or self._words:
                self.later(aloud.STILL)
            elif self.released():
                self.later(row)
            elif self._lines:
                self._say(row)

    def later(self, row: str) -> None:
        """A line of `row` waits for the next silence, in the place of one that waits."""
        with self._cv:
            if self._lines:
                self._waiting = row
                self._cv.notify_all()  # the reader has a time to wait for now

    def no_more_lines(self) -> None:
        with self._cv:
            self._lines = False
            self._waiting = None

    def _say(self, row: str) -> None:
        """Under the lock: queue a line of `row`, if the turn has not said them all. The
        work it is about goes on after it."""
        if self._ended or self._cancelled:
            return
        said = aloud.pick(row, self._lines_said)
        if said is not None:
            self._lines_said.add(said)
            self._queue.append(said)
            self._cv.notify_all()
        self._waiting = aloud.STILL if said or row != aloud.STILL else None

    def _idle(self) -> float | None:
        if not self.narration or not self._lines:
            return None
        row = self._waiting
        if row is None and (self._named or self.released()):
            return None
        # The words of an answer that has begun come within a second or two: a line now
        # would only hold them up.
        patient = row == aloud.STILL or (row is None and bool(self._raw.strip()))
        silence = STILL_SECONDS if patient else QUIET_SECONDS
        left = self.quiet_since + silence - time.monotonic()
        if left > 0:
            return left
        if row is None:
            row = aloud.THINKING if gateway.answering() else aloud.WAKING
        self._say(row)
        return 0

    def sounds(self, ready: float, seconds: float) -> None:
        """A piece of sound of this length was handed out at `ready`: it plays then, or
        once the piece before it has ended."""
        with self._cv:
            self.quiet_since = max(ready, self.quiet_since) + seconds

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
        expressive = config.expressive and config.voice != pocket.VOICE
        if request and expressive:
            config = delivery(request, config)
        # The page wakes its output device as the person presses: no silence added.
        self.speaker = _TimedSpeaker(lead_silence_s=0, tail_silence_s=0, config=config)
        self.speaker.quiet_since = started
        if request is not None:
            self.speaker.narration = Narration(request, expressive)
        self._lock = threading.Lock()
        self._claimed = False
        self._played = False
        self._played_at = math.inf  # when the page said so (`time.monotonic`)
        self._audio_s = 0.0  # the audio read so far
        self._read_end: float | None = None  # when its reading ended (`time.monotonic`)
        self._claimed_at = 0.0  # when a reader took it (`time.monotonic`)
        self._quiet = threading.Event()
        self._reading = False  # True once its reader began reading it
        # the next text written begins new words: at the turn's start, and after a tool
        # was named or a step began
        self._fresh = True

    def played(self) -> None:
        """The page finished playing the speech, or stopped it."""
        with self._lock:
            self._played = True
            self._played_at = min(self._played_at, time.monotonic())

    def heard_until(self) -> float:
        """When its last sound so far has been played, or was stopped, by the monotonic
        clock."""
        with self._lock:
            stopped = self._played_at
        return min(self.speaker.quiet_since, stopped)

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
        ``delta``'s text is spoken, a ``tool_call`` releases what was written before it,
        a ``tool_result`` from the web is about to be read (`aloud.READING`), an
        ``outcome`` and a ``change`` say the receipt of a change that was made
        (`aloud.receipt`, `aloud.made`), and ``done`` ends the speech (that of a turn
        stopped or taken back is cancelled). A look-up on the web
        that was made after a yes is no change: its answer is the point, and its receipt
        is said at the end if nothing else was."""
        if event == "delta":
            text = data["text"]
            if data.get("after_receipt") and self.speaker.narration:
                self.speaker.narration.after_receipt()
            if self._fresh and text.strip():
                self.speaker.starting(message_id)
                self._fresh = False
            self.speaker.feed(text)
        elif event == "tool_call":
            self._tool(data["name"])
            self.speaker.step()
        elif event == "tool_result" and self.speaker.narration:
            if data["ok"] and data["name"] in security.WEB:
                self.speaker.later(aloud.READING)
        elif event == "decision" and self.speaker.narration:
            self.speaker.no_more_lines()
            self.speaker.narration.pending = aloud.question(data)
            self.speaker.narration.playful = False
            self.speaker.narration.cue = None
        elif event == "outcome" and self.speaker.narration:
            narration = self.speaker.narration
            narration.outcome = data["outcome"]
            narration.receipt = aloud.receipt(data.get("spoken", ""), data.get("back"))
            if any(name in security.WEB for name in narration.tools):
                if data["outcome"] == "done":
                    self.speaker.later(aloud.READING)
            elif narration.receipt:
                self.speaker.confirm()
        elif event == "change" and self.speaker.narration:
            self.speaker.narration.outcome = data["outcome"]
            self.speaker.narration.receipt = aloud.made(
                data["change"], data.get("back")
            )
            self.speaker.confirm()
        elif event == "done":
            stopped = data.get("stopped")
            if stopped in ("cancelled", "taken_back"):
                self.cancel()
            else:
                self.speaker.end(stopped)

    def named(self, tool: str, what: str | None) -> None:
        """The model named `tool` in the reply it is writing, with its `what` if the
        tool has one: what it wrote before that is released, or a line is said."""
        self._tool(tool)
        self.speaker.flush()
        if self.speaker.narration:
            self.speaker.line(aloud.row(tool, what))

    def _tool(self, name: str) -> None:
        """A tool was named, or a step with it began: the text after this begins new
        words."""
        if self.speaker.narration:
            self.speaker.narration.tool(name)
        self._fresh = True

    def cancel(self) -> None:
        """Stop the speech now: nothing more is synthesized, and its reader ends."""
        self.speaker.cancel()
        self._quiet.set()

    def yield_to_synthesis(self) -> bool:
        """Background work can use the accelerator once the last chunk is made. False
        when nobody is reading the speech."""
        if self._quiet.wait(0.2):
            return True
        with self._lock:
            reading = self._reading
        if reading:
            self._quiet.wait(PLAY_CAP_SECONDS)
        return reading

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
                self.speaker.sounds(ready, len(pcm) / chunk.sample_rate)
                # the item being made is the last one taken: the next is taken only once
                # this one's pieces have all been read
                starts = self.speaker.starts.get(self.speaker.taken - 1)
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
