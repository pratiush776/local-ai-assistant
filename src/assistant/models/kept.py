"""What the chat's place at the model server has read, and the files the beginning of
every chat is kept in.

The server goes on from the exact end of what a place has read; for anything else it
reads from the start again. Every chat begins with the same text and menu, about 3,600
tokens, 15 seconds of reading. So the server writes what a place holds after that
beginning to a file, and loads it in a tenth of a second when another chat was there
last, or after a start.

`Place` knows what the place holds, as digests (`Reading`): no text is kept. Before a
request is sent (`Place.bring`):

1. it begins with what the place holds: nothing is loaded;
2. otherwise the longest of its beginnings that has a file is loaded;
3. a beginning the caller named that has no file is read by itself and kept, unless the
   place is past it already.

A beginning is the menu, the settings the text is written with, and the first messages.
Its file is named by all of that and by what the server reads with
(`server.Server.made_of`), so a file whose name fits is the right one, and there is one
file for each number of messages. `Place.only` deletes the others: what the person
erased must not stay in one.

Nothing here fails a reply. A file the server refuses is deleted; what can not be read
ahead, loaded or written is logged, and the request is sent without it.

A message's pictures come before its words, so they can be read while the words are
still being written: the place then holds a message that is not finished, and the whole
one goes on from there when it begins with the same pictures."""

import hashlib
import json
import logging
import threading
from collections.abc import Callable, Collection
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import httpx

from assistant import volatile

from . import wire

log = logging.getLogger(__name__)
log.addFilter(volatile.public_record)


def _digest(value: object) -> str:
    # in the order it is sent: the template writes the menu down in that order
    return hashlib.sha256(json.dumps(value).encode()).hexdigest()


@dataclass(frozen=True)
class Reading:
    """What a request has the model read, as digests: `shape`, the menu and the settings
    its text is written with, each message, and the pictures of each. When it is
    `unfinished`, only the pictures of the last message are read, up to their end."""

    shape: str
    messages: tuple[str, ...]
    pictures: tuple[tuple[str, ...], ...]
    unfinished: bool = False

    @classmethod
    def of(cls, body: dict) -> "Reading":
        """The reading of the request `body` (`wire.request`)."""
        return cls(
            _digest([body.get("tools"), body["chat_template_kwargs"]]),
            tuple(_digest(message) for message in body["messages"]),
            tuple(
                tuple(_digest(picture) for picture in wire.pictures(message))
                for message in body["messages"]
            ),
            wire.unfinished(body["messages"][-1]),
        )

    def begins_with(self, other: "Reading") -> bool:
        whole = len(other.messages) - other.unfinished
        if self.shape != other.shape or self.messages[:whole] != other.messages[:whole]:
            return False
        if not other.unfinished:
            return True
        begun = other.pictures[whole]
        return (
            len(self.messages) > whole and self.pictures[whole][: len(begun)] == begun
        )

    def first(self, number: int) -> "Reading":
        unfinished = self.unfinished and number >= len(self.messages)
        return Reading(
            self.shape, self.messages[:number], self.pictures[:number], unfinished
        )

    def file(self, made_of: str) -> str:
        """The name of the file it is kept in, by a server `made_of` this."""
        said = _digest([self.shape, self.messages, made_of])
        return f"{len(self.messages)}-{said[:32]}.bin"


class Line(Protocol):
    """The way to the server a call has: its own connection, stopped with the call.
    `mark` stands for a picture in what the server reads (None: not known)."""

    mark: str | None

    def ask(self, path: str, body: dict) -> dict:
        """One request and its answer."""

    def read(self, prompt: str | dict, begun: Callable[[], None]) -> wire.End:
        """Have the place read `prompt` (`wire.prompt`); `begun()` once the server is at
        it."""


@dataclass
class Brought:
    """What was done to bring the place to where a request goes on."""

    loaded: int = 0  # messages loaded from a file
    tokens: int | None = None  # what the place holds now, None when nothing said it
    read: int = 0  # tokens the server read for it
    read_ms: int = 0

    def add(self, end: wire.End) -> None:
        self.tokens = end.prompt_tokens
        self.read += max((end.prompt_tokens or 0) - (end.cached_tokens or 0), 0)
        self.read_ms += end.read_ms or 0


class Place:
    """The chat's place at the server, number `number` there. One call at a time changes
    it (the one that has the gate); any thread may ask. `run` stands for one run of the
    server, from its start to its end: what an earlier run had read is gone."""

    def __init__(self, number: int = 0) -> None:
        self.number = number
        self._lock = threading.Lock()
        self._run: object = None
        self._held: Reading | None = None  # None: nothing, or it is not known
        self._whole = False  # it was read to its end
        self._chats: frozenset[str] = frozenset()  # whose words may be in it
        self._names: frozenset[str] | None = None  # the files to keep (`only`)

    # ---------- what it holds ----------

    def held(self, run: object) -> Reading | None:
        with self._lock:
            return self._held if run is not None and run == self._run else None

    def holds(self, run: object, reading: Reading) -> bool:
        """Whether it has read `reading`, that and no more, to its end."""
        with self._lock:
            return (
                run is not None
                and run == self._run
                and self._whole
                and self._held == reading
            )

    def has_words_of(self, run: object, thread_id: str) -> bool:
        """Whether anything of the chat `thread_id` may be in it."""
        with self._lock:
            return run is not None and run == self._run and thread_id in self._chats

    def sent(self, run: object, thread_id: str | None) -> None:
        """A request of the chat `thread_id` is on its way (None: of no chat). What the
        place holds is not known until the server has begun on it."""
        with self._lock:
            before = self._chats if run == self._run else frozenset()
            self._run, self._held, self._whole = run, None, False
            self._chats = before | ({thread_id} if thread_id else frozenset())

    def begun(self, reading: Reading, thread_id: str | None) -> None:
        """The server has begun on `reading`: what the place held besides is gone."""
        with self._lock:
            self._held, self._whole = reading, False
            self._chats = frozenset({thread_id} if thread_id else ())

    def read(self) -> None:
        """What it holds was read to its end."""
        with self._lock:
            self._whole = True

    # ---------- its files ----------

    def only(self, folder: Path, names: Collection[str]) -> tuple[str, ...]:
        """Keep the files `names` in `folder` and no other: the rest are deleted when
        this returns, and one being written under another name is not kept. Returns
        those of `names` that are not there yet."""
        with self._lock:
            self._names = frozenset(names)
            theirs = {name.replace(".bin", ".part") for name in names}
            for file in folder.glob("*-*"):
                if file.name not in self._names and file.name not in theirs:
                    _delete(file)
            return tuple(name for name in names if not (folder / name).is_file())

    def _wanted(self, name: str) -> bool:
        with self._lock:
            return self._names is None or name in self._names

    def _keep(self, written: Path, file: Path) -> None:
        """The server has written `written`: it is `file` from now on, and the one
        file of its number."""
        with self._lock:
            if self._names is not None and file.name not in self._names:
                _delete(written)
                return
            try:
                written.replace(file)
            except OSError as error:
                log.warning("what the model read was not kept: %s", error)
                return
            number = file.name.partition("-")[0]
            for other in file.parent.glob(f"{number}-*"):
                if other != file:
                    _delete(other)

    # ---------- before a request ----------

    def bring(
        self,
        line: Line,
        *,
        run: object,
        body: dict,
        kept: Collection[int],
        folder: Path | None,
        made_of: str,
        stopped: Callable[[], bool],
    ) -> Brought:
        """Bring the place as far as the beginnings `kept` of the request `body` go
        (numbers of messages), by loading and by reading. Without a `folder` nothing is
        done. A call that was `stopped` raises; whatever else goes wrong is logged."""
        done = Brought()
        if folder is None or not kept or not folder.is_dir():
            return done
        whole = Reading.of(body)
        files = {
            number: folder / whole.first(number).file(made_of)
            for number in sorted(kept)
            if number <= len(whole.messages)
        }
        try:
            held = self.held(run)
            at = len(held.messages) if held and whole.begins_with(held) else 0
            if not at:
                at = self._load(line, run, whole, files, done)
            for number, file in files.items():
                if number < at or file.is_file() or not self._wanted(file.name):
                    continue
                self.read_on(line, run, body, number, None, done)
                self._save(line, file)
                at = number
        except Exception:
            if stopped():
                raise
            log.warning("the beginning of the chat was not read ahead", exc_info=True)
        return done

    def _load(
        self,
        line: Line,
        run: object,
        whole: Reading,
        files: dict[int, Path],
        done: Brought,
    ) -> int:
        """Load the longest beginning that has a file: how many messages that is."""
        for number, file in sorted(files.items(), reverse=True):
            if not file.is_file():
                continue
            self.sent(run, None)
            try:
                said = line.ask(
                    wire.slot(self.number, "restore"), {"filename": file.name}
                )
            except httpx.HTTPStatusError as refused:
                log.warning("a file of what the model read is no good: %s", refused)
                _delete(file)
                continue
            self.begun(whole.first(number), None)
            self.read()
            done.loaded, done.tokens = number, said.get("n_restored")
            return number
        return 0

    def read_on(
        self,
        line: Line,
        run: object,
        body: dict,
        number: int,
        thread_id: str | None,
        done: Brought,
    ) -> None:
        """Have the place read the first `number` messages of `body` to their end and
        write nothing. They hold words of the chat `thread_id` (None: of no chat)."""
        asked = wire.beginning(body, number)
        text = line.ask(wire.TEXT, asked)["prompt"]
        prompt = wire.prompt(text, asked["messages"], line.mark)
        reading = Reading.of(body).first(number)
        self.sent(run, thread_id)
        done.add(line.read(prompt, lambda: self.begun(reading, thread_id)))
        self.read()

    def _save(self, line: Line, file: Path) -> None:
        """Have the server write what the place holds to `file`: under another name
        first, so that half a file never has the right one."""
        written = file.with_suffix(".part")
        try:
            line.ask(wire.slot(self.number, "save"), {"filename": written.name})
        except httpx.HTTPStatusError as refused:
            log.warning("what the model read was not kept: %s", refused)
            _delete(written)
            return
        except BaseException:
            _delete(written)
            raise
        self._keep(written, file)


def _delete(file: Path) -> None:
    try:
        file.unlink(missing_ok=True)
    except OSError as error:
        log.error("a file of what the model read could not be deleted: %s", error)
