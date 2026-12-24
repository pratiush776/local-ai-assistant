"""When the model reads ahead, while nobody waits.

What a chat has read is in one place at the model server, and what every chat begins
with is in files (`assistant.models.kept`). Here is decided when the place reads on, and
when the files no longer hold what a new chat begins with. A surface says what happened:

* `ready`: a chat was opened, or the app has started. Its next request is read, so its
  next message waits only for itself. An opened chat waits `OPENED_SECONDS` for another
  one first: clicking through chats reads nothing.
* `uploaded`: a picture was uploaded to a chat, for the message a person is writing.
  The chat is read up to the end of that picture while they write (`ready`).
* `along`: the person is saying their next message. The chat is read up to its last
  certain word, at once: it stops the reading of another chat and the room made in this
  one while nobody talked, but not what the next turn needs of it (its reading, which
  begins the same request, and room without which that turn does not fit).
* `refresh`: something was changed, so what every chat begins with may be another text.
  The files that no longer fit are deleted before it returns: what the person erased must
  not stay in one. If one is missing then, the chat served or opened last is read again,
  or what a new chat begins with.
* `turn_begins`: the chat is the one served last from here on. Something may be changed
  while it is answered, and the chat before must not come back into the place then.
* `turn_ended`: as `refresh`, after a turn. Once nobody has talked for `QUIET_SECONDS`,
  room is made in the chat when it has grown long (`engine.read_ahead`), as in one that
  was opened: the model writes a summary and reads most of the chat again, up to a
  minute, and somebody who goes on talking would wait for that. What a new chat begins
  with is read then too, beside the chat, if its file is missing (`engine.read_the_top`):
  a note taken of what they said has changed it, and the first answer of the next chat
  would wait for it, up to ten seconds.
* `over`: the talk in the chat is over: they said goodbye. All that is done now.
* `gone`: a chat was deleted, or a private one has ended, and its words leave the
  server's memory. If the chat's place holds some, it reads what a new chat begins with;
  the side place, where its name or a summary was written, is emptied.

One worker thread reads, and there is one wish, the newest: it stops the reading of an
older one. A turn that begins drops it, since the turn reads the chat itself. Nothing is
read while the models are put away. A private chat is read in its own context
(`volatile.current`).

One surface runs in a process: it calls `start` and `stop`. Before and after, every call
here does nothing."""

import contextvars
import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path

from assistant import volatile
from assistant.agent import engine, snapshot
from assistant.conversations import store as conversations
from assistant.models import gateway

log = logging.getLogger(__name__)
log.addFilter(volatile.public_record)

OPENED_SECONDS = 1.0  # how long an opened chat waits for another one to be opened
QUIET_SECONDS = 60.0  # how long nobody has talked when room is made in a long chat
_LOOK_SECONDS = 0.1  # how often a wish that waits for a turn to end looks again
# How often, and how many seconds apart, it is tried to get a deleted chat's words out.
_LEAVE_TRIES, _LEAVE_SECONDS = 5, 1.0


@dataclass(frozen=True)
class _Chat:
    """What is to be read: a chat, or with no `thread_id` what a new one begins with."""

    thread_id: str | None
    db_path: Path
    context: contextvars.Context


@dataclass(frozen=True)
class _Wish:
    chat: _Chat
    due: float  # by the monotonic clock
    since: int  # the count of parts of turns started when it was made
    spoken: engine.Spoken | None = None  # what is said of the next message (`along`)
    quiet: bool = False  # it waits until nobody talks, and room is made as well

    def once_quiet(self) -> "_Wish":
        """The same chat, once nobody has talked for a while."""
        due = time.monotonic() + QUIET_SECONDS
        return replace(self, due=due, spoken=None, quiet=True)


class _Reader:
    def __init__(
        self,
        settings: Callable[[], engine.Settings],
        db_path: Path,
        away: Callable[[], bool],
    ) -> None:
        self.settings = settings
        self.away = away
        self.new = _Chat(None, db_path, contextvars.copy_context())
        self._refreshing = threading.Lock()
        self._changed = threading.Condition()
        # All under `_changed`.
        self._closed = False
        self._wish: _Wish | None = None
        self._reading: _Wish | None = None  # what the worker reads now
        self._stop: engine.Stop | None = None
        self._last: _Chat | None = None  # the chat served or opened last
        self._missing: tuple[str, ...] = ()  # the files last asked for (`refresh`)
        self._leaving: dict[str, int] = {}  # chats whose words must go, and tries left
        self._leave_at = 0.0
        # What was uploaded to a chat, in order: the attachment id, and when, as the
        # record writes it.
        self._uploaded: dict[str, list[tuple[str, str]]] = {}
        self._worker = threading.Thread(target=self._work, name="reading", daemon=True)
        self._worker.start()

    # ---------- what happened ----------

    def _chat(self, thread_id: str | None, db_path: Path | None) -> _Chat:
        """The chat, to be read in the context of who says so."""
        if thread_id is None:
            return self.new
        context = contextvars.copy_context()
        return _Chat(thread_id, db_path or self.new.db_path, context)

    def ready(self, thread_id: str | None, opened: bool, db_path: Path | None) -> None:
        chat = self._chat(thread_id, db_path)
        with self._changed:
            if thread_id is not None:
                self._last = chat
            due = time.monotonic()
            if opened:
                for same in (self._reading, self._soon()):
                    if same is not None and same.chat.thread_id == thread_id:
                        return  # it is being read, or about to be
                due += OPENED_SECONDS
            self._ask(chat, due)

    def uploaded(self, thread_id: str, attachment_id: str) -> None:
        with self._changed:
            pictures = self._uploaded.setdefault(thread_id, [])
            pictures.append((attachment_id, datetime.now(UTC).isoformat()))

    def along(
        self, thread_id: str | None, spoken: engine.Spoken, db_path: Path | None
    ) -> None:
        chat = self._chat(thread_id, db_path)
        with self._changed:
            now = time.monotonic()
            self._wish = _Wish(chat, now, engine.parts_started(), spoken)
            reads = self._reading
            if reads is not None and (reads.quiet or reads.chat.thread_id != thread_id):
                self._stop.cancel()
            self._changed.notify_all()

    def _soon(self) -> _Wish | None:
        """The wish, unless it waits until nobody talks."""
        return None if self._wish is None or self._wish.quiet else self._wish

    def _ask(self, chat: _Chat, due: float) -> None:
        self._wish = _Wish(chat, due, engine.parts_started())
        if self._stop is not None:
            self._stop.cancel()
        self._changed.notify_all()

    def refresh(self, *, read: bool) -> bool:
        if volatile.current.get() is not None:
            return False  # nothing of a private chat is in what every chat begins with
        with self._refreshing:
            try:
                missing = engine.keep_only_the_top(
                    settings=self.settings(), db_path=self.new.db_path
                )
            except Exception:
                log.exception("what a new chat begins with could not be worked out")
                gateway.forget_files()
                return False
        if missing and read:
            with self._changed:
                under_way = self._soon() is not None or self._reading is not None
                if missing != self._missing or not under_way:
                    self._missing = missing
                    self._ask(self._last or self.new, time.monotonic())
        return bool(missing)

    def serves(self, thread_id: str, db_path: Path | None) -> None:
        chat = self._chat(thread_id, db_path)
        with self._changed:
            self._last = chat

    def served(self, thread_id: str, db_path: Path | None) -> None:
        chat = self._chat(thread_id, db_path)
        with self._changed:
            self._last = chat
            if self._soon() is None:
                self._wish = _Wish(chat, 0.0, engine.parts_started()).once_quiet()
                self._changed.notify_all()

    def over(self, thread_id: str, db_path: Path | None) -> None:
        chat = self._chat(thread_id, db_path)
        with self._changed:
            if self._soon() is None:
                wish = _Wish(chat, 0.0, engine.parts_started()).once_quiet()
                self._wish = replace(wish, due=time.monotonic())
                self._changed.notify_all()

    def gone(self, thread_id: str) -> None:
        with self._changed:
            if self._last is not None and self._last.thread_id == thread_id:
                self._last = None
            if self._wish is not None and self._wish.chat.thread_id == thread_id:
                self._wish = None
            if self._reading is not None and self._reading.chat.thread_id == thread_id:
                self._stop.cancel()
            self._uploaded.pop(thread_id, None)
            self._leaving[thread_id] = _LEAVE_TRIES
            self._leave_at = 0.0
            self._changed.notify_all()
        # On a thread of its own: it waits for the job that runs there.
        threading.Thread(target=_clear_side, name="clear-side", daemon=True).start()

    def close(self) -> None:
        with self._changed:
            self._closed = True
            if self._stop is not None:
                self._stop.cancel()
            self._changed.notify_all()
        self._worker.join(5)

    # ---------- the worker ----------

    def _work(self) -> None:
        while (found := self._next()) is not None:
            wish, stop, leaving = found
            read = self._read(wish, stop)
            with self._changed:
                self._reading = self._stop = None
                if stop.cancelled:
                    continue
                if read:
                    if self._wish is None and wish.chat.thread_id and not wish.quiet:
                        self._wish = wish.once_quiet()
                    continue
                if leaving:
                    self._leaving = {
                        chat: tries - 1
                        for chat, tries in self._leaving.items()
                        if tries > 1
                    }
                    self._leave_at = time.monotonic() + _LEAVE_SECONDS
                elif self._wish is None and gateway.wanted():
                    self._wish = wish  # a person's call has the model: after it

    def _next(self) -> tuple[_Wish, engine.Stop, bool] | None:
        """What to read next, once it is due and nobody needs the model, and whether it
        is read for a chat that is gone. None once closed."""
        with self._changed:
            while not self._closed:
                wish, leaving = self._wish, False
                if self._soon() is None and (words := self._leave()) is not None:
                    wish, leaving = words, True
                if wish is None:
                    self._changed.wait()
                    continue
                left = wish.due - time.monotonic()
                if left > 0:
                    self._changed.wait(left)
                elif self.away() or wish.since != engine.parts_started():
                    if leaving:
                        self._changed.wait(_LOOK_SECONDS)
                    else:
                        self._wish = None
                elif engine.busy() or gateway.wanted():
                    self._changed.wait(_LOOK_SECONDS)
                else:
                    if not leaving:
                        self._wish = None
                    self._reading, self._stop = wish, engine.Stop()
                    return wish, self._stop, leaving
        return None

    def _leave(self) -> _Wish | None:
        """What a new chat begins with, while words of a chat that is gone are still in
        the place."""
        self._leaving = {
            chat: tries
            for chat, tries in self._leaving.items()
            if gateway.has_read(chat)
        }
        if not self._leaving:
            return None
        return _Wish(self.new, self._leave_at, engine.parts_started())

    def _read(self, wish: _Wish, stop: engine.Stop) -> bool:
        """Read it, and once nobody talks what a new chat begins with as well; whether
        the model has read all of that. A failure is logged."""
        chat = wish.chat
        with self._changed:
            uploaded = tuple(self._uploaded.get(chat.thread_id, ()))

        def read() -> bool:
            if chat.thread_id is not None:
                thread = conversations.get_thread(chat.thread_id, db_path=chat.db_path)
                if thread is None or thread.status == "deleted":
                    return True
            return engine.read_ahead(
                chat.thread_id,
                settings=self.settings(),
                db_path=chat.db_path,
                since=wish.since,
                stop=stop,
                uploaded=uploaded,
                spoken=wish.spoken,
                quiet=wish.quiet,
            )

        def the_top() -> bool:
            return engine.read_the_top(
                settings=self.settings(),
                db_path=self.new.db_path,
                since=wish.since,
                stop=stop,
            )

        def logged(read: Callable[[], bool]) -> bool:
            try:
                return read()
            except Exception:
                log.exception("reading ahead failed")
                return False

        done = chat.context.run(logged, read)
        if done and wish.quiet:
            done = self.new.context.run(logged, the_top)
        return done


def _clear_side() -> None:
    try:
        gateway.clear_side()
    except Exception:
        log.exception("what Splash's own jobs have read was not forgotten")


_reader: _Reader | None = None


def start(
    *,
    settings: Callable[[], engine.Settings],
    db_path: Path,
    away: Callable[[], bool] = gateway.away,
) -> None:
    """From now on the model reads ahead, with the settings `settings()` gives at that
    moment (those the next turn will have), for the person whose Splash keeps its record
    in `db_path`. Not while `away()`: the models are put away, or about to be."""
    global _reader
    stop()
    _reader = _Reader(settings, db_path, away)


def stop() -> None:
    """Read nothing more, and stop what is being read."""
    global _reader
    reader, _reader = _reader, None
    if reader is not None:
        reader.close()


def ready(
    thread_id: str | None = None, *, opened: bool = False, db_path: Path | None = None
) -> None:
    """Have the model read the next request of the chat `thread_id` (None: what a new
    chat begins with), unless it has. `opened`: a person opened it, and may open another
    in a moment. `db_path` is a private chat's own record."""
    if (reader := _reader) is not None:
        reader.ready(thread_id, opened, db_path)


def uploaded(thread_id: str, attachment_id: str) -> None:
    """The picture `attachment_id` was uploaded to the chat `thread_id`: until a message
    is sent there, it is part of what the chat's next request begins with."""
    if (reader := _reader) is not None:
        reader.uploaded(thread_id, attachment_id)


def along(
    thread_id: str | None,
    text: str,
    screen: snapshot.Snapshot | None,
    *,
    db_path: Path | None = None,
) -> None:
    """The person is saying their next message in the chat `thread_id` (None: in a new
    one) and `text` is certain of it, "" when no word is yet. Have the model read on to
    there. `screen` is what is on their screen, as the message will say. Nothing of it
    is recorded, and what a chat's words are promised (`gone`) holds for these too."""
    if (reader := _reader) is not None:
        reader.along(thread_id, engine.Spoken(text, screen), db_path)


def refresh(*, read: bool = True) -> None:
    """What every chat begins with may have changed: delete the files that no longer fit
    before this returns, and have the model `read` again what is missing. Not after a
    note was taken in the background: the chat they are in keeps what it was told
    (`agent.top`), and a reading of what they say now must not be stopped for that."""
    if (reader := _reader) is not None:
        reader.refresh(read=read)


def turn_begins(thread_id: str, *, db_path: Path | None = None) -> None:
    """A turn of the chat `thread_id` begins: until another one begins or is opened,
    this is the chat to read when something is changed (`refresh`)."""
    if (reader := _reader) is not None:
        reader.serves(thread_id, db_path)


def turn_ended(thread_id: str, *, db_path: Path | None = None) -> bool:
    """A turn of the chat `thread_id` ended: as `refresh`, but the caller asks for the
    reading (`ready`) when the work after the turn is done too. Whether it has to. For
    a private chat nothing is refreshed."""
    if (reader := _reader) is None:
        return False
    reader.served(thread_id, db_path)
    return reader.refresh(read=False)


def over(thread_id: str, *, db_path: Path | None = None) -> None:
    """The talk in the chat `thread_id` is over, so the next thing they say is said in a
    new chat: what that begins with is read now, not once nobody has talked for
    `QUIET_SECONDS`."""
    if (reader := _reader) is not None:
        reader.over(thread_id, db_path)


def gone(thread_id: str) -> None:
    """The chat `thread_id` was deleted, or was private and has ended: nothing of it is
    read any more, and its words leave the server's memory."""
    if (reader := _reader) is not None:
        reader.gone(thread_id)
