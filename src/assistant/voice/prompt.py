"""Voice turn delivery, added after the current user's words.

Keep the tool instruction first. The same assistant answers typed and spoken
requests. Vocal cues belong to the renderer and never enter model history.
"""

_SPEECH_INSTRUCTION = (
    "[Use your tools exactly as you would for a typed message. "
    "Respond to what I just said in natural spoken language. Keep simple replies brief. "
    "Stay on my current topic. Only explain when asked. "
    "For multi-part or detailed requests, give the full detail and format requested. "
    "Otherwise skip preambles, markdown and stage directions.]"
)


def speech_instruction(*, joke: bool = False, reaction: bool = False) -> str:
    """Voice style is independent of the speaker or its expression settings."""
    if reaction:
        return (
            "[This is a social moment. Respond only to my latest words in one short, "
            "natural sentence. No advice, examples, or return to the previous topic.]"
        )
    if joke:
        # A short answer should still include both the setup and the payoff.
        return (
            "[Use your tools exactly as you would for a typed message. "
            "Tell the complete joke, including the punchline. Speak naturally, "
            "without a preamble, stage directions or invented sources.]"
        )
    return _SPEECH_INSTRUCTION
