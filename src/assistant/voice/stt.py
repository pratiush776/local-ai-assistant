"""Local speech-to-text for the voice experiment (push-to-talk in the GUI).

A microphone clip from the composer is transcribed on-device with parakeet-mlx
(Apple-native; ~0.1s per short command once the model is resident) and the text is fed
into the ordinary turn — so a spoken message, or a spoken correction while a write is
pending, runs the same path a typed one does.

Isolation notes for the experiment:
- parakeet-mlx lives ONLY in this worktree's venv, never the shared base env.
- The import is guarded: if the engine isn't installed (e.g. run from the base env),
  `available()` is False and the GUI simply omits the mic — nothing else breaks.
- MLX is not safe to share across threads, so the model is both LOADED and RUN on a
  single dedicated worker thread (a one-worker pool). Gradio's own worker threads hand
  a clip to it and wait for the text.
"""

from __future__ import annotations

import logging
import os
import tempfile
import wave
from contextvars import copy_context

from assistant import volatile

from .runtime import NotLoaded
from .runtime import pool as _pool

log = logging.getLogger(__name__)
log.addFilter(volatile.public_record)

# The model that listens (the machine file's `voice.listening_model`), set once at the
# start (`use`), before it is loaded.
_model_id: str | None = None

# All MLX work (load + transcribe) runs on the one shared MLX thread (runtime.pool),
# which it shares with speech-out so a transcription can cut in between spoken sentences.
_model = None


def use(model_id: str) -> None:
    """Listen with the model `model_id` (a Hugging Face repository or a local folder)."""
    global _model_id
    _model_id = model_id


def _load():
    """Load the model; only the warm-up does (`lifecycle.load`)."""
    global _model
    if _model is None:
        from parakeet_mlx import from_pretrained

        log.info("loading STT model %s", _model_id)
        _model = from_pretrained(_model_id)
    return _model


def available() -> bool:
    """True when the STT engine is importable in this environment."""
    try:
        import parakeet_mlx  # noqa: F401

        return True
    except Exception:  # noqa: BLE001 — absence is a valid state (base env has no STT)
        return False


def _warm_blocking() -> None:
    model = _load()
    # Force Metal-kernel compilation now, on a fraction of a second of silence, so the
    # first real command costs ~0.2s and not the ~2s the first-ever transcribe pays.
    try:
        fd, path = tempfile.mkstemp(suffix=".wav")
        os.close(fd)
        with wave.open(path, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(16000)
            w.writeframes(b"\x00\x00" * 4800)  # 0.3s of silence
        model.transcribe(path)
        os.remove(path)
    except Exception:  # a failed pre-warm only costs the first command its compile
        log.exception("STT pre-warm failed")


def _loaded():
    """The model the warm-up loaded; `NotLoaded` while there is none (never loaded here,
    so a clip sent after an unload does not load it again)."""
    if _model is None:
        raise NotLoaded("the speech-in model is not loaded")
    return _model


def _transcribe(path: str) -> str:
    return _loaded().transcribe(path).text.strip()


def _normalise_to_wav(audio, sample_rate: int) -> tuple[str, bool]:
    """Return (wav path, is_temp). A str/PathLike is used as-is; WAV bytes or a mono PCM
    ndarray (int16, or float in [-1, 1]) is written to a temp wav at `sample_rate`."""
    if isinstance(audio, (str, os.PathLike)):
        return os.fspath(audio), False
    private = volatile.current.get()
    fd, path = tempfile.mkstemp(suffix=".wav", dir=private.folder if private else None)
    os.close(fd)
    if isinstance(audio, (bytes, bytearray)):
        with open(path, "wb") as f:
            f.write(audio)
    else:
        import numpy as np

        arr = np.asarray(audio)
        arr = (
            (np.clip(arr, -1, 1) * 32767).astype("<i2")
            if arr.dtype.kind == "f"
            else arr.astype("<i2")
        )
        with wave.open(path, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(int(sample_rate))
            w.writeframes(arr.tobytes())
    return path, True


def _recognise_blocking(audio, sample_rate: int) -> str:
    path, is_temp = _normalise_to_wav(audio, sample_rate)
    try:
        return _transcribe(path) if path else ""
    finally:
        if is_temp:
            try:
                os.remove(path)
            except OSError:
                pass


def recognize(audio, sample_rate: int = 16000) -> str:
    """Transcribe a mic clip to text. `audio` is a WAV file path (str/PathLike), WAV bytes,
    or a mono PCM ndarray (int16, or float in [-1, 1]) at `sample_rate`. Empty string for no
    audio or any failure — the caller treats that as 'nothing was said' and runs nothing —
    but `NotLoaded` while the model is not loaded."""
    if not available() or audio is None:
        return ""
    if isinstance(audio, (str, bytes, bytearray)) and len(audio) == 0:
        return ""
    try:
        return _pool.submit(
            copy_context().run, _recognise_blocking, audio, sample_rate
        ).result()
    except NotLoaded:
        raise
    except Exception:  # a bad clip must never break the turn
        log.exception("transcription failed")
        return ""
