"""The model server's language: `request` writes a generation call down as the body
`llama-server` takes, and `read` turns the reply it streams back into `Chunk`s and, at
its end, the `End` that says how it went. The rest is for reading without a reply:
`beginning` asks for the text of a request's first messages, `reading` has a place read
it, `read_to_end` follows that, and `slot` keeps, loads or erases what a place has
read. Only the gateway and `kept.py` call them; everything else in Splash speaks the
gateway's plain shapes."""

import json
import logging
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from typing import Literal

import httpx

log = logging.getLogger(__name__)

CHAT = "/v1/chat/completions"
EMBEDDINGS = "/v1/embeddings"
HEALTH = "/health"
TEXT = "/apply-template"  # a request's text as the model reads it
READ = "/completion"  # that text, read by a place


class ModelServerError(httpx.HTTPError):
    """The server failed in a way that is not an HTTP status: an error in the middle of
    a stream, or a stream that ended before its reply was finished. An
    `httpx.HTTPError`, so the app's existing "the model didn't respond" paths handle
    it."""


@dataclass(frozen=True)
class Chunk:
    """One piece of a streamed reply. `content` is visible text. A tool call is written
    over several seconds: `calling` names its tool as soon as the model has,
    `arguments` is the next piece of its arguments, a JSON text, and the whole call
    comes in `tool_calls` at the end of the reply."""

    content: str = ""
    thinking: str = ""
    tool_calls: list[dict] | None = None
    calling: str = ""
    arguments: str = ""


@dataclass(frozen=True)
class End:
    """How a reply ended, with the server's own counts."""

    stop_reason: str  # "stop", or "length": the reply was cut off
    prompt_tokens: int | None  # the whole prompt
    cached_tokens: int | None  # ...of which the server still knew from an earlier call
    output_tokens: int | None
    read_ms: int | None
    write_ms: int | None


def request(
    messages: list[dict],
    *,
    tools: list[dict] | None,
    think: bool | str,
    options: dict,
    schema: dict | None,
    place: int,
) -> dict:
    """The body of a streamed generation request. `place` is the server's conversation
    it belongs to. `think` may name an effort the model knows."""
    template: dict = {"enable_thinking": bool(think)}
    if isinstance(think, str):
        template["reasoning_effort"] = think
    options = dict(options)
    body = {
        "messages": _messages(messages),
        "stream": True,
        "stream_options": {"include_usage": True},
        "id_slot": place,
        "chat_template_kwargs": template,
    }
    if "num_predict" in options:
        body["max_tokens"] = options.pop("num_predict")
    body.update(options)  # the server names the sampling options as we do
    if tools:
        body["tools"] = tools
    if schema is not None:
        body["response_format"] = {
            "type": "json_schema",
            "json_schema": {"name": "answer", "schema": schema},
        }
    return body


def _messages(messages: list[dict]) -> list[dict]:
    """The conversation in the server's shape: a tool call's arguments as JSON text, and
    each result tied to its call by an id. A result has no id of its own in Splash: the
    first after a reply answers the reply's first call, and so on."""
    written: list[dict] = []
    open_calls: list[str] = []
    for number, message in enumerate(messages):
        message = dict(message)
        if calls := message.get("tool_calls"):
            open_calls = [f"{number}.{n}" for n in range(len(calls))]
            message["tool_calls"] = [
                {
                    "id": call_id,
                    "type": "function",
                    "function": {
                        "name": call["function"]["name"],
                        "arguments": json.dumps(
                            call["function"].get("arguments") or {}, ensure_ascii=False
                        ),
                    },
                }
                for call_id, call in zip(open_calls, calls, strict=True)
            ]
        elif message["role"] == "tool":
            message.pop("tool_name", None)
            if open_calls:
                message["tool_call_id"] = open_calls.pop(0)
        if images := message.pop("images", None):
            message["content"] = [
                {"type": "text", "text": message["content"]},
                *(
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:image/png;base64,{image}"},
                    }
                    for image in images
                ),
            ]
        written.append(message)
    return written


def beginning(body: dict, number: int) -> dict:
    """The body that asks for the text of the first `number` messages of the request
    `body`, with its menu, ending where the next message begins."""
    return {
        "messages": body["messages"][:number],
        **({"tools": body["tools"]} if "tools" in body else {}),
        "chat_template_kwargs": body["chat_template_kwargs"],
        "add_generation_prompt": False,
    }


def reading(text: str, place: int) -> dict:
    """The body that has `place` read `text` and write nothing. Streamed: the server
    then answers when it begins, and a caller that leaves stops it."""
    return {
        "prompt": text,
        "n_predict": 0,
        "cache_prompt": True,
        "id_slot": place,
        "stream": True,
    }


def slot(place: int, action: Literal["save", "restore", "erase"]) -> str:
    """The path that writes what `place` has read to a file, loads it, or has the place
    forget it."""
    return f"/slots/{place}?action={action}"


def read_to_end(lines: Iterable[str]) -> End:
    """The end of a `reading`, from the server's stream `lines`. Raises
    `ModelServerError`, also when the stream stops early."""
    for event in _events(lines):
        if event.get("stop"):
            timings = event.get("timings") or {}
            return End(
                stop_reason="stop",
                prompt_tokens=event.get("tokens_evaluated"),
                cached_tokens=timings.get("cache_n"),
                output_tokens=0,
                read_ms=_rounded(timings.get("prompt_ms")),
                write_ms=0,
            )
    raise ModelServerError("the model server stopped before it had read everything")


def _events(lines: Iterable[str]) -> Iterator[dict]:
    """The events of a stream, up to its end. Raises `ModelServerError` for one that
    says the server failed."""
    for line in lines:
        if not line.startswith("data:"):  # between two events, or a sign of life
            continue
        said = line.removeprefix("data:").strip()
        if said == "[DONE]":
            yield {"done": True}
            return
        try:
            event = json.loads(said)
        except ValueError as exc:
            raise ModelServerError(
                "the model server sent a line that is not JSON"
            ) from exc
        if "error" in event:
            raise ModelServerError(
                f"the model server failed mid-reply: {str(event['error'])[:300]}"
            )
        yield event


def read(lines: Iterable[str]) -> Iterator[Chunk | End]:
    """The reply in the server's stream `lines`, piece by piece, then its `End`. A line
    that adds nothing to be shown is an empty `Chunk`, so the caller can look at the
    clock. A stream that stops early yields no `End`. Raises `ModelServerError`."""
    calls: dict[int, dict] = {}  # the tool calls so far, by their place in the reply
    stop, usage, timings = "stop", {}, {}
    for event in _events(lines):
        if event.get("done"):
            if whole := [call for call in map(_call, calls.values()) if call]:
                yield Chunk(tool_calls=whole)
            yield End(
                stop_reason="length" if stop == "length" else "stop",
                prompt_tokens=usage.get("prompt_tokens"),
                cached_tokens=timings.get("cache_n"),
                output_tokens=usage.get("completion_tokens"),
                read_ms=_rounded(timings.get("prompt_ms")),
                write_ms=_rounded(timings.get("predicted_ms")),
            )
            return
        usage = event.get("usage") or usage
        timings = event.get("timings") or timings
        for choice in event.get("choices") or []:
            stop = choice.get("finish_reason") or stop
            delta = choice.get("delta") or {}
            calling = arguments = ""
            for part in delta.get("tool_calls") or []:
                call = calls.setdefault(part["index"], {"name": "", "arguments": ""})
                function = part.get("function") or {}
                calling = calling or function.get("name") or ""
                arguments += function.get("arguments") or ""
                for key in call:
                    call[key] += function.get(key) or ""
            yield Chunk(
                content=delta.get("content") or "",
                thinking=delta.get("reasoning_content") or "",
                calling=calling,
                arguments=arguments,
            )


def _call(written: dict) -> dict | None:
    """One tool call in Splash's shape; None when the reply was cut off inside it."""
    try:
        arguments = json.loads(written["arguments"] or "{}")
    except ValueError:
        log.warning("a call of %s was cut off and is dropped", written["name"])
        return None
    return {"function": {"name": written["name"], "arguments": arguments}}


def _rounded(ms: float | None) -> int | None:
    return None if ms is None else round(ms)
