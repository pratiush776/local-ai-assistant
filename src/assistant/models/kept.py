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
file for each number of messages. `Files.only` deletes the others: what the person
erased must not stay in one.

The first message alone holds nothing of a person or a chat (`agent.top`). Its file is
also kept in a folder that every profile on this Mac shares, so a new one, or one that
was reset, does not begin with those 15 seconds.

A job in the side place can keep what its requests always begin with the same way: its
instructions, which would be read again after every other job there. The notes
(`agent.notes`) come four seconds sooner for it, and a chat's name holds up the person's
next words for two seconds at most. Such a file holds nothing of a person either, and is
shared the same way. Its name begins with the job's own, so what becomes of the chat's
files does not touch it.

While the server reads it hears nothing. So a job of Splash's own has a long text read
in parts (`PART`): somebody who speaks up meanwhile waits for one of them, not for all.

Nothing here fails a reply. A file the server refuses is deleted; what can not be read
ahead, loaded or written is logged, and the request is sent without it.

A message can be read while it is still being written or spoken: its pictures, which
come before its words, or its words so far. The place then holds a message that is not
finished, and the whole one goes on from there when it begins the same.

The bookmarks (llama.cpp b13597, `server-context.cpp`). With every request the server
sets one where it goes on, or, when more than `server.BATCH` tokens are new, one that
far before the end instead; one where the last message of the person starts, when it
writes a reply and that lies in the new part; and one 4 tokens before the end. It keeps
the newest `server.BOOKMARKS`. Going back to one deletes those after it. It does not say
which ones it has, and a request that is stopped (the person speaks on, or stops the
answer) may have come to any of these points or to none. So `Place` follows every way
that may have gone (`_Way`), and takes a bookmark for there when it is in all of them. It
never takes one for there that is gone, which would cost the person the reading of the
whole chat, up to half a minute."""

import hashlib
import json
import logging
import os
import re
import threading
from collections.abc import Callable, Collection, Iterable, Iterator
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
# How many characters are read at a time for a job nobody waits for: about 500 tokens,
# under 4 seconds. All of `server.BATCH` takes 8.
PART = 2000
_MOST_WAYS = 1000  # with more of them (`_Way`), nothing is taken for known
_SHARED = 1  # how many messages hold nothing of a person
# How many files of them stay in the shared folder: with Gmail connected the menu is
# another one. Each is 290 MB, but the same file as a profile's own takes no more room.
# A job has one text, so one file.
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

    def cuts(self, other: "Reading") -> bool:
        """Whether a word or sign of this one, which begins with the text of `other`, may
        go on across the end of that: the model reads it as another one then."""
        if other.said is None:
            return False
        words, end = wire.words(self.sent[other.whole]), other.said[0]
        if end >= len(words):
            return False
        before, after = words[end - 1], words[end]
        if before.isspace():
            return after.isspace() or before not in "\r\n"
        if before.isalnum():
            return after.isalnum()
        return not (after.isalnum() or after == " ")

    def shares(self, other: "Reading", number: int) -> bool:
        """Whether it has the first `number` messages of `other`, and one after them."""
        return (
            self.shape == other.shape
            and self.messages[:number] == other.messages[:number]
            and len(self.messages) > number
        )

    def last_from_person(self) -> int | None:
        """The number of the message the server takes for the person's last one, None when
        there is none: the first of the tools' results, when it ends with some."""
        at = len(self.messages) - 1
        while at >= 0 and self.role(at) not in ("user", "tool"):
            at -= 1
        while at > 0 and self.role(at) == self.role(at - 1) == "tool":
            at -= 1
        return at if at >= 0 else None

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
class _At:
    """A point in what the server has read, told by the request that brought it there:
    the `end` of `text`; `near` it, 4 tokens before; the `last` token of it, where the
    server ended a reply it wrote itself; somewhere `inside` it, after its first `since`
    messages; or behind it, at the end of the `reply` to it or in the `middle` of one.
    `asks`: behind `text` the beginning of a reply was read, and counts as its end.
    `maybe`: whether the server set a bookmark here can not be told."""

    text: Reading
    where: Literal["end", "near", "last", "inside", "reply", "middle"]
    since: int = 0
    asks: bool = False
    maybe: bool = False

    @classmethod
    def of(cls, text: Reading, where, since: int = 0) -> "_At":
        return cls(text.digests(), where, since, text.asks)

    @property
    def there(self) -> "_At":
        """The same point, there for certain."""
        return replace(self, maybe=False)

    @property
    def reads(self) -> int:
        """How many messages are read when the server is here, but for a few tokens."""
        return self.since if self.where == "inside" else self.text.whole

    @property
    def between(self) -> tuple[int, int]:
        """How many messages end before this point, at least and at most."""
        whole = self.text.whole
        open_ended = self.text.unfinished or self.asks
        if self.where == "inside":
            return self.since, max(self.since, whole - (not open_ended))
        if self.where in ("near", "last") and not open_ended:
            return whole - 1, whole - 1
        return whole, whole

    @property
    def border(self) -> bool:
        """Whether a message ends exactly here."""
        return self.where == "end" and not self.text.unfinished and not self.asks

    def begins(self, asked: Reading) -> bool | None:
        """Whether the request `asked` has the same text up to here, and the point is
        there. None: that can not be told."""
        if self.maybe:
            return None if self.there.begins(asked) is not False else False
        text = self.text
        if self.where in ("reply", "middle"):
            wrote = asked.role(text.whole) == "assistant" and asked.begins_with(text)
            return wrote if self.where == "reply" or not wrote else None
        if asked.begins_with(text):
            return None if self.where == "end" and asked.cuts(text) else True
        if self.where == "end":
            return False
        if self.where == "near" and text.unfinished:
            return None if asked.nears(text) else False
        return None if asked.shares(text, self.between[0]) else False

    def goes_on(self, asked: Reading) -> bool | None:
        """Whether the server can go on from here with the request `asked`: it has the
        same text up to here, and more."""
        ends = asked == self.text and (self.asks or not asked.asks)
        return False if self.where == "end" and ends else self.begins(asked)

    def named(self, asked: Reading) -> "_At":
        """The same point, told by the request `asked` that goes on from it, which knows
        the reply that was written."""
        if self.where not in ("reply", "middle"):
            return self
        whole = self.text.whole
        where = "last" if self.where == "reply" else "inside"
        said = replace(asked.first(whole + 1), asks=False)
        return _At.of(said, where, since=0 if where == "last" else whole)


@dataclass(frozen=True)
class _Way:
    """One way the place may stand: where what it holds ends (None: that is not known),
    and the server's bookmarks, the oldest first. The server may have older ones too."""

    held: _At | None = None
    marks: tuple[_At, ...] = ()

    def reaches(self, asked: Reading) -> int:
        """How many messages of `asked` are not read again."""
        known = (at for at in (*self.marks, self.held) if at and at.begins(asked))
        return max((at.reads for at in known), default=0)

    def goes_on(self, asked: Reading) -> Iterator[tuple[_At | None, tuple[_At, ...]]]:
        """Where the server may go on with the request `asked`, and the bookmarks that
        stay then."""
        points = [(m, (*self.marks[:n], m.there)) for n, m in enumerate(self.marks)]
        if self.held is not None:
            points.append((self.held, self.marks))
        for at, stay in reversed(points):
            can = at.goes_on(asked)
            if can is not False:
                yield at.there.named(asked), stay
            if can:
                return
        yield None, ()


@dataclass(frozen=True)
class _Road:
    """How the server may read a request from where it goes on to the end: the points at
    which it can be stopped, the first being where it goes on (None: not known), each
    with whether it sets a bookmark there (None: maybe); and how many tokens are new then,
    at least and at most (None: any number)."""

    points: tuple[tuple[_At | None, bool | None], ...]
    least: int
    most: int | None


def _roads(asked: Reading, went: _At | None) -> Iterator[_Road]:
    """The roads from `went` through `asked`."""
    low, high = went.between if went else (0, len(asked.messages))
    border = went is not None and went.border
    size = _size(asked, low) if went and low else None
    # Far more than there can be: a road that is this long was not the one.
    most = None if size is None else 2 * size + 100
    whole = replace(asked, asks=False)
    if asked.unfinished and asked.said is None:
        near = _At.of(whole, "inside", asked.whole)  # by its last picture
    else:
        near = _At.of(asked, "near")

    starts: list[_At | None] = [None]
    number = asked.last_from_person() if asked.asks else None
    if number is not None and (number > low or (border and number == low)):
        starts = [_At.of(asked.first(number), "end")]
        # Not new, when it lies before the point; and a model's text may not write a
        # tool's result as a message of the person's.
        if number <= high - border or asked.role(number) == "tool":
            starts.append(None)

    for start in starts:
        between = [start] if start and start != went else []
        if any(asked.pictures[low:]):
            # The server stops at each picture, and sets no bookmark where it reads one.
            # Behind the last one there are more than those 4 tokens, once words follow.
            inside = _At.of(whole, "inside", low)
            sure = [start, near if asked.asks or not asked.pictures[-1] else None]
            stops = (went, inside, *between, inside, near)
            yield _Road(tuple((at, at in sure or None) for at in stops), 0, None)
            continue
        if not between and asked.whole <= high + (not border):
            yield _Road(((went, True),), 0, _BEFORE_END)
        points = tuple((at, True) for at in (went, *between, near))
        yield _Road(points, _BEFORE_END + 1, _least(most, server.BATCH))
        if size is None or size > server.BATCH:
            for road in _long(asked, whole, low, went, start, near):
                yield _Road(road, server.BATCH + 1, most)


def _long(
    asked: Reading,
    whole: Reading,
    low: int,
    went: _At | None,
    start: _At | None,
    near: _At,
) -> Iterator[tuple[tuple[_At | None, bool], ...]]:
    """The points of a road of more than `server.BATCH` new tokens. The bookmark that far
    before the end may come before the person's message starts, or after."""
    if start is None or start == went:
        inside = _At.of(whole, "inside", low)
        yield (went, start is not None), (inside, False), (inside, True), (near, True)
        return
    before = _At.of(asked.first(start.text.whole), "inside", low)
    after = _At.of(whole, "inside", start.text.whole)
    yield (
        (went, False),
        (before, False),
        (start, True),
        (after, False),
        (after, True),
        (near, True),
    )
    yield (went, False), (before, False), (before, True), (start, True), (near, True)


def _least(one: int | None, other: int) -> int:
    return other if one is None else min(one, other)


def _with(marks: tuple[_At, ...], at: _At) -> tuple[_At, ...]:
    """The bookmarks `marks` and one more, as the server sets it: when it has as many as
    it keeps, the oldest goes; then one at the same place."""
    if len(marks) == server.BOOKMARKS:
        marks = marks[1:]
    if marks[-1:] == (at,):
        marks = marks[:-1]
    elif at.where != "inside" and not at.maybe:
        marks = tuple(mark for mark in marks if mark.there != at)
    return (*marks, at)


def _after(
    ways: Iterable[_Way], asked: Reading
) -> tuple[frozenset[_Way], frozenset[tuple[_Way, int, int | None]]]:
    """How a place that stood in one of these `ways` may stand once the server has begun
    on the request `asked`, wherever it is stopped; and how when it has read it to its
    end, each with how many tokens were new then (`_Road`)."""
    begun, done = set(), set()
    end = _At.of(asked, "middle" if asked.asks else "end")
    for went, stay in {on for way in ways for on in way.goes_on(asked)}:
        for road in _roads(asked, went):
            marks = stay
            ends = (*(at for at, _ in road.points[1:]), end)
            for (at, sets), held in zip(road.points, ends):
                if at is not None and sets is not False:
                    marks = _with(marks, replace(at, maybe=sets is None))
                begun.add(_Way(held, marks))
            done.add((_Way(end, marks), road.least, road.most))
    return frozenset(begun), frozenset(done)


class Files:
    """Which files of what a chat begins with are to be there. Every place writes them,
    and none writes one back that was let go meanwhile."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._names: frozenset[str] | None = None  # None: every one that is written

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

    def wanted(self, name: str) -> bool:
        with self._lock:
            return self._wants(name)

    def _wants(self, name: str) -> bool:
        """A job's own file (`Place.bring`) always is; its name begins with a letter."""
        return self._names is None or name in self._names or not name[0].isdigit()

    def keep(self, written: Path, file: Path) -> None:
        """The server has written `written`: it is `file` from now on, and the one
        file of its number."""
        with self._lock:
            if not self._wants(file.name):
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


class Place:
    """A place at the server, number `number` there, and the `files` it shares with the
    others. One call at a time changes it (the one that has the gate); any thread may ask.
    `run` stands for one run of the server, from its start to its end: what an earlier run
    had read is gone."""

    def __init__(self, number: int = 0, files: Files | None = None) -> None:
        self.number = number
        self.files = files or Files()
        self._lock = threading.Lock()
        self._run: object = None
        # What the last request it began on has it read; None: nothing, or not known.
        self._held: Reading | None = None
        self._whole = False  # it was read to its end
        self._ways: frozenset[_Way] = frozenset(
            {_Way()}
        )  # one of them is how it stands
        # How it may stand once the server has begun on the last request sent, and when
        # it has read that to its end (`_after`).
        self._begun: frozenset[_Way] = frozenset()
        self._done: frozenset[tuple[_Way, int, int | None]] = frozenset()
        self._chats: frozenset[str] = frozenset()  # whose words may be in it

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
        """How many messages of `reading` the server does not read again for certain: it
        goes on from what the place holds, or from a bookmark."""
        with self._lock:
            if run is None or run != self._run:
                return 0
            return min(way.reaches(reading) for way in self._ways)

    def sent(self, run: object, reading: Reading, thread_id: str | None) -> None:
        """The request of `reading`, which holds words of the chat `thread_id` (None: of
        no chat), is on its way. Whether the server begins on it is not known yet."""
        with self._lock:
            before = self._chats
            if run != self._run:
                before, self._ways = frozenset(), frozenset({_Way()})
            self._begun, self._done = _after(self._ways, reading)
            self._stands(self._ways | self._begun)
            self._run, self._held, self._whole = run, None, False
            self._chats = before | ({thread_id} if thread_id else frozenset())

    def begun(self, reading: Reading, thread_id: str | None) -> None:
        """The server has begun on `reading`: what the place held besides is gone."""
        with self._lock:
            self._held, self._whole = reading.digests(), False
            self._stands(self._begun)
            self._chats = frozenset({thread_id} if thread_id else ())

    def read(self, new: int | None = None) -> None:
        """What it holds was read to its end, `new` tokens of it with the last request
        (None: not known)."""
        with self._lock:
            self._whole = True
            fits = {
                way
                for way, least, most in self._done
                if new is None or (least <= new and (most is None or new <= most))
            }
            if not fits:
                log.warning("the model read %s tokens anew, more than it should", new)
            self._stands(fits)

    def replied(self) -> None:
        """The reply after what it holds is whole, as the chat goes on with it."""
        with self._lock:
            self._stands(
                replace(way, held=replace(way.held, where="reply"))
                if way.held is not None and way.held.where == "middle"
                else way
                for way in self._ways
            )

    def emptied(self) -> None:
        """The server was told to forget what the place held."""
        self._loaded(self._run, None)

    def _loaded(self, run: object, reading: Reading | None) -> None:
        """A file was loaded, and the place holds `reading`; None: one is about to be,
        and nothing is known."""
        with self._lock:
            if run != self._run:
                self._chats = frozenset()
            self._run = run
            self._held = None if reading is None else reading.digests()
            self._whole = reading is not None
            held = None if reading is None else _At.of(reading, "end")
            self._begun, self._done = frozenset(), frozenset()
            self._stands({_Way(held)})
            if reading is not None:
                self._chats = frozenset()

    def _stands(self, ways: Iterable[_Way]) -> None:
        """It stands in one of these `ways` (under `_lock`). None of them, or too many:
        nothing is known."""
        ways = frozenset(ways)
        known = 0 < len(ways) <= _MOST_WAYS
        self._ways = ways if known else frozenset({_Way()})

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
        part: int | None = None,
        thread_id: str | None = None,
    ) -> Brought:
        """Bring the place as far as the beginnings `kept` of the request `body` go
        (numbers of messages), by loading and by reading. Without a `folder` there are
        none; `shared` is the folder of the files that are every profile's, and `job`
        what the names of the files of a job in the side place begin with. With a
        `part`, which is for a job nobody waits for, that many characters are read at a
        time, and the rest of the request, which may hold words of the chat `thread_id`,
        as well but for its last part. A call that was `stopped` raises; whatever else
        goes wrong is logged."""
        done = Brought()
        try:
            if folder is not None and kept and folder.is_dir():
                self._begin(
                    line, run, body, kept, folder, made_of, shared, job, part, done
                )
            if part is not None:
                number = len(body["messages"])
                self._read_most(line, run, body, number, thread_id, done, part)
        except Exception:
            if stopped():
                raise
            log.warning("the beginning of the chat was not read ahead", exc_info=True)
        return done

    def _begin(
        self,
        line: Line,
        run: object,
        body: dict,
        kept: Collection[int],
        folder: Path,
        made_of: str,
        shared: Path | None,
        job: str,
        part: int | None,
        done: Brought,
    ) -> None:
        """The beginnings of `bring`: load the longest that has a file, and read and keep
        those that have none."""
        whole = Reading.of(body)
        files = {
            number: folder / f"{job}{whole.first(number).file(made_of)}"
            for number in sorted(kept)
            if number <= len(whole.messages)
        }
        everyones = files.get(_SHARED) if shared is not None else None
        if everyones is not None and self.files.wanted(everyones.name):
            _link(shared / everyones.name, everyones)
        at = self.reaches(run, whole)
        # A beginning alone is not gone back to: the server can not go on from the very
        # end of a request.
        alone = len(whole.messages) if self.held(run) != whole else None
        further = {n: file for n, file in files.items() if n > at or n == alone}
        for refused in self._load(line, run, whole, further, done):
            if refused == everyones:
                _delete(shared / refused.name)
        at = self.reaches(run, whole)
        for number, file in files.items():
            if number < at or file.is_file() or not self.files.wanted(file.name):
                continue
            self.read_on(line, run, body, number, None, done, part)
            self._save(line, file)
            if file == everyones:
                _share(file, shared, 1 if job else _SHARED_FILES)
            at = number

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
        part: int | None = None,
    ) -> None:
        """Have the place read the first `number` messages of `body` to their end and
        write nothing, `part` characters at a time. They hold words of the chat
        `thread_id` (None: of no chat)."""
        if part is not None:
            self._read_most(line, run, body, number, thread_id, done, part)
        whole = {**body, "messages": body["messages"][:number]}
        self._read(line, run, whole, thread_id, done)

    def _read_most(
        self,
        line: Line,
        run: object,
        body: dict,
        number: int,
        thread_id: str | None,
        done: Brought,
        part: int,
    ) -> None:
        """`read_on` in parts, but for the last of them. Nothing of what does not fit
        the window: that the server refuses at once, and only when it gets it whole."""
        at = self.reaches(run, Reading.of(body))
        parts = list(_parts(body["messages"][:number], at, part))
        if not parts or not _fits(line, wire.beginning(body, number)):
            return
        for begun in parts:
            self._read(line, run, {**body, "messages": begun}, thread_id, done)

    def _read(
        self,
        line: Line,
        run: object,
        body: dict,
        thread_id: str | None,
        done: Brought,
    ) -> None:
        messages = body["messages"]
        text = line.ask(wire.TEXT, wire.beginning(body, len(messages)))["prompt"]
        prompt = wire.prompt(text, messages, line.mark)
        reading = Reading.of(body)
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
        self.files.keep(written, file)


def _fits(line: Line, asked: dict) -> bool:
    """Whether the window holds the text of the request `asked`."""
    text = line.ask(wire.TEXT, asked)["prompt"]
    tokens = line.ask(wire.TOKENS, {"content": text})["tokens"]
    return len(tokens) < server.WINDOW


def _parts(messages: list[dict], read: int, part: int) -> Iterator[list[dict]]:
    """What the server reads of `messages` before it reads them all, when it has the
    first `read` of them: each time `part` characters more, up to the end of a word, of
    a line or of a message. What is left then is half as much again at most. A reply is
    not cut: the model's text does not hold it letter by letter."""
    left, room = sum(len(wire.words(message)) for message in messages[read:]), part
    for at, message in enumerate(messages[read:], read):
        words, begin, whole = wire.words(message), 0, message["role"] == "assistant"
        while not whole and len(words) - begin > room and left > room + part // 2:
            end = begin + room
            cut = max(words.rfind(" ", begin, end), words.rfind("\n", begin, end) + 1)
            cut = cut if cut > begin else end
            left -= cut - begin
            begin, room = cut, part
            yield [
                *messages[:at],
                {**message, "content": words[:begin], "unfinished": True},
            ]
        rest = len(words) - begin
        left, room = left - rest, max(room - rest, 0)
        if room == 0 and left > part // 2:
            room = part
            yield messages[: at + 1]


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


def _share(file: Path, shared: Path, newest: int) -> None:
    """Keep `file` in the folder `shared` as well, and there no more of its kind than the
    `newest`."""
    same = file.name.rpartition("-")[0]
    try:
        os.link(file, shared / file.name)
        files = sorted(shared.glob(f"{same}-*.bin"), key=lambda f: f.stat().st_mtime)
    except OSError as error:
        log.info("what the model read is not shared: %s", error)
        return
    for old in files[:-newest]:
        _delete(old)


def _delete(file: Path) -> None:
    try:
        file.unlink(missing_ok=True)
    except OSError as error:
        log.error("a file of what the model read could not be deleted: %s", error)
