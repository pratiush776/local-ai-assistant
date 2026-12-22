"""How the built-in model is asked: the sampling of a free reply (`sampling`), and a
validated object in a fixed shape (`structured_output`)."""

import json
import logging
from collections.abc import Callable

from pydantic import ValidationError

from . import gateway, server

log = logging.getLogger(__name__)


def sampling() -> dict:
    """The sampling options of a free reply: the model's maker's own."""
    return dict(server.SAMPLING)


# The temperature of an attempt after the first. A request whose greedy roll fails
# fails the same way every time it is repeated: one chat's distillation spent its
# whole budget thinking, with thinking off, at every attempt of every sweep for three
# days; replayed sampled, three rolls in four wrote the report at once (14 Dec 2026).
RETRY_TEMPERATURE = 0.8


def shaped() -> dict:
    """The sampling options of a reply in a fixed shape: greedy, for fidelity and
    determinism, within the model's own bounds should an attempt be sampled."""
    bounds = {k: v for k, v in server.SAMPLING.items() if k in ("top_p", "top_k")}
    return {"temperature": 0, **bounds}


def structured_output[T](
    messages: list[dict],
    schema: dict,
    validate: Callable[[dict], T],
    *,
    purpose: str,
    lane: gateway.Lane = "foreground",
    num_predict: int | None = None,
    attempts: int = 1,
    timeout: float = 120,
) -> T:
    """Return a validated object matching the JSON `schema`: the server lets the model
    write nothing else. A malformed roll (one cut off, or one `validate` refuses) is
    tried again, `attempts` times in all. `validate` turns the raw dict into the
    caller's type (e.g. a pydantic `model_validate`). The first attempt runs greedy
    (`shaped`); a greedy roll repeated is the same roll, so each attempt after it
    samples (`RETRY_TEMPERATURE`). Raises the last error if no attempt produced a
    well-formed result.

    `purpose` and `lane` label the model call (see the gateway). A prompt that does not
    fit raises the gateway's `ContextOverflow` at once: retrying the same oversized
    prompt cannot help. A background call stopped for a person's call raises the
    gateway's `Preempted` at once, with no attempt spent: no part of its reply reaches
    `validate`.
    """
    last: Exception | None = None
    for attempt in range(attempts):
        options = shaped()
        if attempt:
            options["temperature"] = RETRY_TEMPERATURE
        if num_predict is not None:
            options["num_predict"] = num_predict
        try:
            content = gateway.chat(
                messages,
                purpose=purpose,
                lane=lane,
                format_schema=schema,
                options=options,
                timeout=timeout,
            ).content.strip()
            if not content:
                raise ValueError("empty structured content")
            return validate(json.loads(content))
        # json.JSONDecodeError is a ValueError
        except (ValueError, ValidationError) as exc:
            last = exc
            log.warning(
                "structured_output attempt %d/%d failed: %s", attempt + 1, attempts, exc
            )
    raise last or ValueError("structured_output produced nothing")
