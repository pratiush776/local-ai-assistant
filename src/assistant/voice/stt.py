"""Local Parakeet recognition. Only the shared MLX worker touches the model.

The streaming microphone supplies mono PCM at the model rate. Older WAV clients
still work, without writing recordings to disk or launching a media process.
"""

from __future__ import annotations

import io
import logging
import os
import wave
from contextvars import copy_context
from dataclasses import dataclass

from assistant import volatile

from . import vad
from .runtime import NotLoaded
from .runtime import pool as _pool

log = logging.getLogger(__name__)
log.addFilter(volatile.public_record)

_model_id: str | None = None
_model = None
_bits = 16
_streaming = False


def use(model_id: str) -> None:
    """Set the repository or local folder once before loading."""
    global _model_id
    _model_id = model_id


def quantization() -> int:
    return _bits


def streaming_available() -> bool:
    return _streaming and _model is not None


def _load():
    """Load and optionally compress the linear layers. Never edit the source checkpoint."""
    global _model, _bits
    if _model is None:
        from parakeet_mlx import from_pretrained

        model = from_pretrained(_model_id)
        _bits = 16
        if os.environ.get("SPLASH_ASR_BITS", "8") == "8":
            try:
                import mlx.core as mx
                from mlx import nn

                nn.quantize(
                    model,
                    group_size=64,
                    bits=8,
                    class_predicate=lambda _, layer: (
                        isinstance(layer, nn.Linear) and layer.weight.shape[1] % 64 == 0
                    ),
                )
                mx.eval(model.parameters())
                _generate(model, bytes(9600))
                _bits = 8
            except (
                ImportError,
                RuntimeError,
                TypeError,
                KeyError,
                ValueError,
                AttributeError,
            ):
                # A partially converted model is unsafe to reuse.
                log.warning("Voice compression unavailable, using original weights")
                del model
                model = from_pretrained(_model_id)
        _model = model
    return _model


def available() -> bool:
    """True when the STT engine is importable in this environment."""
    try:
        import parakeet_mlx  # noqa: F401

        return True
    except Exception:  # noqa: BLE001 - optional native dependency
        return False


def _warm_blocking() -> None:
    global _streaming
    _streaming = False
    model = _load()
    if _bits != 8:
        _generate(model, bytes(9600))
    if vad.enabled():
        try:
            vad.Silero()(bytes(vad.FRAME * 2))
            _streaming = True
        except Exception:  # noqa: BLE001 - optional detector fallback
            log.warning("Speech detector unavailable, keeping clip recognition")


def _loaded():
    if _model is None:
        raise NotLoaded("the speech-in model is not loaded")
    return _model


def _transcribe(path: str) -> str:
    return _loaded().transcribe(path).text.strip()


@dataclass(frozen=True)
class Word:
    text: str
    start: float
    sure: float = 1.0  # how certain the recognizer is of its letters, from 0 to 1


def _generate(model, pcm: bytes):
    """PCM16 little-endian, 16 kHz, already resampled by the microphone."""
    import mlx.core as mx
    import numpy as np
    from parakeet_mlx.audio import get_logmel

    if model.preprocessor_config.sample_rate != vad.RATE:
        raise ValueError("Expected a 16 kHz recognizer")
    audio = mx.array(np.frombuffer(pcm, dtype="<i2"), dtype=mx.float32) / 32768.0
    return model.generate(get_logmel(audio, model.preprocessor_config))[0]


def decode(pcm: bytes, offset: float = 0) -> list[Word]:
    """Return whole words, with punctuation attached."""
    model = _loaded()
    if len(pcm) < vad.FRAME * 2:
        return []
    result = _generate(model, pcm)
    words = []
    for token in result.tokens:
        if not token.text:
            continue
        # Whether a full stop or a comma follows is a guess even after a certain word.
        letters = any(each.isalnum() for each in token.text)
        sure = token.confidence if letters else 1.0
        if not words or token.text[0].isspace():
            words.append(Word(token.text, offset + token.start, sure))
        else:
            word = words[-1]
            sure = min(word.sure, sure)
            words[-1] = Word(word.text + token.text, word.start, sure)
    return words


def _recognise_blocking(audio, sample_rate: int) -> str:
    """Compatibility path for the original WAV and array API."""
    _loaded()
    if isinstance(audio, (str, os.PathLike)):
        return _transcribe(os.fspath(audio))

    import numpy as np

    if isinstance(audio, (bytes, bytearray)):
        with wave.open(io.BytesIO(audio)) as wav:
            if wav.getnchannels() != 1 or wav.getsampwidth() != 2:
                raise ValueError("Expected mono PCM16")
            sample_rate = wav.getframerate()
            samples = np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2")
    else:
        samples = np.asarray(audio)
        if samples.dtype.kind == "f":
            samples = np.clip(samples, -1, 1) * 32767
    if sample_rate != vad.RATE:
        from scipy.signal import resample_poly

        if not 8000 <= sample_rate <= 192000 or len(samples) > sample_rate * 300:
            raise ValueError("Invalid clip format or duration")
        samples = resample_poly(samples.astype(np.float32), vad.RATE, sample_rate)
    pcm = np.clip(samples, -32768, 32767).astype("<i2").tobytes()
    if len(pcm) < vad.FRAME * 2:
        return ""
    return _generate(_loaded(), pcm).text.strip()


def recognize(audio, sample_rate: int = 16000) -> str:
    """Compatibility result. The live stream distinguishes failure from silence."""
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
    except Exception:  # noqa: BLE001 - invalid input and native decoder errors
        log.warning("Could not transcribe audio clip")
        return ""
