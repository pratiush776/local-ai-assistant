"""The paid model (Claude), asked only when the user says so (``/claude`` in the window,
``/escalate`` on the command line; see `surface.ask_paid_model`).

What leaves the machine is the system prompt, the conversation as the user was shown it
and the new message, to the model named in `MODEL`: no tools, no files, no memory, no
ids. Settings in the window changes `MODEL` and `SYSTEM_PROMPT`; `stream` reads both when
it is called, so a change takes effect on the next call.
"""

from collections.abc import Iterator

import anthropic

client = anthropic.Anthropic()  # reads api key from env

MODEL = "claude-haiku-5-5"
SYSTEM_PROMPT = "You are a helpful assistant whose main job is to help users ethically."
MAX_TOKENS = 1024


def stream(messages: list[dict]) -> Iterator[tuple[str, object]]:
    """Ask the paid model to answer `messages` (``{"role", "content"}`` each, oldest
    first, the new message last). Yields ``("delta", piece)`` for each piece of the
    answer as it arrives, then one ``("stats", {"input_tokens", "output_tokens"})``.
    A timeout or a dropped connection raises (`httpx.HTTPError`, `anthropic.APIError`),
    possibly after some pieces."""
    with client.messages.stream(
        model=MODEL, max_tokens=MAX_TOKENS, messages=messages, system=SYSTEM_PROMPT
    ) as answer:
        for text in answer.text_stream:
            yield "delta", text
        final = answer.get_final_message()
    yield (
        "stats",
        {
            "input_tokens": final.usage.input_tokens,
            "output_tokens": final.usage.output_tokens,
        },
    )
