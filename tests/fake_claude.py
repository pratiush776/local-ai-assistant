"""A stand-in for the paid model's client (`assistant.models.claude.client`): no network,
no API key. A test scripts the answers it wants and reads back the keyword arguments
each call was made with — exactly what would have left the machine.
"""

from collections import deque
from dataclasses import dataclass, field
from types import SimpleNamespace


@dataclass
class Answer:
    """One scripted answer: its pieces, the usage it reports, and, when `fails` is set,
    the exception raised after the pieces (the usage is then never reported)."""

    pieces: list[str]
    input_tokens: int = 12
    output_tokens: int = 3
    fails: Exception | None = None


@dataclass
class _Stream:
    answer: Answer
    closed: list = field(default_factory=list)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.closed.append(True)
        return False

    @property
    def text_stream(self):
        yield from self.answer.pieces
        if self.answer.fails is not None:
            raise self.answer.fails

    def get_final_message(self):
        usage = SimpleNamespace(
            input_tokens=self.answer.input_tokens,
            output_tokens=self.answer.output_tokens,
        )
        return SimpleNamespace(usage=usage)


class FakeClaude:
    """`client.messages.stream(**kwargs)` answers with the next scripted `Answer`.
    `calls` holds each call's keyword arguments; `streams` each stream handed out."""

    def __init__(self, *answers: Answer):
        self.answers = deque(answers)
        self.calls: list[dict] = []
        self.streams: list[_Stream] = []
        self.messages = SimpleNamespace(stream=self._stream)

    def script(self, *answers: Answer) -> None:
        self.answers.extend(answers)

    def _stream(self, **kwargs) -> _Stream:
        self.calls.append(kwargs)
        opened = _Stream(self.answers.popleft())
        self.streams.append(opened)
        return opened
