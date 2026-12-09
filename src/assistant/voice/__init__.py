"""Local, on-device voice: speech-in (STT) and expressive speech-out (TTS).

Backend/frontend-agnostic: depends only on the speech engines (parakeet, libra), numpy,
the stdlib and the machine file's value of them (`machine.Voice`, handed in by `use`) —
never on the turn loop or a GUI — so it ports into another backend or frontend by
import. Two edges:

- the TTS/STT CORE (audio edge): `synthesize(text, config)` turns text into audio, spoken
  VERBATIM, and `recognize(audio)` turns a mic clip into text. Over the TTS core sit opt-in
  helpers the app may choose — `clean_for_speech`/`sentences` to shape text for speech, and the
  streaming `Speaker`/`speak` that start audio mid-answer (interrupted by closing the chunk
  stream). None of them are forced inside the core: the app decides what text goes in.
- backend edge (text): `speech_instruction()` is the instruction a backend appends so the model
  writes a spoken-shaped reply. The backend stays voice-agnostic — it only appends the string.

All MLX work (STT and TTS) runs on the ONE shared worker thread in `runtime`, which also sets
the fp32 flag both engines need before their first matmul. Availability is reported per engine
(`stt_available` / `tts_available`) so a host can use whichever half is installed.

The engines are loaded and unloaded by one owner (`lifecycle`): `load` warms both up in the
background, `unload` stops all speaking and gives their memory back, `hold`/`release` put them
away for a while without changing whether they are asked for, and `state` says where they are.
Nothing else loads them: speech asked for while they are not loaded fails with `NotLoaded`.

These calls block (they are CPU/GPU-bound), so an async host should run them off its event loop.
"""

from assistant.machine import Voice

from . import lifecycle, prompt, runtime, speaker, stt, tts
from .lifecycle import held, hold, load, release, state, unload
from .runtime import NotLoaded
from .speaker import AudioChunk, Speaker, speak

# the TTS/STT core — text <-> audio, verbatim, config-driven
synthesize = tts.synthesize  # text + TTSConfig -> (sample_rate, int16 pcm)
recognize = stt.recognize  # mic audio -> text
TTSConfig = tts.TTSConfig
# opt-in helpers OVER the TTS core (the app chooses to use them): shape text for speech and
# split it into sentences; the streaming Speaker/speak live in `speaker`
clean_for_speech = tts.clean_for_speech
sentences = tts.sentences
KNOWN_TAGS = tts.KNOWN_TAGS
# backend edge — the instruction a backend appends so the model writes a spoken-shaped reply
speech_instruction = prompt.speech_instruction

# per-engine availability (a single combined flag would hide a working half)
stt_available = stt.available
tts_available = tts.available


def use(installed: Voice) -> None:
    """Listen and speak with the models the machine file names (`installed`), the
    speaking one warmed up in its default voice and style. Called once, at the start,
    before either engine is loaded."""
    stt.use(installed.listening_model)
    tts.use(
        installed.speaking_model,
        TTSConfig(voice=installed.voice, style=installed.style),
    )


__all__ = [
    "KNOWN_TAGS",
    "AudioChunk",
    "NotLoaded",
    "Speaker",
    "TTSConfig",
    "clean_for_speech",
    "held",
    "hold",
    "lifecycle",
    "load",
    "prompt",
    "recognize",
    "release",
    "runtime",
    "sentences",
    "speak",
    "speaker",
    "speech_instruction",
    "state",
    "stt",
    "stt_available",
    "synthesize",
    "tts",
    "tts_available",
    "unload",
    "use",
]
