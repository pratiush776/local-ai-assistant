"""Keep the model's voice hint stable and free of speech engine controls."""

import hashlib

from assistant import voice

_PINNED_SHA256 = "77278882b664311047351519abcf00858c3d89bee5985c7d97908f73faef6c6e"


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
    assert "under 25 words" not in hint and "full detail" in hint
    assert "simple replies brief" in hint
    assert "Only explain when asked" in hint


def test_an_emotional_reply_is_not_a_new_explanation():
    from assistant.api.narration import social_reaction

    for words in [
        "Haha, you got me!",
        "That’s funny!",
        "I got the job!",
        "I’m so relieved!",
    ]:
        assert social_reaction(words)
    for words in [
        "Haha, can you summarize my mail?",
        "I got the job! Help me reply.",
        "I’m relieved you can explain it.",
    ]:
        assert not social_reaction(words)
    assert "one short" in voice.speech_instruction(reaction=True)
