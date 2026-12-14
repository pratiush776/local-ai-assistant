"""How a local model is driven, from what is known of it (`gateway.model_facts`, the
chat models looked up by the model's exact name): its free-generation sampling, and how
it returns a fixed shape. Callers never special-case a model: a model's facts are data,
in the code's table and this Mac's machine file (`assistant.machine`).

Who calls it: the turn loop (`agent/engine.py`) and the memory eval take a model's
free-generation sampling (`sampling_for`); the conversation distiller and the memory
write-decision ask for a validated object (`structured_output`).

The gateway owns what must be the same for every caller (the window, keep-alive, never
trimming); a model's facts say what differs per model.
"""

import json
import logging
from collections.abc import Callable

from pydantic import ValidationError

from . import gateway

log = logging.getLogger(__name__)


def sampling_for(model: str) -> dict:
    """The model's free-generation sampling, for the turn loop and the memory eval's
    answers: its `sampling` fact, empty for a model that has none (the server's own).
    These are the whole of a free-generation call's sampling: the window is added by
    the gateway, the same for every caller."""
    return dict(gateway.model_facts(model).sampling)


def _first_tool_args(message: dict, tool_name: str) -> dict:
    """Arguments of the first well-formed `tool_name` call, tolerating a stray extra call
    some local models append. Raises ValueError when none is present."""
    for call in message.get("tool_calls") or []:
        fn = call.get("function", {})
        if fn.get("name") == tool_name and isinstance(fn.get("arguments"), dict):
            return fn["arguments"]
    raise ValueError(f"no well-formed {tool_name} tool call")


# The temperature of an attempt after the first. A request whose greedy roll fails
# fails the same way every time it is repeated: one chat's distillation spent its
# whole budget thinking, with thinking off, at every attempt of every sweep for three
# days; replayed sampled, three rolls in four wrote the report at once (14 Dec 2026).
RETRY_TEMPERATURE = 0.8


def structured_output[T](
    model: str | None,
    messages: list[dict],
    schema: dict,
    validate: Callable[[dict], T],
    *,
    tool_name: str,
    description: str,
    purpose: str,
    lane: gateway.Lane = "foreground",
    num_predict: int | None = None,
    attempts: int = 1,
    timeout: float = 120,
) -> T:
    """Return a validated object matching `schema` from a local model, the way its facts
    say it does it reliably (`structured`: a tool call or constrained JSON, thinking as
    `structured_think` says), retrying on a malformed roll. Each attempt asks `model`,
    else the model chosen in Settings as of that attempt. `validate` turns the raw
    arguments dict into the caller's type (e.g. a pydantic `model_validate`). The first
    attempt runs greedy (temp 0) for fidelity and determinism under the forced shape; a
    greedy roll repeated is the same roll, so each attempt after it samples
    (`RETRY_TEMPERATURE`). Raises the last error if no attempt produced a well-formed
    result.

    `purpose` and `lane` label the model call (see the gateway). The window is the
    gateway's, the same for every caller. A prompt that does not fit raises the gateway's
    `ContextOverflow` at once: retrying the same oversized prompt cannot help. A
    background call stopped for a person's call raises the gateway's `Preempted` at
    once, with no attempt spent: no part of its reply reaches `validate`.
    """
    last: Exception | None = None
    for attempt in range(attempts):
        asked = model or gateway.primary_model()
        facts = gateway.model_facts(asked)
        options: dict = {
            "temperature": 0 if attempt == 0 else RETRY_TEMPERATURE,
            **{k: v for k, v in facts.sampling.items() if k in ("top_p", "top_k")},
        }
        if num_predict is not None:
            options["num_predict"] = num_predict
        try:
            if facts.structured == "tool_call":
                # A meaningful description matters: with a useless one, qwen returns the
                # fields as bare strings instead of objects and validation fails.
                tool = {
                    "type": "function",
                    "function": {
                        "name": tool_name,
                        "description": description,
                        "parameters": schema,
                    },
                }
                message = gateway.chat(
                    messages,
                    model=asked,
                    purpose=purpose,
                    lane=lane,
                    tools=[tool],
                    think=facts.structured_think,
                    options=options,
                    timeout=timeout,
                ).message
                raw = _first_tool_args(message, tool_name)
            else:  # the schema-constrained object arrives as message content
                message = gateway.chat(
                    messages,
                    model=asked,
                    purpose=purpose,
                    lane=lane,
                    format_schema=schema,
                    think=facts.structured_think,
                    options=options,
                    timeout=timeout,
                ).message
                content = (message.get("content") or "").strip()
                if not content:
                    raise ValueError("empty structured content")
                raw = json.loads(content)
            return validate(raw)
        except (
            ValueError,
            ValidationError,
        ) as exc:  # json.JSONDecodeError is a ValueError
            last = exc
            log.warning(
                "structured_output attempt %d/%d failed for %s: %s",
                attempt + 1,
                attempts,
                asked,
                exc,
            )
    raise last or ValueError("structured_output produced nothing")
