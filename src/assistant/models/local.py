"""Per-local-model behavior profiles: how each Ollama-served model is driven, in one place.

qwen3.5 and Spark-X2.6 are both served by Ollama (`ollama.py` is the transport), but they
return reliable STRUCTURE differently and want different sampling. A profile owns those
quirks so callers — the distiller, the write-decision, the agent loop, the answerer — never
special-case a model: switching qwen<->spark is a one-line model-name change and everything
else follows from the profile.
"""

import json
import logging
from collections.abc import Callable
from dataclasses import dataclass, field

from pydantic import ValidationError

from .ollama import LOCAL_CONTEXT_WINDOW, chat_message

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

# The one place the primary local model is named. Chat, the agent loop, the router, the
# distiller and ingestion all initialise from this, so a model flip is a one-line change
# (they stay independently overridable — the GUI sets primary/router/escalate separately).
DEFAULT_LOCAL_MODEL = "maternion/spark-x2.6:4b"


def profile_for(model: str) -> LocalModel:
    low = model.lower()
    return next((p for p in PROFILES if p.match in low), DEFAULT)


def sampling_for(model: str) -> dict:
    """The model's recommended free-generation sampling — for chat, the agent loop and the
    answerer. Empty for qwen (use the server default); Spark's card-recommended values."""
    return dict(profile_for(model).sampling)


def gen_options(model: str) -> dict:
    """Ollama `options` for a free-generation call (chat + the agent loop): the local
    context window plus the model's recommended sampling. The one place these are
    assembled, so a model swap or a sampling change lands in every free-gen path."""
    return {"num_ctx": LOCAL_CONTEXT_WINDOW, **sampling_for(model)}


# Free-generation tasks whose answer benefits from deliberation. A multi-step 'reason'
# turn (arithmetic, date math, scheduling logic) thinks; chat, fact, the agent loop and
# clarify stay fast. Verified live on Spark: it converges on short reason input and streams
# a clean answer (thinking fills the hidden channel, not the content) — it only fails to
# converge on a long single-shot transcript, which is why the distiller stays thinking-off.
# The agent loop is deliberately excluded: per-step thinking there (tool-call emission under
# thinking) is unverified, a separate extension.
THINKING_TASKS = frozenset({"reason"})


def think_for(model: str, *, task: str = "chat") -> bool:
    """Whether a free-generation call runs in thinking (deliberation) mode — the single
    seam the thinking knob plugs into. The reason route deliberates; everything else stays
    fast. Widen by adding to THINKING_TASKS (or keying on `model`); no call site changes,
    because each already passes its `task`."""
    return task in THINKING_TASKS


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
    num_predict: int | None = None,
    num_ctx: int | None = None,
    attempts: int = 1,
    timeout: float = 120,
) -> T:
    """Return a validated object matching `schema` from a local model, the way THAT model
    does it reliably — qwen via a tool call (thinking on), Spark via constrained JSON
    (thinking off) — retrying on a malformed roll. `validate` turns the raw arguments dict
    into the caller's type (e.g. a pydantic `model_validate`). Runs greedy (temp 0) for
    fidelity and determinism under the forced shape. Raises the last error if no attempt
    produced a well-formed result.
    """
    prof = profile_for(model)
    options: dict = {
        "temperature": 0,
        **{k: v for k, v in prof.sampling.items() if k in ("top_p", "top_k")},
    }
    if num_predict is not None:
        options["num_predict"] = num_predict
    if num_ctx is not None:
        options["num_ctx"] = num_ctx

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
                message = chat_message(
                    messages,
                    model,
                    tools=[tool],
                    think=prof.extraction_think,
                    options=options,
                    timeout=timeout,
                )
                raw = _first_tool_args(message, tool_name)
            else:  # the schema-constrained object arrives as message content
                message = chat_message(
                    messages,
                    model,
                    format_schema=schema,
                    think=prof.extraction_think,
                    options=options,
                    timeout=timeout,
                )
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
