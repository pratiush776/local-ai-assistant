"""The voice module's backend (text) edge: `speech_instruction()`, the nudge a backend
appends so the model writes a spoken-shaped reply. Pins the wording (the model server's
prompt cache keys on the exact bytes) and keeps its tag list in lockstep with the
synthesizer's `KNOWN_TAGS`."""

import hashlib

from assistant import voice

# The instruction is spliced into a spoken turn's prompt before the conversation, so its
# bytes must not drift between processes or releases or the prompt cache is voided. If you
# mean to change the wording, update this hash in the same commit — a surprise break here
# means the text moved without that intent.
_PINNED_SHA256 = "b6ffab733eece959baeaafdeec3f113c4c84eadc0698c21ff67e1944b3eb166f"


def test_speech_instruction_is_byte_pinned():
    got = hashlib.sha256(voice.speech_instruction().encode()).hexdigest()
    assert got == _PINNED_SHA256


def test_speech_instruction_is_stable_across_calls():
    # A fixed string, not rebuilt per call — so a spoken turn's prefix stays cacheable.
    assert voice.speech_instruction() == voice.speech_instruction()


def test_every_synth_tag_is_offered_in_the_instruction():
    # Lockstep: the model may only emit tags the synthesizer renders, so each KNOWN_TAG
    # must be named verbatim. Add a tag to KNOWN_TAGS -> add it here too (and re-pin).
    missing = [tag for tag in voice.KNOWN_TAGS if tag not in voice.speech_instruction()]
    assert missing == []


def test_instruction_shapes_for_speech():
    text = voice.speech_instruction()
    assert "read aloud" in text and "no markdown" in text
