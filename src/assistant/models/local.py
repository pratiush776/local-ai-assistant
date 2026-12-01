"""Per-local-model behavior profiles: how each Ollama-served model is driven, in one place.

qwen3.5 and Spark-X2.6 are both reached through the model gateway (`gateway.py` is the one
door to the model server), but they return reliable STRUCTURE differently and want different
sampling. A profile owns those quirks so callers never special-case a model: switching
qwen<->spark is a one-line model-name change and everything else follows from the profile.

Who calls it: the turn loop (`agent/engine.py`), the hand-written loop the background jobs
run (`agent/loop.py`) and the memory eval take a model's free-generation sampling
(`sampling_for`); the conversation distiller and the memory write-decision ask for a
validated object (`structured_output`); the distiller and ingestion's titling and dating
start from `DEFAULT_LOCAL_MODEL`.

The gateway owns what must be the same for every caller (the window, keep-alive, never
trimming); the profile owns what differs per model (sampling, thinking during extraction,
how structure comes back).
"""

import json
import logging
from collections.abc import Callable
from dataclasses import dataclass, field

from pydantic import ValidationError

from . import gateway

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class LocalModel:
    """How one local-model family is driven. Matched by a substring of its Ollama tag."""

    match: str  # substring identifying the family (e.g. "qwen", "spark")
    structured_via: str  # "tool_call" | "json": how it reliably returns a schema
    extraction_think: bool  # thinking during the one-shot structured extraction pass
    sampling: dict = field(default_factory=dict)  # recommended free-generation sampling


# qwen3.5 reports structure via a TOOL CALL with thinking ON — its careful reasoning is what
# grounds the takeaways — and runs greedy by default (empty sampling = the server default).
# Its MLX build can't do constrained JSON, so the tool-call path is also the only option.
QWEN = LocalModel("qwen", structured_via="tool_call", extraction_think=True)

# Spark-X2.6's reasoning never converges on a long single-shot input (thinking fills any
# budget and never emits) and its tool-call emission is unreliable there, so it reports
# structure via CONSTRAINED JSON with thinking OFF. Its card recommends temp 1.0 / top_p 0.95
# / top_k 0 for free generation (greedy makes it loop).
SPARK = LocalModel(
    "spark",
    structured_via="json",
    extraction_think=False,
    sampling={"temperature": 1.0, "top_p": 0.95, "top_k": 0},
)

PROFILES = (SPARK, QWEN)
DEFAULT = QWEN  # profile fallback for an unrecognised model tag

# The default local model, named once in the gateway. The distiller and ingestion
# initialise from this fixed default; "which model answers" is a live setting instead —
# gateway.primary_model(), read at each call.
DEFAULT_LOCAL_MODEL = gateway.DEFAULT_MODEL


def profile_for(model: str) -> LocalModel:
    low = model.lower()
    return next((p for p in PROFILES if p.match in low), DEFAULT)


def sampling_for(model: str) -> dict:
    """The model's recommended free-generation sampling — for the turn loop, the
    hand-written loop and the memory eval's answers. Empty for qwen (use the server
    default); Spark's card-recommended values. These are the whole of a free-generation
    call's sampling: the window is added by the gateway, the same for every caller."""
    return dict(profile_for(model).sampling)


def _first_tool_args(message: dict, tool_name: str) -> dict:
    """Arguments of the first well-formed `tool_name` call, tolerating a stray extra call
    some local models append. Raises ValueError when none is present."""
    for call in message.get("tool_calls") or []:
        fn = call.get("function", {})
        if fn.get("name") == tool_name and isinstance(fn.get("arguments"), dict):
            return fn["arguments"]
    raise ValueError(f"no well-formed {tool_name} tool call")


def structured_output[T](
    model: str,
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
    """Return a validated object matching `schema` from a local model, the way THAT model
    does it reliably — qwen via a tool call (thinking on), Spark via constrained JSON
    (thinking off) — retrying on a malformed roll. `validate` turns the raw arguments dict
    into the caller's type (e.g. a pydantic `model_validate`). Runs greedy (temp 0) for
    fidelity and determinism under the forced shape. Raises the last error if no attempt
    produced a well-formed result.

    `purpose` and `lane` label the model call (see the gateway). The window is the
    gateway's, the same for every caller. A prompt that does not fit raises the gateway's
    `ContextOverflow` at once: retrying the same oversized prompt cannot help.
    """
    prof = profile_for(model)
    options: dict = {
        "temperature": 0,
        **{k: v for k, v in prof.sampling.items() if k in ("top_p", "top_k")},
    }
    if num_predict is not None:
        options["num_predict"] = num_predict

    last: Exception | None = None
    for attempt in range(attempts):
        try:
            if prof.structured_via == "tool_call":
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
                    model=model,
                    purpose=purpose,
                    lane=lane,
                    tools=[tool],
                    think=prof.extraction_think,
                    options=options,
                    timeout=timeout,
                ).message
                raw = _first_tool_args(message, tool_name)
            else:  # the schema-constrained object arrives as message content
                message = gateway.chat(
                    messages,
                    model=model,
                    purpose=purpose,
                    lane=lane,
                    format_schema=schema,
                    think=prof.extraction_think,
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
                model,
                exc,
            )
    raise last or ValueError("structured_output produced nothing")
