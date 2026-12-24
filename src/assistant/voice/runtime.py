"""One MLX worker thread shared by speech-in (STT) and speech-out (TTS), plus the fp32
flag both engines need set before their first MLX matmul.

MLX is not safe to drive from several threads, so every MLX call — loading a model,
transcribing a clip, synthesizing a sentence — runs on this single thread. Sharing ONE
thread (rather than one per model) also means a transcription can cut in right after the
sentence currently being synthesized, which is what makes a spoken interruption feel
immediate.

While the engines are used, and for `STAY_SECONDS` after, they stay in place in memory
(`_Stay`). The language model fills most of a small Mac, and macOS packs away what was
not used for two seconds: the voice's 1.7 GB were unpacked again for almost every answer,
and after a longer pause they came back from the disk, 6 seconds before its first word.
"""

import logging
import os
import sys
import threading
import time

# Libra's codec head needs exact fp32. MLX reads this once, before its first matmul, so it
# must be set before either engine touches MLX. It lives here — which both engines import —
# so a host that loads speech-in first is as safe as one that loads speech-out first. (It
# used to sit in the TTS module alone, which only worked because the GUI imported TTS first.)
os.environ.setdefault("MLX_ENABLE_TF32", "0")

from concurrent.futures import Future, ThreadPoolExecutor

log = logging.getLogger(__name__)

# How long after their last use the engines stay in place: as long as the language
# model's server does (llama.cpp, `GGML_METAL_RESIDENCY_KEEP_ALIVE_S`).
STAY_SECONDS = 180.0
# macOS takes the memory back two seconds after the chip used it last.
_BEAT_SECONDS = 1.0
_ROOM = 512 * 2**20  # what recognising or speaking takes beside the models, in bytes


class NotLoaded(RuntimeError):
    """An engine was used while it is not loaded: only `lifecycle.load` loads them."""


class _Stay:
    """Keeps what MLX holds in place while it is used. Its limit alone does not: that
    only ties all of it to whatever the chip does next. So the chip is given a very small
    sum every `_BEAT_SECONDS`, which takes 2 ms. Everything but the clock that asks for it
    runs on the MLX thread."""

    def __init__(self) -> None:
        self.limit = 0  # in bytes; 0: nothing is kept in place
        self.used_at = 0.0
        self._clock: threading.Thread | None = None
        self._refused = False

    def use(self) -> None:
        """The engines are used now, or about to be."""
        self.used_at = time.monotonic()
        mlx = sys.modules.get("mlx.core")  # not there before an engine was loaded
        if mlx is None or self._refused:
            return
        try:
            held = mlx.get_active_memory()
            if held and held + _ROOM // 2 > self.limit:
                mlx.set_wired_limit(held + _ROOM)
                self.limit = held + _ROOM
                self._beat()
        except Exception:  # an older macOS, or more than it allows: they go without
            log.info("the voice does not stay in place in memory", exc_info=True)
            self._refused = True
            return
        if self.limit and self._clock is None:
            self._clock = threading.Thread(target=self._tick, name="stay", daemon=True)
            self._clock.start()

    def _tick(self) -> None:
        beat = None
        while time.monotonic() - self.used_at < STAY_SECONDS:
            time.sleep(_BEAT_SECONDS)
            if beat is None or beat.done():  # else the engines are at work themselves
                beat = pool.aside(self._beat)
        pool.aside(self._end)

    def _beat(self) -> None:
        mlx = sys.modules["mlx.core"]
        mlx.eval(mlx.array(1.0) + mlx.array(1.0))

    def _end(self) -> None:
        """Let go, unless they were used a moment ago."""
        self._clock = None
        if time.monotonic() - self.used_at < STAY_SECONDS:
            self.use()
            return
        self.limit = 0
        sys.modules["mlx.core"].set_wired_limit(0)


_stay = _Stay()


class _Worker(ThreadPoolExecutor):
    def submit(self, fn, /, *args, **kwargs) -> Future:
        def work():
            _stay.use()
            return fn(*args, **kwargs)

        return super().submit(work)

    def aside(self, fn) -> Future | None:
        """Run `fn` on the thread too, which is no use of the engines. None when the
        process ends."""
        try:
            return super().submit(fn)
        except RuntimeError:
            return None


pool = _Worker(max_workers=1, thread_name_prefix="mlx")


def wake() -> None:
    """Somebody is about to speak: what was packed away comes back now, all at once, and
    not piece by piece while they wait for it. Returns at once."""
    pool.submit(int)


def run(fn, *args, **kwargs):
    """Run `fn` on the shared MLX worker and block for its result — the only safe way to
    touch MLX from another thread."""
    return pool.submit(fn, *args, **kwargs).result()
