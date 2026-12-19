"""Keep the model's voice hint stable and free of speech engine controls."""

import hashlib

from assistant import voice

_PINNED_SHA256 = "b08bf3fbee7b3b0f43e9c3f653d192c1f58204acb5f5f59cdc34f9bf1f1d1e42"


def test_speech_instruction_is_byte_pinned():
    got = hashlib.sha256(voice.speech_instruction().encode()).hexdigest()
    assert got == _PINNED_SHA256


def test_tools_come_first_and_expression_is_the_renderers_job():
    hint = voice.speech_instruction()
    assert hint.startswith("[Use your tools exactly as you would for a typed message.")
    assert all(tag not in hint for tag in voice.KNOWN_TAGS)
    assert "usually a sentence or two" in hint and "full detail" in hint
