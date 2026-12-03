"""The calls the web app's screens use (`web/API.md`, version v0), and the web app
itself.

`create_app` makes the app; `python -m assistant.api` serves it. At start-up it keeps
the model loaded, warms it up for the status call (`ModelStatus`), starts the door to
the outside servers (mail is read through it), and has the model read ahead the part
every request begins with. At shutdown it stops the turns still running, so each is
recorded as stopped. The scheduler, the background jobs and the file reader are not
started here.

When the built web app is there (`web_dist`), its files are served at `/`, and any
other `GET` outside `/v0` gets its `index.html`: the app routes in the browser.

Only pages this server served reach it (`LocalOnly`): the conversations hold the
user's mail and calendar, and a browser on this Mac carries any website's requests to
the loopback address.
"""

import asyncio
import importlib.metadata
import json
import logging
import os
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

import httpx
from fastapi import FastAPI, Query, Request, Response
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import FileResponse, JSONResponse
from fastapi.sse import EventSourceResponse, format_sse_event
from pydantic import BaseModel
from starlette.datastructures import Headers
from starlette.exceptions import HTTPException
from starlette.types import ASGIApp, Receive, Scope, Send

from assistant import mcp
from assistant.agent import engine
from assistant.api import runs
from assistant.conversations import store as conversations
from assistant.models import gateway
from assistant.storage import APP_DB_PATH

log = logging.getLogger(__name__)

VERSION = importlib.metadata.version("assistant")
API = "/v0"
WEB_DIST_ENV = "ASSISTANT_WEB_DIST"
# The least time between two warm-ups while the model is unreachable.
HEAL_SECONDS = 10.0
# The names a browser on this Mac reaches the server by.
LOCAL_HOSTS = ("127.0.0.1", "localhost")


def _default_dist() -> Path:
    """`ASSISTANT_WEB_DIST`, else the repository's `web/dist`."""
    named = os.environ.get(WEB_DIST_ENV)
    return Path(named) if named else Path(__file__).resolve().parents[3] / "web/dist"


class ModelStatus:
    """Is the model ready: "waking" while the start-up warm-up runs, then "ready" or
    "unreachable" by how it went. While it is unreachable, reading it starts one more
    warm-up in the background, at most one every `HEAL_SECONDS`, so it heals by
    itself."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._state = "waking"
        self._warming = False
        self._tried_at = 0.0

    def warm_up(self) -> None:
        """Start a warm-up on a thread of its own."""
        with self._lock:
            self._warming, self._tried_at = True, time.monotonic()
        self._start()

    def _start(self) -> None:
        threading.Thread(target=self._warm, name="model-status", daemon=True).start()

    def _warm(self) -> None:
        state = "ready"
        try:
            gateway.warm()
        except (httpx.HTTPError, ValueError) as exc:
            log.warning("the model did not load: %s", exc)
            state = "unreachable"
        except Exception:
            log.exception("the model warm-up failed")
            state = "unreachable"
        with self._lock:
            self._state, self._warming = state, False

    def read(self) -> str:
        with self._lock:
            state = self._state
            heal = (
                state == "unreachable"
                and not self._warming
                and time.monotonic() - self._tried_at >= HEAL_SECONDS
            )
            if heal:  # decided and claimed at once: two calls never start two
                self._warming, self._tried_at = True, time.monotonic()
        if heal:
            self._start()
        return state


class LocalOnly:
    """Refuse (403) a request that a page of another website sent through the user's
    browser. Listening on the loopback address keeps other machines out, not other
    websites: a browser on this Mac sends there whatever a page asks it to.

    Two checks, on every request. Its `Host` names this Mac (`LOCAL_HOSTS`): a
    website that points a name of its own at 127.0.0.1, to be read as if it were this
    app, is turned away. And when the browser says which page sent it (`Origin`, on
    every request that changes something), that page is one this server served: the
    origin is the host the request came to. A request with no `Origin` (the address
    bar, a command line) passes the second check."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and not _local(Headers(scope=scope)):
            refused = JSONResponse({"error": "forbidden"}, status_code=403)
            await refused(scope, receive, send)
            return
        await self.app(scope, receive, send)


def _local(headers: Headers) -> bool:
    host = headers.get("host", "")
    return host.split(":")[0] in LOCAL_HOSTS and headers.get("origin") in (
        None,
        f"http://{host}",
    )


def _open_door() -> None:
    """Start the door to the outside servers (`mcp.start`), as every surface does when
    it starts: mail is read through it. Each problem of its settings is logged. It
    returns at once and never raises."""
    try:
        for problem in mcp.start():
            log.warning("%s", problem)
    except Exception:
        log.exception("the door to the outside servers could not start")


def _read_ahead(thread_id: str | None, db_path: Path) -> None:
    """Have the model read ahead, on a thread of its own, with a web turn's settings:
    the part every request begins with (`thread_id` None), or that thread's next
    request. A failure is logged."""

    def read() -> None:
        try:
            engine.read_ahead(thread_id, settings=runs.settings(), db_path=db_path)
        except Exception:
            log.exception("reading ahead failed")

    threading.Thread(target=read, name="read-ahead", daemon=True).start()


def _page(dist: Path, path: str) -> Path | None:
    """The file of the built web app at `path`, else its `index.html`; None when there
    is no built web app."""
    if not dist.is_dir():
        return None
    root = dist.resolve()
    wanted = (root / path.lstrip("/")).resolve()
    if wanted.is_relative_to(root) and wanted.is_file():
        return wanted
    index = root / "index.html"
    return index if index.is_file() else None


def _not_found() -> JSONResponse:
    return JSONResponse({"error": "not_found"}, status_code=404)


def _stream(run: runs.Run, after: int) -> EventSourceResponse:
    """A turn's stream from the message after the first `after`, with a comment line
    after each silence."""

    async def lines():
        async for message in run.read(after):
            if message is None:
                yield format_sse_event(comment="waiting")
            else:
                yield format_sse_event(
                    data_str=json.dumps(message.data, ensure_ascii=False),
                    event=message.event,
                    id=str(message.id),
                )

    return EventSourceResponse(
        lines(), headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    )


class NewMessage(BaseModel):
    text: str
    client_id: str


def create_app(*, db_path: Path = APP_DB_PATH, web_dist: Path | None = None) -> FastAPI:
    """The app. Every call that reads or writes conversations uses `db_path`; the
    built web app is served from `web_dist` (default: `_default_dist`) when that
    folder exists."""
    dist = web_dist if web_dist is not None else _default_dist()
    live = runs.Runs(db_path)
    status = ModelStatus()

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        gateway.keep_loaded()
        status.warm_up()
        _open_door()  # before the read-ahead: the menu read ahead holds its tools
        _read_ahead(None, db_path)
        yield
        await asyncio.to_thread(live.stop_all)

    app = FastAPI(title="assistant", version=VERSION, lifespan=lifespan)
    app.add_middleware(LocalOnly)

    def chat(thread_id: str) -> conversations.Thread | None:
        """The thread, when it exists and is not deleted."""
        thread = conversations.get_thread(thread_id, db_path=db_path)
        return thread if thread is not None and thread.status != "deleted" else None

    def turns(thread_id: str) -> list[dict]:
        """The thread's turns as the screen reads them back (`engine.turns`). A turn
        that is waiting on a question (a tool that asks before it changes something)
        reads as stopped with ``needs_decision``, as its stream ended: step 1 can not
        show the question. It is the thread's last turn, until the next message."""
        found = engine.turns(thread_id, db_path=db_path)
        if found and engine.pending_approval(thread_id, db_path=db_path) is not None:
            found[-1]["stopped"] = "needs_decision"
        return found

    @app.get(f"{API}/status")
    def get_status() -> dict:
        return {"model": status.read(), "version": VERSION}

    @app.get(f"{API}/threads")
    def list_threads() -> dict:
        return {
            "threads": [
                {
                    "thread_id": thread.thread_id,
                    "title": thread.title,
                    "last_message_at": thread.last_message_at,
                    "running": live.running(thread.thread_id),
                }
                for thread in conversations.list_threads(db_path=db_path)
            ]
        }

    @app.post(f"{API}/threads", status_code=201)
    def new_thread() -> dict:
        return {"thread_id": conversations.create_thread(db_path=db_path)}

    @app.get(f"{API}/threads/{{thread_id}}")
    def get_thread(thread_id: str):
        thread = chat(thread_id)
        if thread is None:
            return _not_found()
        running = live.running(thread_id)
        if not running:  # a read-ahead would wait on the turn's own calls
            _read_ahead(thread_id, db_path)
        return {
            "thread_id": thread_id,
            "title": thread.title,
            "turns": turns(thread_id),
            "running": running,
        }

    @app.post(f"{API}/threads/{{thread_id}}/messages")
    def send(thread_id: str, message: NewMessage):
        text = message.text.strip()
        if not text:
            return JSONResponse({"error": "empty"}, status_code=422)
        if chat(thread_id) is None:
            return _not_found()
        run = live.start(thread_id, text, message.client_id)
        if run is None:
            return JSONResponse({"error": "busy"}, status_code=409)
        return _stream(run, 0)

    @app.get(f"{API}/threads/{{thread_id}}/events")
    def join(thread_id: str, after: Annotated[int, Query(ge=0)] = 0):
        run = live.get(thread_id)
        if run is None:
            return Response(status_code=204)
        return _stream(run, after)

    @app.post(f"{API}/prepare", status_code=204)
    def prepare() -> None:
        """The new-chat screen is open: have the model read, while nobody waits, what
        a new chat begins with, so its first word comes sooner. Not while a turn runs:
        the model answers one thing at a time."""
        if not live.any_running():
            _read_ahead(None, db_path)

    @app.post(f"{API}/threads/{{thread_id}}/stop")
    def stop(thread_id: str) -> dict:
        return {"stopped": live.stop(thread_id)}

    @app.exception_handler(HTTPException)
    async def page_or_error(request: Request, exc: HTTPException) -> Response:
        """A `GET` outside the calls that matches no route gets the web app's page.
        The browser asks again before it reuses a copy, so a new build is seen at
        once."""
        path = request.url.path
        outside = path != API and not path.startswith(f"{API}/")
        if exc.status_code == 404 and request.method == "GET" and outside:
            page = _page(dist, path)
            if page is not None:
                return FileResponse(page, headers={"Cache-Control": "no-cache"})
        return await http_exception_handler(request, exc)

    return app
