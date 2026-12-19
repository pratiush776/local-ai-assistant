"""Keep the model's voice hint stable and free of speech engine controls."""

import hashlib

from assistant import voice

_PINNED_SHA256 = "d606f097b99cdd17ae26acd91ee80a998423e1c7824364bed1d060682fabcbe2"


def test_speech_instruction_is_byte_pinned():
    got = hashlib.sha256(voice.speech_instruction().encode()).hexdigest()
    assert got == _PINNED_SHA256


def test_jokes_can_finish_their_punchline_without_speech_controls():
    hint = voice.speech_instruction(joke=True)
    assert "punchline" in hint and "one short sentence" not in hint
    assert all(tag not in hint for tag in voice.KNOWN_TAGS)


def test_tools_come_first_and_expression_is_the_renderers_job():
    hint = voice.speech_instruction()
    assert hint.startswith("[Use your tools exactly as you would for a typed message.")
    assert all(tag not in hint for tag in voice.KNOWN_TAGS)
    assert "under 25 words" in hint and "full detail" in hint
