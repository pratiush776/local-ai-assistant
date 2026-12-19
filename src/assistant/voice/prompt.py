"""Voice turn delivery, added after the current user's words.

Keep the tool instruction first. The same assistant answers typed and spoken
requests. Vocal cues belong to the renderer and never enter model history.
"""

_SPEECH_INSTRUCTION = (
    "[Use your tools exactly as you would for a typed message. "
    "Voice conversation: answer directly in one short sentence, under 25 words. "
    "Then stop and let me respond. No preamble, markdown or stage directions. "
    "For multi-part or detailed requests, give the full detail and format requested.]"
)


def speech_instruction(*, joke: bool = False) -> str:
    """Voice style is independent of the speaker or its expression settings."""
    if joke:
        # The ordinary one-sentence default can strand the setup on its own.
        return (
            "[Use your tools exactly as you would for a typed message. "
            "Tell the complete joke, including the punchline. Speak naturally, "
            "without a preamble, stage directions or invented sources.]"
        )
    return _SPEECH_INSTRUCTION
