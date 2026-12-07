"""The backend (text) edge: the instruction that shapes a model's answer for speech.

It lives here, beside the synthesizer whose tag set it names, so a backend never has to
know a voice exists — the adapter hands the engine whatever `extra_instructions` a turn
needs, and this is the one voice supplies. Keeping the wording and the tags together means
they move in lockstep with the synthesizer.

The tag list is a fixed literal, NOT generated from `KNOWN_TAGS`: that is a frozenset, so
iterating it orders the tags differently each process, which would change the prompt bytes
on every restart and void the model server's prompt cache. A test (`test_voice_prompt`)
keeps this literal in step with `KNOWN_TAGS` instead.
"""

from __future__ import annotations

# The exact text engine.VOICE_NOTE held before the voice module owned it (D-voice S3).
# Appended to a turn whose answer will be read aloud: speech-shaped (no markdown), no
# length cap, and nonverbal cues restricted to the synthesizer's exact tag set so the
# model can't invent prose stage-directions like "<leans in>".
_SPEECH_INSTRUCTION = (
    "Your reply will be read aloud by a voice, so write it to be spoken: plain sentences, "
    "no markdown, bullet lists, URLs or IDs. Answer at whatever length the question needs. "
    "You may add a nonverbal cue, sparingly, but ONLY by writing one of these exact tags "
    "verbatim: <laugh>, <chuckle>, <giggle>, <snicker>, <sigh>, <gasp>, <breath>, "
    "<heavy breath>, <exhales>, <phew>, <short pause>, <long pause>, <cough>, "
    "<throat-clearing>, <sneeze>, <yawn>, <sob>, <cry>, <whimper>, <groan>, <tsk>, "
    "<shout>. Never invent any other tag, and never write a described action or tone in "
    "angle brackets (for example '<leans in>' or '<voice rough but controlled>' are NOT "
    "allowed)."
)


def speech_instruction() -> str:
    """The instruction to append to a turn whose answer will be spoken aloud. Stable across
    processes (a fixed string), so a spoken turn's prompt prefix stays cacheable."""
    return _SPEECH_INSTRUCTION
