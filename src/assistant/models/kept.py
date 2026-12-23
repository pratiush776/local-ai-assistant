"""What the places at the model server have read, and the files the beginning of every
chat is kept in.

The server goes on from the exact end of what a place has read, or from a bookmark it
set on the way; for anything else it reads from the start again. Every chat begins with
the same text and menu, about 3,600 tokens, 15 seconds of reading. So the server writes
what a place holds after that beginning to a file, and loads it in a tenth of a second
when another chat was there last, or after a start.

`Place` knows what the place holds and what its bookmarks are at, as digests
(`Reading`): no text is kept. Before a request is sent (`Place.bring`):

1. the longest of these that it begins with is where the server goes on;
2. a beginning of it that reaches further and has a file is loaded instead;
3. a beginning the caller named that has no file is read by itself and kept, unless the
   place is past it already.

A beginning is the menu, the settings the text is written with, and the first messages.
Its file is named by all of that and by what the server reads with
(`server.Server.made_of`), so a file whose name fits is the right one, and there is one
file for each number of messages. `Place.only` deletes the others: what the person
erased must not stay in one.

The first message alone holds nothing of a person or a chat (`agent.top`). Its file is
also kept in a folder that every profile on this Mac shares, so a new one, or one that
was reset, does not begin with those 15 seconds.

A job in the side place can keep what its requests always begin with the same way: its
instructions, which would be read again after every other job there. The notes
(`agent.notes`) come four seconds sooner for it, and a chat's name holds up the person's
next words for two seconds at most. Such a file holds nothing of a person either. Its
name begins with the job's own, so what becomes of the chat's files does not touch it.

Nothing here fails a reply. A file the server refuses is deleted; what can not be read
ahead, loaded or written is logged, and the request is sent without it.

A message can be read while it is still being written or spoken: its pictures, which
come before its words, or its words so far. The place then holds a message that is not
finished, and the whole one goes on from there when it begins the same.

The bookmarks (llama.cpp b13597, `server-context.cpp`). With every request the server
sets one where it goes on, or, when more than `server.BATCH` tokens are new, one that
far before the end instead; one where the last message of the person starts, when it
writes a reply and that lies in the new part; and one 4 tokens before the end. It keeps
the newest `server.BOOKMARKS`. Going back to one deletes those after it. `Place` counts
every one that may have been set, and knows what it is at only when that is certain: so
it may take one for gone that is there, and never the other way, which would cost the
person the reading of the whole chat, up to half a minute."""

import hashlib
import json
import logging
import os
import re
import threading
from collections.abc import Callable, Collection
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Literal, Protocol

import httpx

from assistant import volatile

from . import server, wire

log = logging.getLogger(__name__)
log.addFilter(volatile.public_record)


# What a token is at most: a word, a number or a run of signs, with the space before it.
_PIECE = re.compile(r" ?\w+| ?[^\w\s]+[\r\n]*|\s+")
_BEFORE_END = 4  # how many tokens before the end of a request its bookmark is
_SHARED = 1  # how many messages hold nothing of a person
# How many files of them stay in the shared folder: with Gmail connected the menu is
# another one. Each is 290 MB, but the same file as a profile's own takes no more room.
_SHARED_FILES = 2


def _digest(value: object) -> str:
    # in the order it is sent: the template writes the menu down in that order
    return hashlib.sha256(json.dumps(value).encode()).hexdigest()


@dataclass(frozen=True)
class Reading:
    """What a request has the model read, as digests: `shape`, the menu and the settings
    its text is written with, each message, and the pictures of each. When it is
    `unfinished`, only the beginning of the last message is read: its pictures, or its
    words so far, of which `said` is the length and the digest, and `near` those of the
    part before the bookmark at its end."""

    shape: str
    messages: tuple[str, ...]
    pictures: tuple[tuple[str, ...], ...]
    unfinished: bool = False
    said: tuple[int, str] | None = None
    near: tuple[int, str] | None = None
    # A reply is asked for: after the last message it holds the beginning of one.
    asks: bool = field(default=False, compare=False)
    # The messages themselves, for as long as their request is being made. A `Place`
    # keeps none (`digests`).
    sent: tuple[dict, ...] = field(default=(), compare=False, repr=False)

    @classmethod
    def of(cls, body: dict, *, asks: bool = False) -> "Reading":
        """The reading of the request `body` (`wire.request`), which `asks` for a reply
        or has the messages read alone."""
        last = body["messages"][-1]
        unfinished = wire.unfinished(last)
        words = wire.words(last) if unfinished else ""
        near = "".join(_PIECE.findall(words)[:-_BEFORE_END])
        return cls(
            _digest([body.get("tools"), body["chat_template_kwargs"]]),
            tuple(_digest(message) for message in body["messages"]),
            tuple(
                tuple(_digest(picture) for picture in wire.pictures(message))
                for message in body["messages"]
            ),
            unfinished,
            (len(words), _digest(words)) if words else None,
            (len(near), _digest(near)) if words else None,
            asks,
            tuple(body["messages"]),
        )

    @property
    def whole(self) -> int:
        """How many messages of it are whole."""
        return len(self.messages) - self.unfinished

    def begins_with(self, other: "Reading") -> bool:
        """Whether the text of `other` is the beginning of this one's. When `other` ends
        inside a message or with the beginning of a reply, that is known only while this
        one's request is being made (`sent`)."""
        whole = other.whole
        if self.shape != other.shape or self.messages[:whole] != other.messages[:whole]:
            return False
        if other.asks:
            return self.role(whole) == "assistant" or (
                self.asks and len(self.messages) == whole
            )
        if not other.unfinished:
            return True
        if len(self.messages) <= whole:
            return False
        if other.said is None:
            begun = other.pictures[whole]
            return self.pictures[whole][: len(begun)] == begun
        return self._says(whole, other.said)

    def _says(self, number: int, begun: tuple[int, str]) -> bool:
        """Whether the words of the message `number` begin with those of this length and
        digest."""
        length, digest = begun
        words = wire.words(self.sent[number]) if number < len(self.sent) else ""
        return len(words) >= length and _digest(words[:length]) == digest

    def nears(self, other: "Reading") -> bool:
        """Whether this one may begin with `other` up to the bookmark at its end, 4 tokens
        before it, though not with all of it: the last word was another one."""
        whole = other.whole
        return (
            other.near is not None
            and self.shape == other.shape
            and self.messages[:whole] == other.messages[:whole]
            and self._says(whole, other.near)
        )

    def role(self, number: int) -> str | None:
        """Whose the message `number` is, None when there is none."""
        return self.sent[number]["role"] if number < len(self.sent) else None

    def first(self, number: int) -> "Reading":
        if number >= len(self.messages):
            return self
        return Reading(
            self.shape,
            self.messages[:number],
            self.pictures[:number],
            sent=self.sent[:number],
        )

    def digests(self) -> "Reading":
        """It without the messages themselves."""
        return replace(self, sent=())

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
        self.read += end.new or 0
        self.read_ms += end.read_ms or 0


@dataclass(frozen=True)
class _Set:
    """The bookmarks the server sets with one request, None where it is not certain what
    one is at: where it goes on (`went`), where the person's last message starts
    (`start`, empty when none is set there), and its end. `short`: it is certain that no
    more than `server.BATCH` tokens are new."""

    went: Reading | None
    start: tuple[Reading | None, ...]
    end: Reading | None
    short: bool

    def all(self, short: bool) -> tuple[Reading | None, ...]:
        if short:
            return (self.went, *self.start, self.end)
        # One in the middle of the new part, which may be older than `start` or not:
        # counted as the newer one, `start` is never thought to be there for too long.
        return (*self.start, None, self.end)


class Place:
    """A place at the server, number `number` there. One call at a time changes it (the
    one that has the gate); any thread may ask. `run` stands for one run of the server,
    from its start to its end: what an earlier run had read is gone."""

    def __init__(self, number: int = 0) -> None:
        self.number = number
        self._lock = threading.Lock()
        self._run: object = None
        self._held: Reading | None = None  # None: nothing, or it is not known
        self._whole = False  # it was read to its end
        # What the server wrote after it: a reply, whole or a part of one.
        self._reply: Literal["", "part", "whole"] = ""
        # The server's bookmarks, the oldest first: each a beginning of what it holds,
        # None for one that may be there, or that it is not certain what it is at.
        self._marks: tuple[Reading | None, ...] = ()
        self._set: _Set | None = None  # the newest of them, set by the last request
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

    def reaches(self, run: object, reading: Reading) -> int:
        """How many messages of `reading` the server does not read again: it goes on from
        what the place holds, or from a bookmark."""
        with self._lock:
            if run is None or run != self._run:
                return 0
            return max(
                (
                    known.whole
                    for known in (*self._marks, self._held)
                    if known is not None and reading.begins_with(known)
                ),
                default=0,
            )

    def sent(self, run: object, reading: Reading, thread_id: str | None) -> None:
        """The request of `reading`, which holds words of the chat `thread_id` (None: of
        no chat), is on its way. What the place holds is not known until the server has
        begun on it. The bookmarks it may set are counted."""
        with self._lock:
            before = self._chats
            if run != self._run:
                before, self._held, self._marks = frozenset(), None, ()
            stay, self._set = self._goes_on(reading)
            self._mark(stay, short=False, known=False)
            self._run, self._held, self._whole, self._reply = run, None, False, ""
            self._chats = before | ({thread_id} if thread_id else frozenset())

    def begun(self, reading: Reading, thread_id: str | None) -> None:
        """The server has begun on `reading`: what the place held besides is gone."""
        with self._lock:
            self._held, self._whole = reading.digests(), False
            self._chats = frozenset({thread_id} if thread_id else ())

    def read(self, new: int | None = None) -> None:
        """What it holds was read to its end, `new` tokens of it with the last request
        (None: not known)."""
        with self._lock:
            self._whole = True
            if self._held is not None and self._held.asks and not self._reply:
                self._reply = "part"
            if self._set is not None:
                short = self._set.short if new is None else new <= server.BATCH
                stay = self._marks[: -len(self._set.all(short))]
                self._mark(stay, short=short, known=True)

    def replied(self) -> None:
        """The reply after what it holds is whole, as the chat goes on with it."""
        with self._lock:
            self._reply = "whole"

    def emptied(self) -> None:
        """The server was told to forget what the place held."""
        self._loaded(self._run, None)

    def _loaded(self, run: object, reading: Reading | None) -> None:
        """A file was loaded, and the place holds `reading`; None: one is about to be,
        and nothing is known."""
        with self._lock:
            if run != self._run:
                self._chats = frozenset()
            self._run, self._marks, self._set, self._reply = run, (), None, ""
            self._held = None if reading is None else reading.digests()
            self._whole = reading is not None
            if reading is not None:
                self._chats = frozenset()

    # ---------- its bookmarks (under `_lock`) ----------

    def _mark(
        self, stay: tuple[Reading | None, ...], *, short: bool, known: bool
    ) -> None:
        """The bookmarks that `stay`, then those of the last request, or as many that
        are not `known`."""
        new = self._set.all(short)
        self._marks = (*stay, *(new if known else (None,) * len(new)))[
            -server.BOOKMARKS :
        ]

    def _goes_on(self, asked: Reading) -> tuple[tuple[Reading | None, ...], _Set]:
        """The bookmarks that stay when the server goes on with the request `asked`, and
        those it sets."""
        marks, held = self._marks, self._held
        # From the end of what it holds, with the reply after that.
        on = held is not None and asked.begins_with(held)
        if on and self._reply:
            on = asked.role(len(held.messages)) == "assistant"
        found = None
        if on:
            stay, found = marks, held
            went: Reading | None = held
            if self._reply == "whole":
                went = found = asked.first(len(held.messages) + 1)
            elif self._reply or not self._whole:
                went = None  # inside what it was reading, or inside the reply
            certain = self._whole or not held.asks
        else:
            at = next(
                (
                    n
                    for n in reversed(range(len(marks)))
                    if marks[n] is not None and asked.begins_with(marks[n])
                ),
                -1,
            )
            stay, after = marks[: at + 1], marks[at + 1 :]
            found = marks[at] if at >= 0 else None
            # Those after it are deleted, but for one that the request may reach all the
            # same.
            left = [known for known in after if known is None or asked.nears(known)]
            stay += (None,) * len(left)
            certain = found is not None and not left
            went = found if certain else None
        end = None if asked.unfinished and asked.said is None else asked.digests()
        return stay, _Set(
            None if went is None else went.digests(),
            self._start(asked, found, certain, on) if asked.asks else (),
            end,
            found is not None and _size(asked, found.whole) <= server.BATCH,
        )

    def _start(
        self, asked: Reading, found: Reading | None, certain: bool, on: bool
    ) -> tuple[Reading | None, ...]:
        """The bookmark where the last message of the person starts in `asked`, when the
        server goes on from `found`: the tools' results count as such a message, since a
        model's text may write them as one."""
        at = len(asked.messages) - 1
        while at >= 0 and asked.role(at) not in ("user", "tool"):
            at -= 1
        while at > 0 and asked.role(at) == asked.role(at - 1) == "tool":
            at -= 1
        if at < 0:
            return ()
        if found is not None and at < len(found.messages):
            # The server goes on after it, unless that was not read to its end.
            return (None,) if on and not self._whole else ()
        if found is None or not certain or asked.role(at) == "tool":
            return (None,)
        return (asked.first(at).digests(),)

    # ---------- its files ----------

    def only(self, folder: Path, names: Collection[str]) -> tuple[str, ...]:
        """Keep the files `names` in `folder` and no other of a chat's beginning: the
        rest are deleted when this returns, and one being written under another name is
        not kept. Returns those of `names` that are not there yet."""
        with self._lock:
            self._names = frozenset(names)
            theirs = {name.replace(".bin", ".part") for name in names}
            for file in folder.glob("[0-9]*-*"):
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
            same = file.name.rpartition("-")[0]
            for other in file.parent.glob(f"{same}-*"):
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
        shared: Path | None = None,
        job: str = "",
    ) -> Brought:
        """Bring the place as far as the beginnings `kept` of the request `body` go
        (numbers of messages), by loading and by reading. Without a `folder` nothing is
        done; `shared` is the folder of the files that are every profile's, and `job`
        what the names of the files of a job in the side place begin with. A call that
        was `stopped` raises; whatever else goes wrong is logged."""
        done = Brought()
        if folder is None or not kept or not folder.is_dir():
            return done
        whole = Reading.of(body)
        files = {
            number: folder / f"{job}{whole.first(number).file(made_of)}"
            for number in sorted(kept)
            if number <= len(whole.messages)
        }
        everyones = files.get(_SHARED) if shared is not None else None
        try:
            if everyones is not None and self._wanted(everyones.name):
                _link(shared / everyones.name, everyones)
            at = self.reaches(run, whole)
            # A beginning alone is not gone back to: the server can not go on from the
            # very end of a request.
            alone = len(whole.messages) if self.held(run) != whole else None
            further = {n: file for n, file in files.items() if n > at or n == alone}
            for refused in self._load(line, run, whole, further, done):
                if refused == everyones:
                    _delete(shared / refused.name)
            at = self.reaches(run, whole)
            for number, file in files.items():
                if number < at or file.is_file() or not self._wanted(file.name):
                    continue
                self.read_on(line, run, body, number, None, done)
                self._save(line, file)
                if file == everyones:
                    _share(file, shared)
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
    ) -> list[Path]:
        """Load the longest beginning that has a file. Returns the files the server
        refused, which are deleted."""
        refused = []
        for number, file in sorted(files.items(), reverse=True):
            if not file.is_file():
                continue
            self._loaded(run, None)
            try:
                said = line.ask(
                    wire.slot(self.number, "restore"), {"filename": file.name}
                )
            except httpx.HTTPStatusError as error:
                log.warning("a file of what the model read is no good: %s", error)
                _delete(file)
                refused.append(file)
                continue
            self._loaded(run, whole.first(number))
            done.loaded, done.tokens = number, said.get("n_restored")
            break
        return refused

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
        prompt = wire.prompt(text, body["messages"][:number], line.mark)
        reading = Reading.of(body).first(number)
        self.sent(run, reading, thread_id)
        end = line.read(prompt, lambda: self.begun(reading, thread_id))
        self.read(end.new)
        done.add(end)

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


def _size(asked: Reading, whole: int) -> int:
    """More than the tokens of the messages of `asked` after the first `whole`: a token
    is a character at least, and what stands around a message is longer here. A picture
    counts as very long."""
    return sum(len(json.dumps(message)) for message in asked.sent[whole:])


def _link(there: Path, file: Path) -> None:
    """Have `file` be the file `there` as well, when that is there and `file` is not."""
    try:
        os.link(there, file)
        os.utime(file)  # used now: `_share` keeps the newest
    except OSError:
        pass  # none was read yet, or it is on another disk: it is read then


def _share(file: Path, shared: Path) -> None:
    """Keep `file` in the folder `shared` as well, and no more there than the newest."""
    try:
        os.link(file, shared / file.name)
        files = sorted(shared.glob(f"{_SHARED}-*.bin"), key=lambda f: f.stat().st_mtime)
    except OSError as error:
        log.info("what the model read is not shared: %s", error)
        return
    for old in files[:-_SHARED_FILES]:
        _delete(old)


def _delete(file: Path) -> None:
    try:
        file.unlink(missing_ok=True)
    except OSError as error:
        log.error("a file of what the model read could not be deleted: %s", error)
