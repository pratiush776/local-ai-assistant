"""The one owner of whether the speech engines are loaded: `load` warms both up in the
background, `unload` stops all speaking and gives their memory back, and `hold` puts them
away for a while (a video needs the memory) without changing what was asked for.

Every load and drop runs on the one MLX thread (`runtime.pool`), in the order asked, and
nothing here waits on that thread: each call returns at once and may come from any
thread, the MLX thread too. The engines are loaded here only: speech-in and speech-out
use what is loaded (`stt._loaded`, `tts._loaded`) and fail with `runtime.NotLoaded`
while it is not, so a use after an unload never loads them again.

A load that ends after an unload (or a hold) was asked for is discarded: the drop that
was asked for is queued behind it on the MLX thread, and it finds the load stale
(`_generation`), so it never reads as ready.
"""

import gc
import logging
import threading

from . import pocket, runtime, speaker, stt, tts

log = logging.getLogger(__name__)

UNLOADED = "unloaded"
LOADING = "loading"
READY = "ready"
FAILED = "failed"

_lock = threading.Lock()
_state = UNLOADED
_failed_sides: frozenset[str] = frozenset()
# Counts the loads and drops asked for: a load that finds another number when it ends
# was unloaded meanwhile.
_generation = 0
# Whether the engines were asked to be loaded (`load`) and not unloaded since (`unload`).
_wanted = False
# Why the engines are put away (`hold`), however they were asked for.
_holds: set[str] = set()


def state() -> str:
    """`UNLOADED`, `LOADING`, `READY`, or `FAILED` (the last load raised)."""
    return _state


def held() -> bool:
    """Whether the engines are put away (`hold`) for at least one reason."""
    with _lock:
        return bool(_holds)


def load() -> None:
    """Load both engines on the MLX thread, each warmed up so its first use is fast; one
    that is not installed is left out. Returns at once (state `LOADING`). Nothing when
    they are loading or loaded already; while held, they load on the last `release`."""
    global _wanted
    with _lock:
        _wanted = True
        _start()


def unload() -> bool:
    """Stop every speaker (a reply being read out, a preview) and drop both engines on
    the MLX thread, giving their memory back. A transcription already on the MLX thread
    finishes; one sent after this fails (`runtime.NotLoaded`). Returns at once: True
    when anything was loaded, loading, failed half-loaded, or speaking."""
    global _wanted
    with _lock:
        _wanted = False
        return _put_away()


def hold(reason: str) -> bool:
    """Put the engines away for `reason`, as `unload` does, without changing whether
    they are asked for: until every reason is released, a `load` loads nothing. True as
    for `unload`."""
    with _lock:
        _holds.add(reason)
        return _put_away()


def release(reason: str) -> None:
    """Take back the hold for `reason` (nothing when there is none). Once no reason is
    left, the engines load again if they are still asked for."""
    with _lock:
        _holds.discard(reason)
        if _wanted:
            _start()


def _start() -> None:
    """Under the lock: start a load, unless one is under way or done, or the engines are
    held."""
    global _state, _generation
    if _holds or _state in (LOADING, READY):
        return
    _generation += 1
    _state = LOADING
    runtime.pool.submit(_load, _generation)


def _put_away() -> bool:
    """Under the lock: cancel every speaker and queue the drop. True when anything was
    loaded, loading, failed or speaking."""
    global _state, _generation
    spoke = speaker.cancel_all()
    if _state == UNLOADED:
        return spoke
    _generation += 1
    _state = UNLOADED
    # under the lock: a load asked for after this one is queued behind the drop
    pocket.pool.submit(pocket.release)
    runtime.pool.submit(_drop)
    return True


def available(side: str) -> bool:
    """An unavailable speaker should never disable the microphone, or vice versa."""
    return _state == READY and side not in _failed_sides


def _load(generation: int) -> None:
    """Warm engines independently on the serial MLX thread and publish once."""
    global _state, _failed_sides
    failed = set()
    warmed = False
    for side, engine in (("listen", stt), ("speak", tts)):
        try:
            if engine.available():
                engine._warm_blocking()
                warmed = True
        except Exception:
            failed.add(side)
            log.exception("Could not start the %s side of voice", side)
    with _lock:
        if generation == _generation:
            _failed_sides = frozenset(failed)
            _state = READY if warmed or not failed else FAILED


def _drop() -> None:
    """On the MLX thread: let go of both engines and hand MLX's freed memory back to the
    system (measured: 3.0 GB loaded, 0.5 GB after)."""
    try:
        had = stt._model is not None or tts._tts is not None
        stt._model = None
        tts._tts = None
        gc.collect()
        if had:
            import mlx.core

            mlx.core.clear_cache()
    except Exception:
        log.exception("the speech engines could not be dropped")
