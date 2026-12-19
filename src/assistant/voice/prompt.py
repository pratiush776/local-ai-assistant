"""Voice turn delivery, added after the current user's words.

Keep the tool instruction first. The same assistant answers typed and spoken
requests. Vocal cues belong to the renderer and never enter model history.
"""

_SPEECH_INSTRUCTION = (
    "[Use your tools exactly as you would for a typed message. "
    "Speak naturally, usually a sentence or two. "
    "Lead with the answer in about six words. Skip preambles. "
    "Give the full detail or format requested. Avoid markdown and stage directions.]"
)


def speech_instruction() -> str:
    """The same short hint for each voice turn, independent of the speaker."""
    return _SPEECH_INSTRUCTION
