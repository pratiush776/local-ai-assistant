"""The model server Splash runs itself: llama.cpp's `llama-server`, one process for one
model, started when the model is first needed.

* It listens on a socket file in a folder only this user can open. There is no network
  port, so no other machine and no web page can reach it.
* It ends with Splash, however Splash ends (`guard.py`).
* One copy of a big model at a time on this Mac: a second Splash open at the same time
  would load the model again, which the memory can not hold. It gets `NotRunning`.
* What the chat's server has read can be kept in files beside the app's database
  (`Server.reading`, `kept.py`), which only this user can open. What is the same for
  everyone is kept beside the model as well (`Server.shared`), for the next profile.
* What the server prints is read here and kept in memory only: its last lines go to the
  log when it fails. It prints nothing of a conversation.

The engine and the small embedding model are in `ENGINE`'s folder, where
`macos/model_engine.py` puts them. The model that answers, 29 GB, is in `MODELS`, with
its part that sees pictures, 0.9 GB."""

import contextlib
import json
import logging
import os
import pwd
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from types import MappingProxyType
from typing import Literal

import httpx

from assistant.storage import APP_DB_PATH

from . import guard

log = logging.getLogger(__name__)

# Next to `src` in a checkout and in the Mac app alike.
ENGINE = Path(__file__).resolve().parents[3] / "engine" / "llama-server"
# In the user's own home folder, also for a sample profile that has `HOME` elsewhere: the
# model is on this Mac once.
MODELS = (
    Path(pwd.getpwuid(os.getuid()).pw_dir) / "Library/Application Support/Splash/Models"
)

# From the start to the first answer: 5 s on the M3 Pro, longer while the Mac is short
# of memory.
START_SECONDS = 180.0
_LOOK_SECONDS = 0.1  # how often a start is looked at
_KEPT_LINES = 40

# Read the model's experts from the disk past the Mac's file cache, which would
# otherwise push everything else out of memory. All the server gets from the
# environment, but the run's own mark (`_Run.mark`).
_ENVIRONMENT = {"LLAMA_MOE_CACHE_DIRECT_IO": "1"}
_ALWAYS = ("--offline", "--no-webui")

# The server's words when it does not keep the model's experts on the graphics chip: it
# answers, about five times slower. It depends on the format of the model's file.
_SLOW = "MoE cache is disabled"

Reason = Literal["missing", "in_use", "failed", "slow", "stopped"]


class NotRunning(httpx.HTTPError):
    """The model server does not run, and `reason` says why: its engine or its model is
    not on this Mac (``missing``), another Splash uses the model (``in_use``), it ended
    while it started (``failed``) or did not answer in time (``slow``), or the caller
    or `Server.stop` ended the wait (``stopped``). An `httpx.HTTPError`, so the app's
    "the model didn't respond" paths handle it."""

    def __init__(self, reason: Reason, message: str) -> None:
        self.reason = reason
        super().__init__(message)


def _leave_out_of_backups(folder: Path) -> None:
    """Have Time Machine leave `folder` out, on a thread of its own: a start does not
    wait for it, and a Mac that refuses changes nothing."""

    def mark() -> None:
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            subprocess.run(
                ["/usr/bin/tmutil", "addexclusion", str(folder)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=60,
                check=False,
            )

    threading.Thread(target=mark, name="no-backup", daemon=True).start()


def transport(socket: Path) -> httpx.HTTPTransport:
    """The way to the server listening on the file `socket`. Nothing is encrypted on it
    (it never leaves this Mac), so no certificates are loaded."""
    return httpx.HTTPTransport(uds=str(socket), verify=False)


class Server:
    """One model in a server process of its own: `engine` run with the file `model` and
    `flags`. `sight` is the file of the model's part that sees pictures, when it has
    one. With `lock`, a file, only one such server runs on this Mac. With `reading`,
    a folder, the server can write what it has read to files there and load it again;
    `shared` is the folder for those of them that hold nothing of a person, the same one
    for every profile on this Mac. Any thread may call it."""

    def __init__(
        self,
        model: Path,
        flags: Sequence[str],
        *,
        sight: Path | None = None,
        lock: Path | None = None,
        reading: Path | None = None,
        shared: Path | None = None,
        engine: Path = ENGINE,
    ) -> None:
        self.model = model
        self.flags = (*flags, *(("--mmproj", str(sight)) if sight else ()))
        self.sight = sight
        self.lock = lock
        self.reading = None if reading is None else reading.absolute()
        self.shared = shared
        self.engine = engine
        self._changing = threading.Lock()
        self._run: _Run | None = None

    def address(
        self,
        *,
        timeout: float = START_SECONDS,
        given_up: Callable[[], bool] = lambda: False,
    ) -> Path:
        """The socket file the server answers on, once it does. The server is started
        when it is not running: at the first call, after `stop`, and after it ended by
        itself. Raises `NotRunning`, also as soon as `given_up` says the caller no
        longer waits (the start goes on, for the next call)."""
        with self._changing:
            if self._run is None or self._run.over():
                self._run = self._start()
            run = self._run
        run.wait(timeout, given_up)
        return run.socket

    def model_files(self) -> list[Path]:
        """The files its model is in: a big one comes in parts, and `model` names the
        first, `...-00001-of-00002.gguf`. The part that sees pictures is the last."""
        sight = [self.sight] if self.sight else []
        split = re.fullmatch(r"(.+)-00001-of-(\d{5})\.gguf", self.model.name)
        if split is None:
            return [self.model, *sight]
        name, count = split.groups()
        parts = [
            self.model.with_name(f"{name}-{part:05d}-of-{count}.gguf")
            for part in range(1, int(count) + 1)
        ]
        return [*parts, *sight]

    def missing(self) -> str | None:
        """The name of a file it needs that is not on this Mac, or None."""
        files = (self.engine, *self.model_files())
        return next((file.name for file in files if not file.is_file()), None)

    def made_of(self) -> str:
        """What it reads with, in one text: the model's files, the engine and the flags.
        A file of something it has read is good for as long as this stays the same."""

        def size(file: Path) -> int | None:
            try:
                return file.stat().st_size
            except OSError:
                return None

        try:
            pinned = self.engine.with_name("PINNED").read_text()
        except OSError:
            pinned = ""
        files = [(file.name, size(file)) for file in self.model_files()]
        return json.dumps([files, pinned, self.flags])

    def socket(self) -> Path | None:
        """The socket file of the server as it runs now, None when it does not. Each
        start has another one, so it also tells one run from the next."""
        with self._changing:
            if self._run is None or self._run.over():
                return None
            return self._run.socket

    def mark(self) -> str | None:
        """The text that stands for a picture in a text the server is sent to read
        (`wire.READ`), None when it does not run. Each start has another one, which
        nobody can guess and type."""
        with self._changing:
            if self._run is None or self._run.over():
                return None
            return self._run.mark

    def running(self) -> bool:
        """Whether the server's process runs, answering or still starting."""
        with self._changing:
            return self._run is not None and not self._run.over()

    def answers(self) -> bool:
        """Whether the server has answered since it started, and still runs."""
        with self._changing:
            run = self._run
            return run is not None and not run.over() and run._answers

    def stop(self) -> None:
        """End the server, also while it starts: the memory it held is free when this
        returns. The next `address` starts it again."""
        with self._changing:
            run, self._run = self._run, None
        if run is not None:
            run.end()

    def _start(self) -> "_Run":
        if name := self.missing():
            raise NotRunning("missing", f"{name} is not on this Mac")
        command = (str(self.engine), "-m", str(self.model), *self.flags, *_ALWAYS)
        return _Run((*command, *self._files()), self.lock)

    def _files(self) -> tuple[str, ...]:
        """The flag that names the folder `reading`, which is made first, and `shared`
        with it. The server does not start with a folder that is not there, so it gets
        no flag then."""
        if self.reading is None:
            return ()
        for folder in (self.reading, self.shared):
            try:
                if folder is not None:
                    folder.mkdir(mode=0o700, parents=True)
                    _leave_out_of_backups(folder)
            except FileExistsError:
                pass
            except OSError as error:
                log.warning("what the model reads is not kept in files: %s", error)
        if not self.reading.is_dir():
            return ()
        return ("--slot-save-path", f"{self.reading}/")


class _Run:
    """One server process, from its start to its end."""

    def __init__(self, command: Sequence[str], lock: Path | None) -> None:
        folder = Path(tempfile.mkdtemp(prefix="splash-"))  # the guard deletes it
        self.socket = folder / "model.sock"
        self.mark = f"<__media_{secrets.token_hex(16)}__>"
        self._answers = False
        self._ended = False  # by `end`
        self._said: deque[str] = deque(maxlen=_KEPT_LINES)
        try:
            self._guard = subprocess.Popen(
                [
                    *(sys.executable, "-IBS", guard.__file__, str(folder)),
                    str(lock or ""),
                    *command,
                    *("--host", str(self.socket)),
                ],
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                env={**_ENVIRONMENT, "LLAMA_MEDIA_MARKER": self.mark},
                start_new_session=True,  # Ctrl-C in a terminal is Splash's to handle
            )
        except OSError as error:
            shutil.rmtree(folder, ignore_errors=True)
            raise NotRunning("failed", f"no process for the model: {error}") from None
        self._reader = threading.Thread(
            target=self._read, name="model-server-log", daemon=True
        )
        self._reader.start()

    def _read(self) -> None:
        for line in self._guard.stderr:
            said = line.decode("utf-8", "replace").rstrip()
            self._said.append(said)
            if _SLOW in said:
                log.error("the model will answer slowly: %s", said)

    def over(self) -> bool:
        return self._guard.poll() is not None

    def wait(self, timeout: float, given_up: Callable[[], bool]) -> None:
        """Return once the server answers; raise `NotRunning` when it will not."""
        if self._answers:
            return
        until = time.monotonic() + timeout
        with httpx.Client(transport=transport(self.socket)) as client:
            while not self._answers:
                if self.over():
                    raise self._why()
                if self._ended or given_up():
                    raise NotRunning("stopped", "the wait for the model was ended")
                if time.monotonic() > until:
                    raise NotRunning("slow", f"no answer within {timeout:g} s")
                # refused until the socket is there, then 503 while the model loads
                with contextlib.suppress(httpx.TransportError):
                    health = client.get("http://splash/health", timeout=2)
                    self._answers = health.status_code == 200
                if self._answers:
                    return
                time.sleep(_LOOK_SECONDS)

    def _why(self) -> NotRunning:
        if self._ended:
            return NotRunning("stopped", "the model server was stopped")
        if self._guard.returncode == guard.IN_USE:
            return NotRunning("in_use", "another Splash on this Mac uses the model")
        self._reader.join(1)
        log.error(
            "the model server ended while it started (code %s):\n%s",
            self._guard.returncode,
            "\n".join(self._said),
        )
        return NotRunning("failed", "the model server ended while it started")

    def end(self) -> None:
        self._ended = True
        self._guard.stdin.close()
        try:
            self._guard.wait(10)
        except subprocess.TimeoutExpired:
            log.error("the model server did not end within 10 s")


# ============================== the built-in models ==============================

# The one model that answers, by the name records and traces carry and the name a person
# reads.
MODEL = "qwen4-35b-a3b"
LABEL = "Qwen 4"

# Its maker's settings for answering without a long thought first.
SAMPLING: Mapping[str, float] = MappingProxyType(
    {"temperature": 0.7, "top_p": 0.8, "top_k": 20, "presence_penalty": 1.5}
)

# The kinds of attachment it takes besides text. A part of the model, in a file of its
# own, sees pictures.
TAKES: tuple[str, ...] = ("image",)

# Two places, so that a small job of Splash's own (a title, a summary) does not push the
# conversation out of the server's memory. A place costs 25 MB for every thousand tokens
# of its window, and its bookmarks.
WINDOW = 20480  # tokens, each place's own
PLACES = 2
BATCH = 2048  # tokens of a long text the server reads at a time
# How many places inside what it has read the server can go back to, for each of
# `PLACES`: its bookmarks, 65 MB each. `kept.Place` keeps a list of the same length.
BOOKMARKS = 6

# Its experts stay on the disk and in ordinary memory, and the graphics chip keeps the
# 3,500 MiB of them used most.
#
# Besides the end of what a place has read, the server can go on from a bookmark it set
# on the way: two or three with every request. Splash needs the one at the end of the
# chat before the person's message. That message is read while they speak, in two steps,
# and may be sent in other words than were read, or go on after it was sent, and it is
# then read again from its own beginning. Its bookmarks and two before it are
# `BOOKMARKS` (`-ctxcp`); with fewer, the whole chat would be read again. None is set on
# the way through a long text (`-cms`, in tokens, is the whole window). `--cache-ram 0`:
# no other memory of earlier conversations, which would grow with every call.
#
# The part that sees pictures runs on the graphics chip, where it reads twice as fast as
# on the processor, and costs about 1 GB.
#
# At a start the server has the Mac read a model into its file cache that is not bigger
# than the Mac's memory: 8 of 13 s, everything else pushed out, and for nothing, since
# the experts are read past that cache (`_ENVIRONMENT`). It leaves out one table of 11 GB,
# a row for each word, that it reads by itself. `--lazy-mode off`: it does not, so the
# model is too big for a Mac with 18 GB. Writing is up to 5 % slower. To be looked at
# again with another engine (b13597, `llama-model.cpp`) or a Mac with more memory.
chat = Server(
    MODELS / "Qwen4-35B-A3B-UD-IQ3_XXS-00001-of-00002.gguf",
    (
        *("-c", str(WINDOW * PLACES), "-np", str(PLACES), "--jinja"),
        *("-ngl", "99", "--cpu-moe", "--moe-cache-mib", "3500"),
        *("-ub", str(BATCH), "-b", str(BATCH)),
        *("-ctxcp", str(BOOKMARKS), "-cms", str(WINDOW), "--cache-ram", "0"),
        *("--lazy-mode", "off"),
    ),
    sight=MODELS / "mmproj-F16.gguf",
    lock=MODELS / ".in-use",
    reading=APP_DB_PATH.with_name("reading"),
    shared=MODELS / "reading",
)

# The small model that turns a text into 768 numbers, so that saved things are found by
# what they mean. It is packed with the engine, starts in 0.2 s, and runs on the
# processor: the chip is the voice's and the big model's.
EMBEDDING_TOKENS = 2048  # the longest text it reads
embeddings = Server(
    ENGINE.with_name("nomic-embed-text-v1.5.f16.gguf"),
    (
        *("--embedding", "--pooling", "mean", "-ngl", "0", "-np", "1"),
        *("-c", str(EMBEDDING_TOKENS), "-b", str(EMBEDDING_TOKENS)),
        *("-ub", str(EMBEDDING_TOKENS)),
    ),
)
