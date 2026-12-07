"""Local, expressive text-to-speech for the voice experiment (speech-out).

When a turn was started by voice, its answer is spoken back on-device with Libra-TTS
(0.3B, Apple-MLX, ~4x real-time), sentence by sentence so the first words play within
about a second. Default voice `nina`, default style `warm` for a natural delivery; any
nonverbal tags already present in the text (<laugh>, <sigh>, <short pause>, ...) are
rendered as written.

Isolation / threading mirror speech-in (stt.py):
- libra-tts lives ONLY in the worktree venv; a guarded import keeps the GUI silent (not
  broken) when it isn't installed.
- Every MLX call runs on the one shared worker thread (runtime.pool), one sentence per
  job, so a transcription can cut back in between spoken sentences.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass

# Importing runtime sets MLX_ENABLE_TF32 (Libra's codec head needs exact fp32) before any
# matmul, and gives us the one shared MLX worker thread.
from .runtime import pool as _pool

log = logging.getLogger(__name__)

MODEL_REPO = "Ekam/Libra-TTS"
VOICE = "nina"
STYLE = "warm"  # a real Libra style: every spoken reply gets this expressive delivery


@dataclass(frozen=True)
class TTSConfig:
    """How a reply is spoken — the synthesizer's knobs, chosen by the app. The core speaks the
    text it is given VERBATIM; shaping text for speech (markdown, dates, stray tags) is a
    separate, opt-in helper (`clean_for_speech`), never forced inside synthesis."""

    voice: str = VOICE
    style: str = STYLE
    pace: str | None = None
    seed: int = 0


DEFAULT_TTS = TTSConfig()

# Libra's nonverbal events; any OTHER <...> in an answer (a stray tag, HTML) is dropped
# before speaking so Libra never reads it as an event. Kept in step with LibraTTS.tags.
KNOWN_TAGS = frozenset(
    {
        "<laugh>",
        "<chuckle>",
        "<giggle>",
        "<snicker>",
        "<sigh>",
        "<gasp>",
        "<breath>",
        "<heavy breath>",
        "<exhales>",
        "<phew>",
        "<short pause>",
        "<long pause>",
        "<cough>",
        "<throat-clearing>",
        "<sneeze>",
        "<yawn>",
        "<sob>",
        "<cry>",
        "<whimper>",
        "<groan>",
        "<tsk>",
        "<shout>",
    }
)

_tts = None

_SUB = re.compile(
    r"<sub>.*?</sub>", re.DOTALL
)  # the meta line + "click for sources" hint
_ANGLE = re.compile(r"<[^>]{1,40}>")  # any angle-bracketed run (keep only known tags)
_MD = re.compile(
    r"[*`#_|~]+"
)  # markdown emphasis markers (not '>': it closes our tags)
_EMOJI = re.compile(
    "[\U0001f000-\U0001faff\U00002600-\U000027bf\U0001f1e6-\U0001f1ff←-⇿⌀-⏿⬀-⯿]"
)
_SENT = re.compile(r".+?(?:[.!?…]+(?=\s|$)|$)", re.DOTALL)

# Spoken forms for dates and times: an answer's "2026-12-03 at 17:00" otherwise reads out
# as "two-twenty-six to twelve-oh-three at 17 o'clock". ("2 p.m." already reads naturally.)
_MONTHS = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)
_ISO_DATE = re.compile(r"\b\d{4}-(\d{2})-(\d{2})\b")
_HHMM = re.compile(r"\b([01]?\d|2[0-3]):([0-5]\d)\b")


def _say_date(m) -> str:
    mo, d = int(m[1]), int(m[2])
    return f"{_MONTHS[mo - 1]} {d}" if 1 <= mo <= 12 else m.group(0)


def _say_time(m) -> str:
    h, mn = int(m[1]), int(m[2])
    period = "a.m." if h < 12 else "p.m."
    h12 = h % 12 or 12
    return f"{h12} {period}" if mn == 0 else f"{h12}:{mn:02d} {period}"


def available() -> bool:
    """True when the TTS engine is importable in this environment."""
    try:
        import libra_tts  # noqa: F401

        return True
    except Exception:  # noqa: BLE001 — absence is a valid state (base env has no TTS)
        return False


def clean_for_speech(text: str | None) -> str | None:
    """Turn an answer bubble into speakable text: drop the meta/sources line, emoji and
    markdown, and strip any angle-bracketed run that isn't one of Libra's nonverbal tags
    (so a stray <...> is never read as an event). None if nothing is left."""
    if not text:
        return None
    t = _SUB.sub(" ", text)
    t = _EMOJI.sub("", t)
    t = _ANGLE.sub(lambda m: m.group(0) if m.group(0).lower() in KNOWN_TAGS else " ", t)
    t = _MD.sub(" ", t)
    t = _ISO_DATE.sub(_say_date, t)  # 2026-12-03 -> December 3
    t = _HHMM.sub(_say_time, t)  # 17:00 -> 5 p.m.
    t = t.replace("—", ", ").replace(" · ", ", ").replace("·", " ")
    t = re.sub(r"\n+", ". ", t)
    t = re.sub(r"[ \t]+", " ", t)
    t = re.sub(
        r"\s+([,.!?])", r"\1", t
    )  # no space before punctuation ("Done ," -> "Done,")
    return t.strip() or None


def _load():
    global _tts
    if _tts is None:
        from libra_tts import LibraTTS

        log.info("loading TTS model %s", MODEL_REPO)
        # compile left off. An A/B (2026-12-03) found compile=True gives BIT-IDENTICAL audio
        # (max sample diff 0, corr 1.0) and no speed difference that survives this machine's
        # load noise — the apparent win was a warm-kernel-cache ordering artifact. Revisit only
        # on a quiet machine if TTS latency ever needs squeezing.
        _tts = LibraTTS(backend="mlx", compile=False)
    return _tts


def _warm_blocking() -> None:
    tts = _load()
    try:
        tts.synthesize("Warming up.", voice=VOICE, lang="en", style=STYLE)
    except Exception:  # a failed pre-warm only costs the first reply its compile
        log.exception("TTS pre-warm failed")


def warm() -> None:
    """Load + pre-compile Libra on the shared MLX thread so the first spoken reply is
    fast. No-op when the TTS engine isn't installed (base env)."""
    if available():
        _pool.submit(_warm_blocking)


def _synth_one(text: str, config: TTSConfig = DEFAULT_TTS):
    """Synthesize one piece of text on the CURRENT thread (callers put it on the shared MLX
    worker via `synthesize` or `runtime.run`). Speaks `text` verbatim — no shaping here."""
    import numpy as np

    tts = _load()
    # nothing to say -> empty audio, never an error (mirrors recognize's "" for "nothing said")
    if not text:
        return tts.sample_rate, np.zeros(0, dtype="<i2")
    audio = tts.synthesize(
        text,
        voice=config.voice,
        lang="en",
        style=config.style,
        pace=config.pace,
        seed=config.seed,
    )
    # int16 so a streaming player doesn't peak-normalise each sentence separately (which would
    # make the volume jump between sentences).
    pcm = (np.clip(np.asarray(audio), -1, 1) * 32767).astype("<i2")
    return tts.sample_rate, pcm


def synthesize(text: str, config: TTSConfig = DEFAULT_TTS):
    """The speech-out CORE: text in, audio out — spoken VERBATIM (shape it first with the
    opt-in `clean_for_speech` helper if you want markdown, dates or stray tags handled).
    Returns `(sample_rate, pcm)`, int16 mono. Runs on the one shared MLX worker and blocks for
    the result, so it is safe to call from any thread. One narrow seam: swapping the engine
    behind it is a change here, not in any caller."""
    return _pool.submit(_synth_one, text, config).result()


# Don't treat these abbreviations' dots as sentence ends — otherwise "5 p.m." splits into
# "5 p.m." | "…" and the reply audibly cuts mid-sentence.
_ABBR = (
    "a.m.",
    "p.m.",
    "e.g.",
    "i.e.",
    "etc.",
    "vs.",
    "Dr.",
    "Mr.",
    "Mrs.",
    "Ms.",
    "No.",
)


def sentences(text: str) -> list[str]:
    protected = text
    for a in _ABBR:
        protected = protected.replace(a, a.replace(".", "\x00"))
    return [
        m.replace("\x00", ".").strip() for m in _SENT.findall(protected) if m.strip()
    ]
