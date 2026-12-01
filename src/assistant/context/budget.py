"""The retirement sweep's summariser budget: a character-based token estimate and the
window the summariser packs a transcript against (`context/summary.py`)."""

# The window the APP packs a transcript against, in estimated tokens. It is a packing
# budget, not the model's window: how much the server allocates is the gateway's
# business (models/gateway.py, `window_for`) and is larger, so what is packed here always
# fits what is allocated there.
PACKING_WINDOW = 8192
SUMMARY_TOKEN_RESERVE = 256


def estimate_tokens(text: str) -> float:
    return len(text) / 4


def messages_to_text(messages: list) -> str:
    text = ""
    for msg in messages:
        text += msg["role"] + ": " + msg["content"] + "\n"
    return text.strip()
