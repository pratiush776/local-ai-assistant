import httpx

OLLAMA_URL = "http://localhost:11434/api/chat"
LOCAL_CONTEXT_WINDOW = 8192

# How each local model is driven (sampling, thinking, tool-call vs constrained JSON) lives
# in models/local.py — this module is just the Ollama transport.


def chat_message(
    messages: list[dict],
    model: str,
    *,
    tools: list[dict] | None = None,
    options: dict[str, int | float] | None = None,
    format_schema: dict | None = None,
    think: bool = False,
    timeout: float = 120,
) -> dict:
    """Return Ollama's assistant message, including any proposed tool calls.

    `think=True` turns on the model's reasoning mode — slower but more careful, for
    off-the-critical-path work like the background distiller (`timeout` is widened to
    suit). The chat/agent paths leave it False to stay fast."""
    payload = {
        "model": model,
        "messages": messages,
        "think": think,
        "stream": False,
        "options": {"num_ctx": LOCAL_CONTEXT_WINDOW, **(options or {})},
    }
    if tools is not None:
        payload["tools"] = tools
    if format_schema is not None:
        payload["format"] = format_schema
    response = httpx.post(OLLAMA_URL, json=payload, timeout=timeout)
    response.raise_for_status()
    return response.json()["message"]


def ask_without_stream(
    messages: list[dict],
    model: str,
    *,
    options: dict[str, int | float] | None = None,
    format_schema: dict | None = None,
) -> str:
    message = chat_message(
        messages, model, options=options, format_schema=format_schema
    )
    return message["content"]


def warmup(model: str) -> None:
    """Load the model into memory so the first real call doesn't pay the load latency.
    Ollama loads the model on an empty-messages request and returns immediately."""
    chat_message([], model)
