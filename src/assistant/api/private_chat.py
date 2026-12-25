"""Per-tab private conversations. No browser cookies, URLs or profile rows.

A bearer token lives only in the tab and this process. Every private request,
including uploads and media fetches, is scoped before it reaches the regular
chat endpoints. A stale token must never fall through to the normal profile.
"""

import asyncio
import logging
import os
import re
import secrets
import shutil
import threading
import time
from collections.abc import Callable
from contextvars import ContextVar
from pathlib import Path

from fastapi import FastAPI, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, StrictBool
from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from assistant import volatile
from assistant.api import listen, runs
from assistant.conversations import store
from assistant.media import jobs
from assistant.tools import pictures, videos

log = logging.getLogger(__name__)
IDLE_SECONDS = 30 * 60
HEADER = "x-splash-private"
_current: ContextVar["Session | None"] = ContextVar("private_session", default=None)


def current():
    return _current.get()


class Access(BaseModel):
    knowledge: StrictBool


class Session:
    def __init__(
        self,
        root: Path,
        live: runs.Runs,
        worker: jobs.Worker | None,
        can_draw: bool,
        enabled: Callable[[], bool],
        clear_voice: Callable[[volatile.Privacy], None] | None = None,
    ):
        self.clear_voice = clear_voice
        folder = root / f"{os.getpid()}-{secrets.token_hex(16)}"
        folder.mkdir(parents=True, mode=0o700)
        self.privacy = volatile.Privacy(folder)
        self.path = volatile.PrivatePath.open_session(folder)
        self.live = runs.Runs(
            self.path,
            speaking=live.speaking,
            away=live.away,
            turn_settings=live.turn_settings,
        )
        self.worker = None
        self.touched = time.monotonic()
        self.enabled = enabled
        self.spoken: set[str] = set()
        self.users = 0
        self.lock = threading.Lock()
        self.ending = False
        self.closed = False
        self.cleaned = threading.Event()
        self.media = {}
        try:
            self.thread_id = store.create_thread(db_path=self.path)
            if worker is not None:
                self.worker = jobs.Worker(
                    worker.engine,
                    worker.video,
                    db_path=self.path,
                    keeper=worker.keeper,
                    hold=lambda job: self.live.job_held(job.thread_id, job.id),
                )
                if worker.engine:
                    self.media.update(
                        (t.name, t)
                        for t in pictures.tools(self.worker, can_draw=can_draw)
                    )
                if worker.video:
                    self.media.update((t.name, t) for t in videos.tools(self.worker))
                scope = volatile.current.set(self.privacy)
                try:
                    self.worker.start()
                finally:
                    volatile.current.reset(scope)
        except BaseException:
            self.path.end()
            shutil.rmtree(folder, ignore_errors=True)
            raise

    def allows(self, method: str, path: str) -> bool:
        if path == "/v0/private":
            return method in {"PATCH", "DELETE"}
        if method == "GET" and path in {
            "/v0/status",
            "/v0/settings",
            "/v0/voice",
            "/v0/features",
        }:
            return True
        if method == "POST" and path in {"/v0/voice/transcribe", "/v0/voice/timings"}:
            return True
        if method in {"POST", "DELETE"} and re.fullmatch(
            "/v0/voice/listen/" + listen.ID, path
        ):
            return True
        base = "/v0/threads/" + self.thread_id
        if method == "GET":
            return path in {base, base + "/events", base + "/speech"} or bool(
                re.fullmatch(
                    base + r"/attachments/[a-zA-Z0-9_-]+|/v0/jobs/[a-zA-Z0-9_-]+", path
                )
            )
        if method == "POST":
            return path in {
                base + "/messages",
                base + "/attachments",
                base + "/stop",
                base + "/take-back",
                base + "/speech/played",
            } or bool(
                re.fullmatch(
                    base + r"/decisions/[^/]+|" + base + r"/changes/[^/]+/undo"
                    r"|/v0/jobs/[a-zA-Z0-9_-]+/(cancel|speech)",
                    path,
                )
            )
        return False

    def prepare(self):
        tools = self.media
        if not self.enabled():
            tools = {k: t for k, t in self.media.items() if t.source != pictures.SOURCE}
            tools.update((t.name, t) for t in pictures.switched_off())
        self.privacy.media = tools

    def close(self):
        # Stop publishing immediately. A streaming request can still be
        # unwinding, so the last reader also participates in cleanup.
        self.live.stop_all()
        if self.worker:
            self.worker.stop()
        with self.lock:
            self.ending = True
        self.release()
        self.cleaned.wait(4)

    def release(self, *, request=False):
        with self.lock:
            if request:
                self.users -= 1
            if not self.ending or self.users or self.closed:
                return
            self.closed = True
        # Wait off the event loop. A renderer or transcription may still be
        # leaving its subprocess after the ordinary shutdown grace period.
        threading.Thread(
            target=self._dispose, name="private-dispose", daemon=True
        ).start()

    def _dispose(self):
        if self.clear_voice:
            self.clear_voice(self.privacy)
        self.live.stop_all()
        if self.worker:
            self.worker.wait_stopped()
        while not self.live.settle(self.thread_id):
            self.live.stop(self.thread_id)
        self.live.release(self.thread_id, gone=True)
        self.path.end()
        self.privacy.media.clear()
        self.media.clear()
        self.privacy.failed_fetches.clear()
        self.privacy.texts.clear()
        for delay in (0, 0.1, 0.5, 2, 10, 60):
            if delay:
                time.sleep(delay)
            try:
                shutil.rmtree(self.privacy.folder)
            except FileNotFoundError:
                if self.privacy.folder.exists():
                    continue
            except OSError:
                continue
            self.cleaned.set()
            return
        log.error("Could not remove private scratch. Retry at startup.")


class Sessions:
    def __init__(
        self,
        db_path: Path,
        live: runs.Runs,
        worker: jobs.Worker | None,
        can_draw: bool,
        enabled: Callable[[], bool],
    ):
        self.root = db_path.parent / ".private"
        self.args = live, worker, can_draw, enabled
        self.items: dict[str, Session] = {}
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.reaper = threading.Thread(
            target=self._reap, daemon=True, name="private-cleanup"
        )

    def any_running(self):
        with self.lock:
            return any(s.live.any_running() for s in self.items.values())

    def start(self):
        # An interrupted process leaves no transcript. Clean its owned
        # binary scratch before accepting requests. Leave live servers alone.
        if self.root.is_symlink():
            raise RuntimeError("Private scratch cannot be a symlink")
        if self.root.is_dir():
            for d in self.root.iterdir():
                match = re.fullmatch(r"([1-9][0-9]{0,8})-[0-9a-f]{32}", d.name)
                if match and d.is_dir() and not d.is_symlink():
                    try:
                        os.kill(int(match[1]), 0)
                    except ProcessLookupError:
                        shutil.rmtree(d)
                    except PermissionError:
                        pass
        self.reaper.start()

    def _reap(self):
        while not self.stop.wait(30):
            self.expire()

    def expire(self):
        with self.lock:
            expired = [
                k
                for k, s in self.items.items()
                if time.monotonic() - s.touched >= IDLE_SECONDS
            ]
            sessions = [self.items.pop(k) for k in expired]
        for session in sessions:
            try:
                session.close()
            except OSError:
                log.error("Could not remove private scratch. Retry at startup.")

    def shutdown(self):
        self.stop.set()
        if self.reaper.is_alive():
            self.reaper.join()
        with self.lock:
            sessions = list(self.items.values())
            self.items.clear()
        for session in sessions:
            session.close()

    def install(self, app: FastAPI, *, clear_voice=None):
        app.add_middleware(PrivateScope, sessions=self)

        @app.post("/v0/private", status_code=201)
        def begin():
            with self.lock:
                if len(self.items) >= 8 or self.stop.is_set():
                    return JSONResponse({"error": "busy"}, status_code=409)
                token = secrets.token_urlsafe(32)
                s = Session(self.root, *self.args, clear_voice=clear_voice)
                self.items[token] = s
            return JSONResponse(
                {"thread_id": s.thread_id, "token": token},
                status_code=201,
                headers={"Cache-Control": "no-store"},
            )

        @app.patch("/v0/private", status_code=204)
        def access(body: Access):
            s = current()
            if s.live.running(s.thread_id):
                return JSONResponse({"error": "busy"}, status_code=409)
            s.privacy.knowledge = body.knowledge
            return Response(status_code=204)

        @app.delete("/v0/private", status_code=204)
        def end():
            s = current()
            with self.lock:
                for token, session in self.items.items():
                    if s is session:
                        del self.items[token]
                        break
                else:
                    return Response(status_code=204)
            s.close()
            # Concurrent uploads and streaming readers may still hold a lease.
            # Do not acknowledge clean disposal until the last one has left.
            if not s.cleaned.is_set():
                return JSONResponse({"error": "cleanup_pending"}, status_code=503)
            return Response(status_code=204)


class PrivateScope:
    def __init__(self, app: ASGIApp, sessions: Sessions):
        self.app, self.sessions = app, sessions

    async def __call__(self, scope: Scope, receive: Receive, send: Send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        path, method = scope["path"], scope["method"]
        token = Headers(scope=scope).get(HEADER)
        if token is None and not (
            path.rstrip("/") == "/v0/private" and method in {"DELETE", "PATCH"}
        ):
            return await self.app(scope, receive, send)
        expired = None
        ending = method == "DELETE" and path == "/v0/private"
        with self.sessions.lock:
            s = self.sessions.items.get(token)
            if s and time.monotonic() - s.touched >= IDLE_SECONDS:
                expired = self.sessions.items.pop(token)
                s = None
            if s and s.allows(method, path):
                # Capture polls, including silent ones, must not keep the
                # private session alive. A submitted message counts as activity.
                if method in {"POST", "PATCH"} and not path.startswith(
                    "/v0/voice/listen/"
                ):
                    s.touched = time.monotonic()
                if not ending:
                    with s.lock:
                        s.users += 1
            elif s:
                s = False
        if expired:
            await asyncio.to_thread(expired.close)
        if not s:
            error = JSONResponse(
                {"error": "expired" if s is None else "private"},
                status_code=410 if s is None else 403,
                headers={"Cache-Control": "no-store"},
            )
            return await error(scope, receive, send)
        access = volatile.current.set(s.privacy)
        handle = _current.set(s)

        async def reply(message: Message):
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message)["Cache-Control"] = "no-store"
            await send(message)

        try:
            s.prepare()
            await self.app(scope, receive, reply)
        finally:
            _current.reset(handle)
            volatile.current.reset(access)
            if not ending:
                s.release(request=True)
