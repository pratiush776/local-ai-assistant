"""A scripted model server for tests, behind `httpx.MockTransport`: no network, no model.

The `model_server` fixture (conftest.py) installs one as the gateway's transport. A test
scripts the replies it wants and then reads back what the gateway put on the wire: the
headers, the body as it was sent (`Seen.body`), and the same request in the shapes the
rest of Splash speaks (`Seen.json`), which is what nearly every test asks about.

It reads as the engine does: each of its places holds a text, and a request goes on from
there only when it begins with all of it. Otherwise it goes on from the last bookmark
the two share, and with none is read from its first character (`Read`). The rule of the
bookmarks is in tests/test_bookmarks.py; here every text is a short one, and a character
is a token. A picture is a part of that text. In the text of a request it answers with
(`wire.TEXT`), a mark of its own stands for each, another one every time; in what a
place is sent to read (`wire.READ`), `MARK` does. Given a folder, it also keeps what a
place holds in files there and loads them; a test that wants the gateway to ask for that
says so (`keeping` in conftest.py), and the others see none of it.
"""

import json
import os
import re
import secrets
import threading
from collections import deque
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

import httpx

from assistant.models import server, wire

MARK = f"<__media_{'5' * 32}__>"  # stands for a picture, as `server.Server.mark` says

# What the body of a request says besides the sampling options.
_NOT_OPTIONS = {
    "messages",
    "stream",
    "stream_options",
    "id_slot",
    "chat_template_kwargs",
    "max_tokens",
    "tools",
    "response_format",
}


@dataclass
class Seen:
    """One request the gateway sent."""

    method: str
    url: str
    path: str
    headers: httpx.Headers
    body: dict | None

    @cached_property
    def json(self) -> dict | None:
        """The request as a caller of the gateway wrote it: `messages`, `think`,
        `options`, and `tools` and `format` when it had them. Of a reading, the request
        whose text it is."""
        if self.path not in (wire.CHAT, wire.READ):
            return self.body
        if self.path == wire.READ:
            body = _asked(read_text(self.body["prompt"]))
            options = {"num_predict": self.body["n_predict"]}
        else:
            body = self.body
            options = {k: v for k, v in body.items() if k not in _NOT_OPTIONS}
            if "max_tokens" in body:
                options["num_predict"] = body["max_tokens"]
        template = body["chat_template_kwargs"]
        asked = {
            "messages": _plain(body["messages"]),
            "think": template.get("reasoning_effort", template["enable_thinking"]),
            "options": options,
        }
        if "tools" in body:
            asked["tools"] = body["tools"]
        if "response_format" in body:
            asked["format"] = body["response_format"]["json_schema"]["schema"]
        return asked

    @property
    def purpose(self) -> str | None:
        return self.headers.get("x-assistant-purpose")

    @property
    def lane(self) -> str | None:
        return self.headers.get("x-assistant-lane")

    @property
    def turn(self) -> str | None:
        return self.headers.get("x-assistant-turn")


def text_of(body: dict) -> str:
    """The text a request is read as here: a line for the menu and the settings, and one
    for each message (`written`). So the text of its first messages is the beginning of
    it."""
    top = [body.get("tools"), body["chat_template_kwargs"]]
    return json.dumps(top) + "\n" + "".join(map(written, body["messages"]))


def written(message: dict) -> str:
    """A message in the text of a request: JSON, with its words as they are."""
    words = message.get("content")
    if not isinstance(words, str):
        return json.dumps(message) + "\n"
    around = json.dumps({**message, "content": "\x00"})
    return around.replace('"\\u0000"', f"\x02{words}\x03") + "\n"


def _marked(body: dict) -> dict:
    """The request `body` with a new mark in the place of each picture."""
    marked = json.loads(json.dumps(body))
    for message in marked["messages"]:
        for part in message["content"] if type(message["content"]) is list else ():
            if part["type"] == "image_url":
                kind, _, _ = part["image_url"]["url"].partition("base64,")
                mark = f"<__media_{secrets.token_urlsafe(24).replace('-', 'x')}__>"
                part["image_url"]["url"] = f"{kind}base64,{mark}"
    return marked


def read_text(prompt: str | dict) -> str:
    """The text a place is sent to read, with its pictures in their places."""
    if isinstance(prompt, str):
        assert "<__media_" not in prompt
        return prompt
    text, pictures = prompt["prompt_string"], prompt["multimodal_data"]
    assert text.count(MARK) == len(pictures) == text.count("<__media_")
    for picture in pictures:
        text = text.replace(MARK, picture, 1)
    return text


def _asked(text: str) -> dict:
    """The request whose text this is. It may end inside a message: with a picture, or
    with its words so far."""
    if text.count("\x02") > text.count("\x03"):
        text += "\x03}"
    elif not text.endswith("\n"):
        text += '"}}]}'
    text = re.sub(
        "\x02(.*?)\x03", lambda words: json.dumps(words[1]), text, flags=re.DOTALL
    )
    (tools, template), *messages = map(json.loads, text.splitlines())
    asked = {"messages": messages, "chat_template_kwargs": template}
    return asked if tools is None else {**asked, "tools": tools}


@dataclass
class Read:
    """What a place read for one request: how many characters were new to it, of all."""

    purpose: str | None
    place: int
    new: int
    whole: int


def _plain(sent: list[dict]) -> list[dict]:
    """The messages `wire.request` wrote, in Splash's own shape again."""
    messages, names = [], {}
    for message in sent:
        message = dict(message)
        if calls := message.get("tool_calls"):
            names = {call["id"]: call["function"]["name"] for call in calls}
            message["tool_calls"] = [
                {
                    "function": {
                        "name": call["function"]["name"],
                        "arguments": json.loads(call["function"]["arguments"]),
                    }
                }
                for call in calls
            ]
        if call_id := message.pop("tool_call_id", None):
            message["tool_name"] = names[call_id]
        if isinstance(message["content"], list):
            parts = message["content"]
            message["content"] = "".join(p["text"] for p in parts if "text" in p)
            message["images"] = [
                part["image_url"]["url"].partition("base64,")[2]
                for part in parts
                if "image_url" in part
            ]
        messages.append(message)
    return messages


_WRITTEN = re.compile(
    r"^\[(?:(?:[A-Z][a-z]+, [A-Z][a-z]+ \d+, \d{4}, )?\d+:\d\d [AP]M, )?"
    r"(?:typed|spoken)\](?:\n|\Z)",
    re.MULTILINE,
)


def untimed(messages: list[dict]) -> list[dict]:
    """`messages` with each message of the person's as they wrote it: without the line
    in front that says when, and whether they spoke or typed. For a test that asks
    about something else; the line has its own (tests/test_top.py)."""
    return [
        {**m, "content": _WRITTEN.sub("", m["content"], count=1)}
        if m["role"] == "user"
        else m
        for m in messages
    ]


def _event(said: dict) -> bytes:
    return b"data: " + json.dumps(said).encode() + b"\n\n"


def _choice(delta: dict, finish_reason: str | None = None) -> bytes:
    return _event(
        {"choices": [{"index": 0, "delta": delta, "finish_reason": finish_reason}]}
    )


def piece(content: str = "", *, thinking: str = "") -> bytes:
    """One mid-reply chunk, as the server streams it."""
    delta = {"content": content}
    if thinking:
        delta["reasoning_content"] = thinking
    return _choice(delta)


def calling(calls: list[dict]) -> bytes:
    """Tool calls as the server streams them: the name first, then the arguments in
    pieces."""
    sent = b""
    for index, call in enumerate(calls):
        function = call["function"]
        written = json.dumps(function["arguments"], ensure_ascii=False)
        opening = {"name": function["name"], "arguments": written[:1]}
        sent += _choice(
            {
                "tool_calls": [
                    {
                        "index": index,
                        "id": f"call-{index}",
                        "type": "function",
                        "function": opening,
                    }
                ]
            }
        ) + _choice(
            {"tool_calls": [{"index": index, "function": {"arguments": written[1:]}}]}
        )
    return sent


def naming(name: str, *arguments: str) -> bytes:
    """The start of a tool call, or all of it: its name with the first of `arguments`,
    then each other piece of their JSON text by itself."""
    function = {"name": name, "arguments": arguments[0] if arguments else ""}
    opening = {"index": 0, "id": "call-0", "type": "function", "function": function}
    return _choice({"tool_calls": [opening]}) + more(*arguments[1:])


def more(*arguments: str) -> bytes:
    """The next pieces of the arguments of the call that is being written."""
    return b"".join(
        _choice({"tool_calls": [{"index": 0, "function": {"arguments": piece}}]})
        for piece in arguments
    )


def final(
    *,
    done_reason: str = "stop",
    tool_calls: list | None = None,
    prompt_tokens: int = 10,
    cached_tokens: int = 0,
    output_tokens: int = 5,
    read_ms: int = 20,
    write_ms: int = 30,
) -> bytes:
    """The end of a reply: its tool calls, the stop reason and the server's own
    counters."""
    stopped = "tool_calls" if tool_calls and done_reason == "stop" else done_reason
    return (
        calling(tool_calls or [])
        + _choice({}, stopped)
        + _event(
            {
                "choices": [],
                "usage": {
                    "prompt_tokens": prompt_tokens,
                    "completion_tokens": output_tokens,
                    "total_tokens": prompt_tokens + output_tokens,
                },
                "timings": {
                    "cache_n": cached_tokens,
                    "prompt_n": prompt_tokens - cached_tokens,
                    "prompt_ms": read_ms,
                    "predicted_n": output_tokens,
                    "predicted_ms": write_ms,
                },
            }
        )
        + b"data: [DONE]\n\n"
    )


def read_to_end(new: int = 0, whole: int = 10) -> bytes:
    """The end of a reading without a reply."""
    return _event(
        {
            "content": "",
            "stop": True,
            "tokens_evaluated": whole,
            "tokens_predicted": 0,
            "timings": {"cache_n": whole - new, "prompt_n": new, "prompt_ms": 20},
        }
    )


def reply(content: str = "", *, pieces: list[str] | None = None, **end) -> bytes:
    """A whole streamed reply: `content` as one chunk (or `pieces` as several), then its
    end built from `end` (see `final`)."""
    parts = pieces if pieces is not None else ([content] if content else [])
    return b"".join(piece(p) for p in parts) + final(**end)


def tool_call(name: str, arguments: dict) -> dict:
    return {"function": {"name": name, "arguments": arguments}}


def overflow(prompt_tokens: int, window: int) -> httpx.Response:
    """The server's refusal of a prompt that does not fit, verbatim from llama.cpp
    b13597."""
    return httpx.Response(
        400,
        json={
            "error": {
                "code": 400,
                "message": f"request ({prompt_tokens} tokens) exceeds the available "
                f"context size ({window} tokens), try increasing it",
                "type": "exceed_context_size_error",
                "n_prompt_tokens": prompt_tokens,
                "n_ctx": window,
            }
        },
    )


class Stalled(httpx.SyncByteStream):
    """A reply body that sends `before`, then goes quiet — a model silently reading a
    long prompt, or paused mid-answer. It stays quiet until the client closes the
    connection (`closed` is then set: the real server would stop generating) or the test
    calls `finish()`, which sends `after` and ends the reply normally."""

    def __init__(self, before: bytes = b"", after: bytes = b"") -> None:
        self.before = before
        self.after = after
        self.stalled = threading.Event()  # the body has gone quiet
        self.closed = threading.Event()  # the client closed the connection
        self._wake = threading.Event()
        self._finish = False

    def __iter__(self):
        if self.before:
            yield self.before
        self.stalled.set()
        self._wake.wait(20)
        if self._finish and not self.closed.is_set():
            yield self.after

    def finish(self) -> None:
        self._finish = True
        self._wake.set()

    def close(self) -> None:
        self.closed.set()
        self._wake.set()


class FakeModelServer:
    """Answers the gateway's requests from a script and remembers each one, and what each
    of its places had to read (`reads`). With a `folder` it keeps files of that."""

    def __init__(self, folder: Path | None = None) -> None:
        self.folder = folder
        self.requests: list[Seen] = []
        self.reads: list[Read] = []
        self.refuses: set[str] = set()  # "save", "restore": answered with an error
        self._held: dict[int, str] = {0: "", 1: ""}
        self._marks: dict[int, list[int]] = {0: [], 1: []}
        self._wrote: set[int] = set()  # places that hold a reply after that text
        self._script: deque = deque()
        self._readings: deque = deque()
        self._lock = threading.Lock()

    def script(self, *responses) -> None:
        """Queue the answers to the next generation requests, in order. Each is reply
        bytes (see `reply`), an `httpx.Response`, a `Stalled` body, an exception to
        raise, or a callable taking the `Seen` request and returning one of those."""
        with self._lock:
            self._script.extend(responses)

    def script_reading(self, *responses) -> None:
        """The same for the next readings without a reply (`wire.READ`). One that is not
        scripted is read to its end; one that stalls has read half of what is new."""
        with self._lock:
            self._readings.extend(responses)

    @property
    def chats(self) -> list[Seen]:
        """The generation requests and the readings (not the starts, the embeddings, or
        what has to do with files)."""
        return [r for r in self.requests if r.path in (wire.CHAT, wire.READ)]

    @property
    def replies(self) -> list[Seen]:
        """The generation requests alone."""
        return [r for r in self.requests if r.path == wire.CHAT]

    @property
    def files(self) -> list[tuple[str, str]]:
        """What was asked about files, in order: ("save" or "restore", the file)."""
        return [
            (r.url.partition("action=")[2], r.body["filename"])
            for r in self.requests
            if r.path.startswith("/slots/") and "filename" in r.body
        ]

    def holds(self, place: int = 0) -> str:
        """The text the place holds."""
        return self._held[place]

    def _read(self, seen: Seen, place: int, text: str, *, half: bool) -> Read:
        """The place reads `text` (`half`: is stopped half-way through what is new)."""
        held = self._held[place]
        same = len(os.path.commonprefix([held, text]))
        known = len(held) if same == len(held) else 0
        if known and place in self._wrote:
            reply = re.match("[^\x02]*(\x02.*?\x03)?[^\n]*\n", text[known:], re.DOTALL)
            if reply and '"role": "assistant"' in reply[0]:
                known += len(reply[0])  # it wrote that itself
        if not known:
            known = max((at for at in self._marks[place] if at <= same), default=0)
        new = len(text) - known
        marks = [at for at in self._marks[place] if at <= min(known, same)]
        person = text.rfind('{"role": "user"')
        if seen.path == wire.CHAT and person > known:
            marks += [known, person]
        else:
            marks += [known]
        end = [] if half else [len(text) - 4]
        self._marks[place] = [at for at in [*marks, *end] if at][-server.BOOKMARKS :]
        self._held[place] = text[: known + new // 2] if half else text
        self._wrote.discard(place)
        read = Read(seen.purpose, place, new, len(text))
        self.reads.append(read)
        return read

    def _slot(self, seen: Seen, place: int) -> httpx.Response:
        action = seen.url.partition("action=")[2]
        refused = httpx.Response(400, json={"error": f"unable to {action} the slot"})
        if self.folder is None:
            return httpx.Response(501, json={"error": "no folder for this"})
        if action == "erase":
            self._wrote.discard(place)
            self._held[place], self._marks[place] = "", []
            return httpx.Response(200, json={"n_erased": 1})
        file = self.folder / seen.body["filename"]
        if action == "save":
            if "save" in self.refuses or not self.folder.is_dir():
                return refused
            file.write_text(self._held[place])
            return httpx.Response(200, json={"n_saved": len(self._held[place])})
        self._wrote.discard(place)
        # as the engine's: a refused load leaves nothing
        self._held[place], self._marks[place] = "", []
        if "restore" in self.refuses or not file.is_file():
            return refused
        text = file.read_text()
        if not text.endswith("\n"):
            return refused
        self._held[place] = text
        return httpx.Response(200, json={"n_restored": len(text)})

    def handle(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        seen = Seen(
            request.method, str(request.url), request.url.path, request.headers, body
        )
        with self._lock:
            self.requests.append(seen)
            is_chat = seen.path == wire.CHAT
            is_reading = seen.path == wire.READ
            scripted = self._script.popleft() if is_chat and self._script else None
            if is_reading and self._readings:
                scripted = self._readings.popleft()
            if seen.path.startswith("/slots/"):
                return self._slot(seen, int(seen.path.rpartition("/")[2]))
            if is_reading:
                half = scripted is not None
                text = read_text(body["prompt"])
                read = self._read(seen, body["id_slot"], text, half=half)
            if is_chat:
                self._read(seen, body["id_slot"], text_of(body), half=False)
                self._wrote.add(body["id_slot"])
        if seen.path == wire.TEXT:
            assert body["add_generation_prompt"] is False
            return httpx.Response(200, json={"prompt": text_of(_marked(body))})
        if seen.path == wire.TOKENS:
            return httpx.Response(200, json={"tokens": [1] * len(body["content"])})
        if seen.path == wire.HEALTH:
            return httpx.Response(200, json={"status": "ok"})
        if seen.path == wire.EMBEDDINGS:
            return httpx.Response(
                200,
                json={
                    "data": [
                        {"index": n, "embedding": [0.0, 1.0, 0.0]}
                        for n in range(len(body["input"]))
                    ],
                    "usage": {"prompt_tokens": 3 * len(body["input"])},
                },
            )
        assert is_chat or is_reading, f"no such path on the model server: {seen.path}"
        answer = scripted
        if answer is None:
            answer = reply("ok") if is_chat else read_to_end(read.new, read.whole)
        if callable(answer) and not isinstance(answer, Stalled):
            answer = answer(seen)
        if isinstance(answer, BaseException):
            raise answer
        if isinstance(answer, httpx.Response):
            return answer
        if isinstance(answer, Stalled):
            return httpx.Response(200, stream=answer)
        return httpx.Response(200, content=answer)
