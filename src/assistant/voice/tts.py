"""Local, expressive text-to-speech for the voice experiment (speech-out).

When a turn was started by voice, its answer is spoken back on-device with Libra-TTS
(0.3B, Apple-MLX, ~4x real-time), sentence by sentence, each in pieces handed out as it is
generated, so the first words play within a fraction of a second. Default voice `nina`,
default style `warm` for a natural delivery; any nonverbal tags already present in the
text (<laugh>, <sigh>, <short pause>, ...) are rendered as written.

Isolation / threading mirror speech-in (stt.py):
- libra-tts lives ONLY in the worktree venv; a guarded import keeps the GUI silent (not
  broken) when it isn't installed.
- Every MLX call runs on the one shared worker thread (runtime.pool). A sentence streamed
  with `_stream_one` is one job per piece, so a transcription can cut in between pieces.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass

# Importing runtime sets MLX_ENABLE_TF32 (Libra's codec head needs exact fp32) before any
# matmul, and gives us the one shared MLX worker thread.
from .runtime import NotLoaded
from .runtime import pool as _pool

log = logging.getLogger(__name__)

# Libra's rate: the page opens its audio at it, so pieces are not resampled one by one.
SAMPLE_RATE = 24000
# The voice and style of a config that names none: Libra's `nina`, in `warm`, a real
# Libra style for an expressive delivery. The app speaks in the machine file's default
# voice and style instead, until Settings picks others.
VOICE = "nina"
STYLE = "warm"


@dataclass(frozen=True)
class TTSConfig:
    """How a reply is spoken — the synthesizer's knobs, chosen by the app. The core speaks the
    text it is given VERBATIM; shaping text for speech (markdown, dates, stray tags) is a
    separate, opt-in helper (`clean_for_speech`), never forced inside synthesis."""

    voice: str = VOICE
    style: str = STYLE
    pace: str | None = None
    seed: int = 0
    expressive: bool = True  # allow conversational vocal cues in the speech renderer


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
# The model that speaks (the machine file's `voice.speaking_model`) and the voice it is
# warmed up in, set once at the start (`use`), before it is loaded.
_model: str | None = None
_warm_in = DEFAULT_TTS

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
# A list read aloud, at the start of a line (or of the text): an item's number ("1." or
# "2)" and a space), a bullet ("-", "*", "•" and a space), and a line that ends in ":".
_LIST_NUMBER = re.compile(r"^[ \t]*(\d{1,2})[.)][ \t]+", re.MULTILINE)
_BULLET = re.compile(r"^[ \t]*[-*•][ \t]+", re.MULTILINE)
_AFTER_COLON = re.compile(r":[ \t]*\n+")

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
# Spell the separator between times. A speech engine can treat the dash as
# subtraction or skip the end's minutes. The right side must look like a
# clock, so dates, distances and bare numeric ranges keep their meaning.
_CLOCK_RANGE = re.compile(
    r"\b((?:[01]?\d|2[0-3])(?::[0-5]\d)?(?:[ \t]*[ap]\.?m\.?)?)"
    r"(?:[ \t]*[–—-][ \t]*|[ \t]+to[ \t]+)"
    r"((?:[01]?\d|2[0-3])(?::[0-5]\d)?)([ \t]*[ap]\.?m\b|(?<=:\d\d)\b)",
    re.IGNORECASE,
)


def _say_range(m) -> str:
    start, end, period = m.groups()
    if period and re.fullmatch(r"0[1-9](?::[0-5]\d)?", start):
        # A shared PM in "02:15–03:20 PM" rules out a 24-hour reading.
        start = start[1:]
    return f"{start} to {end}{period}"


# Convert only an unambiguous 24-hour clock. A bare "2:15" can be the
# start of "2:15 to 3:20 PM". Never give it an invented morning or append
# another period to an explicit AM/PM, including zero-padded "02:15 PM".
_HHMM = re.compile(
    r"\b(0\d?|1[3-9]|2[0-3]):([0-5]\d)\b(?!\s*[ap]\.?m\b)", re.IGNORECASE
)
# Some speech engines drop ":05" in "12:05 p.m.". Spell out the short
# minute only for a clock with a period, keeping durations and ratios intact.
_SHORT_MINUTE = re.compile(
    r"\b(0?[1-9]|1[0-2]):0([1-9])[ \t]*(?=[ap]\.?m\b)", re.IGNORECASE
)
_CLOCK_WORDS = [
    "zero",
    "one",
    "two",
    "three",
    "four",
    "five",
    "six",
    "seven",
    "eight",
    "nine",
    "ten",
    "eleven",
    "twelve",
]


def _say_short_minute(m) -> str:
    return f"{_CLOCK_WORDS[int(m[1])]} oh {_CLOCK_WORDS[int(m[2])]} "


def _say_date(m) -> str:
    mo, d = int(m[1]), int(m[2])
    return f"{_MONTHS[mo - 1]} {d}" if 1 <= mo <= 12 else m.group(0)


def _say_time(m) -> str:
    h, mn = int(m[1]), int(m[2])
    period = "a.m." if h < 12 else "p.m."
    if m.string.startswith(".", m.end()):
        period = period[:-1]  # the sentence's own dot completes the abbreviation
    h12 = h % 12 or 12
    return f"{h12} {period}" if mn == 0 else f"{h12}:{mn:02d} {period}"


def use(model: str, warm_in: TTSConfig) -> None:
    """Speak with the model `model` (a Hugging Face repository or a local folder), and
    warm it up in `warm_in`, its default voice and style."""
    global _model, _warm_in
    _model = model
    _warm_in = warm_in


def available() -> bool:
    """True when the TTS engine is importable in this environment."""
    try:
        import libra_tts  # noqa: F401

        return True
    except Exception:  # noqa: BLE001 — absence is a valid state (base env has no TTS)
        return False


# The tag of a source an answer cites (`knowledge.sources`), and a bare number in
# brackets the same way: never read aloud.
_CITED = re.compile(r"[ \t]*\[S?\d+(?:\s*,\s*S?\d+)*\]")


def clean_for_speech(text: str | None) -> str | None:
    """Turn an answer bubble into speakable text: drop the meta/sources line, emoji and
    markdown, and strip any angle-bracketed run that isn't one of Libra's nonverbal tags
    (so a stray <...> is never read as an event). None if nothing is left."""
    if not text:
        return None
    t = _CITED.sub("", text)  # a source's tag, "[S2]" or "[S2, S3]", is for the page
    t = _SUB.sub(" ", t)
    t = _EMOJI.sub("", t)
    t = _ANGLE.sub(lambda m: m.group(0) if m.group(0).lower() in KNOWN_TAGS else " ", t)
    t = _MD.sub(" ", t)
    t = _ISO_DATE.sub(_say_date, t)  # 2026-12-03 -> December 3
    t = _CLOCK_RANGE.sub(_say_range, t)
    t = _HHMM.sub(_say_time, t)  # 17:00 -> 5 p.m.
    t = _SHORT_MINUTE.sub(_say_short_minute, t)
    t = t.replace("—", ", ").replace(" · ", ", ").replace("·", " ")
    # "1. Otters" -> "1, Otters": the number is read and the item goes on
    t = _LIST_NUMBER.sub(r"\1, ", t)
    t = _BULLET.sub("", t)
    t = _AFTER_COLON.sub(": ", t)  # a line ending in ":" runs on into the next
    t = re.sub(r"\n+", ". ", t)
    t = re.sub(r"[ \t]+", " ", t)
    t = re.sub(
        r"\s+([,.!?])", r"\1", t
    )  # no space before punctuation ("Done ," -> "Done,")
    return t.strip() or None


def choices() -> dict:
    """What Libra offers to speak in, in the order of its config: `{"voices": [{"name",
    "label"}], "styles": [name], "paces": [name]}`. Read from the model's `config.json`
    only (the weights are not loaded), so it is cheap where the engine is installed."""
    from libra_tts.config import Config, model_dir

    from . import pocket

    cfg = Config(model_dir(_model))
    extra = (
        [{"name": pocket.VOICE, "label": "Alba · English"}]
        if pocket.installed()
        else []
    )
    return {
        "voices": [
            {"name": name, "label": v["display"]} for name, v in cfg.voices.items()
        ]
        + extra,
        "styles": list(cfg.styles),
        "paces": list(cfg.paces),
    }


def _load():
    """Load Libra; only the warm-up does (`lifecycle.load`)."""
    global _tts
    if _tts is None:
        from libra_tts import LibraTTS

        log.info("loading TTS model %s", _model)
        # compile left off. An A/B (2026-12-03) found compile=True gives BIT-IDENTICAL audio
        # (max sample diff 0, corr 1.0) and no speed difference that survives this machine's
        # load noise — the apparent win was a warm-kernel-cache ordering artifact. Revisit only
        # on a quiet machine if TTS latency ever needs squeezing.
        _tts = LibraTTS(model=_model, backend="mlx", compile=False)
        if _tts.sample_rate != SAMPLE_RATE:
            log.warning(
                "TTS speaks at %s Hz, not the %s Hz the page is told",
                _tts.sample_rate,
                SAMPLE_RATE,
            )
    return _tts


def _loaded():
    """Libra as the warm-up loaded it; `NotLoaded` while it is not (never loaded here,
    so speech asked for after an unload does not load it again)."""
    if _tts is None:
        raise NotLoaded("the speech-out model is not loaded")
    return _tts


# Long enough (about 5 s) for every piece size of the streamed path (libra_stream), which
# MLX compiles per size, to be seen once before the first real sentence. A sentence's last
# piece can be any size up to the full one; a size first seen costs it a few ms.
WARM_STREAM = "Warming up the voice, so that the first answer starts at once."


def _warm_blocking() -> None:
    tts = _load()
    try:
        tts.synthesize(
            "Warming up.", voice=_warm_in.voice, lang="en", style=_warm_in.style
        )
        for _ in _stream_one(WARM_STREAM, _warm_in):
            pass
    except Exception:  # a failed pre-warm only costs the first reply its compile
        log.exception("TTS pre-warm failed")


def _synth_one(text: str, config: TTSConfig = DEFAULT_TTS):
    """Synthesize one piece of text on the CURRENT thread (callers put it on the shared MLX
    worker via `synthesize` or `runtime.run`). Speaks `text` verbatim — no shaping here."""
    import numpy as np

    tts = _loaded()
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


def _stream_one(
    text: str, config: TTSConfig = DEFAULT_TTS, tail_s: float | None = None
):
    """`_synth_one`'s speech, yielded as it is generated: `(sample_rate, pcm)` pieces, int16
    mono, which joined are the audio `_synth_one` gives up to the decoder's rounding, for a
    text of one utterance (one sentence always is, up to about 20 s of speech); a longer text
    gets other codes (see `libra_stream`). A piece may be empty (silence held back while it may still end the
    sentence). With `tail_s`, at most that much near-silence follows the last voiced
    sound. Each `next()` does its work on the CURRENT thread: callers pull on the shared
    MLX worker (`runtime.run`); closing the generator stops the synthesis."""
    tts = _loaded()  # before the streaming code is imported: it needs MLX
    import numpy as np

    from . import libra_stream

    if not text:
        return
    for audio in libra_stream.stream(
        tts,
        text,
        voice=config.voice,
        lang="en",
        style=config.style,
        pace=config.pace,
        seed=config.seed,
        tail_s=tail_s,
    ):
        yield tts.sample_rate, (np.clip(audio, -1, 1) * 32767).astype("<i2")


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
