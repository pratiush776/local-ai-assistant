"""Local-only, short-lived PCM input. No transcripts or audio on disk.

The page pushes ordered half-second-or-smaller batches. Zero-length batches
collect work already in progress, including the result of a held microphone
after release. A new stream always starts at sequence zero with a fresh ID.
"""

import asyncio
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import unquote

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse

from assistant import volatile
from assistant.voice import listener

ID = r"[A-Za-z0-9_-]{16,64}"
MAX_BYTES = 16_000
MAX_STREAMS = 8
IDLE_SECONDS = 15
_NO_STORE = {"Cache-Control": "no-store"}


def _error(status: int, code: str) -> JSONResponse:
    return JSONResponse({"error": code}, status, headers=_NO_STORE)


def _names(value: str) -> tuple[str, ...]:
    """Accept a bounded list of names, never instructions or a document."""
    if len(value) > 4096:
        return ()
    names = unquote(value).splitlines()[:8]
    return tuple(
        dict.fromkeys(
            word
            for name in names
            for word in name.split()[:3]
            if re.fullmatch(r"[^\W\d_][^\W\d_'-]*([’'-][^\W\d_]+)*", word)
            and 2 <= len(word) <= 48
        )
    )


@dataclass
class _Stream:
    mic: listener.Listener
    updated: float
    seq: int = 0


class Listeners:
    """Protect against reordered packets and abandoned tabs, including private chats."""

    def __init__(self, ready: Callable[[], bool]):
        self.ready = ready
        self.lock = threading.Lock()
        self.streams: dict[tuple[int, str], _Stream] = {}
        self.closed: dict[tuple[int, str], float] = {}
        self.timer: threading.Timer | None = None

    def _forget(self, key: tuple[int, str]):
        stream = self.streams.pop(key, None)
        if stream:
            stream.mic.cancel()
        # A stop can beat a cancelled first request to the server.
        if len(self.closed) >= 128:
            self.closed.pop(next(iter(self.closed)))
        self.closed[key] = time.monotonic()

    def stop(self, stream_id: str):
        with self.lock:
            self._forget((id(volatile.current.get()), stream_id))

    def clear(self, privacy: volatile.Privacy | None = None):
        """Drop one private conversation, or all inputs on off/shutdown."""
        with self.lock:
            for key in tuple(self.streams):
                if privacy is None or key[0] == id(privacy):
                    self._forget(key)
            # The private bearer token is already invalidated. No further
            # requests can enter this scope, so its tombstones can go as well.
            for key in tuple(self.closed):
                if privacy is None or key[0] == id(privacy):
                    del self.closed[key]
            if not self.streams and self.timer:
                self.timer.cancel()
                self.timer = None

    def _schedule(self):
        if self.streams and not self.timer:
            self.timer = threading.Timer(IDLE_SECONDS, self._expire)
            self.timer.daemon = True
            self.timer.start()

    def _expire(self):
        with self.lock:
            if threading.current_thread() is not self.timer:
                return
            self.timer = None
            cutoff = time.monotonic() - IDLE_SECONDS
            for key, stream in tuple(self.streams.items()):
                if stream.updated <= cutoff:
                    self._forget(key)
            self._schedule()

    def feed(self, stream_id, seq, mode, pcm, finish, names):
        key = (id(volatile.current.get()), stream_id)
        # The shared lock covers a few CPU-only detector frames. MLX work is
        # queued, never awaited, while the lock is held.
        with self.lock:
            if not self.ready():
                self._forget(key)
                return _error(409, "voice_off")
            now = time.monotonic()
            stream = self.streams.get(key)
            if stream is None:
                if seq or now - self.closed.get(key, -IDLE_SECONDS) < IDLE_SECONDS:
                    return _error(409, "stale")
                if len(self.streams) >= MAX_STREAMS:
                    return _error(429, "busy")
                try:
                    mic = listener.Listener(mode)
                except Exception:  # noqa: BLE001 - optional native detector fallback
                    return _error(503, "unavailable")
                stream = self.streams[key] = _Stream(mic, now)
                self._schedule()
            if (
                seq != stream.seq
                or stream.mic.mode != mode
                or now - stream.updated >= IDLE_SECONDS
            ):
                self._forget(key)
                return _error(409, "stale")
            stream.updated = now
            stream.seq += 1
            if names is not None:
                stream.mic.set_vocabulary(names)
            try:
                result = stream.mic.feed(pcm, finish=finish)
            except OverflowError:
                self._forget(key)
                return _error(413, "too_large")
            except Exception:  # noqa: BLE001 - optional native detector fallback
                self._forget(key)
                return _error(503, "unavailable")
            return JSONResponse(result, headers=_NO_STORE)


def install(app: FastAPI, *, prefix: str, ready: Callable[[], bool]) -> Listeners:
    listeners = Listeners(ready)
    path = prefix + "/voice/listen/{stream_id}"

    @app.post(path)
    async def listen(
        request: Request, stream_id: str, seq: int, mode: str, finish: bool = False
    ):
        if (
            seq < 0
            or mode not in {"handsfree", "hold"}
            or not re.fullmatch(ID, stream_id)
        ):
            return _error(422, "invalid")
        audio = bytearray()
        async for chunk in request.stream():
            if len(audio) + len(chunk) > MAX_BYTES:
                listeners.stop(stream_id)
                return _error(413, "too_large")
            audio.extend(chunk)
        if len(audio) % 2:
            listeners.stop(stream_id)
            return _error(422, "invalid")
        header = request.headers.get("x-splash-vocabulary")
        names = _names(header) if header is not None else None
        return await asyncio.to_thread(
            listeners.feed, stream_id, seq, mode, bytes(audio), finish, names
        )

    @app.delete(path, status_code=204)
    def stop(stream_id: str):
        if re.fullmatch(ID, stream_id):
            listeners.stop(stream_id)
        return Response(status_code=204, headers=_NO_STORE)

    return listeners
