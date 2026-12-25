"""The calls the web app's screens use (`web/API.md`, version v0), and the web app
itself.

`create_app` makes the app; `python -m assistant.api` serves it. At start-up it starts
the model, which the status call follows (`ModelStatus`), starts the door to the outside
servers (mail is read through it), brings the copy of the mail up to date
in the background (`_sync_mail`), has the model read what every chat begins with
(`agent.reading`), and starts the two sweeps that save chats to memory: idle chats are
retired, retired chats are harvested (`_sweeps`). The same scheduler checks for
timed reminders independently of open browser windows. At shutdown it stops the
sweeps and the turns still running, so each turn is recorded as stopped. Scheduled
model jobs stay off. Processed, unpinned chats expire after 30 idle days.

A space is made in Knowledge by hand (`POST /v0/apps/knowledge/spaces`), and a file is
added to it by hand (`POST /v0/apps/knowledge/files`, one of
`FILE_KINDS`, at most `MAX_FILE_BYTES`): it is handed to the ingestion front door
(`ingest.ingest`), and read in stages by the file reader (`ingest.start_worker`), which
the app starts at start-up and stops at shutdown. The front door, the reader and
Knowledge's list all keep files in the default places (`storage.APP_DB_PATH`, the
knowledge index, `ingest.blobs.store`), whatever `db_path` the app is made with.

Settings keeps, in `SETTINGS_FILE` beside the database, which answers the page has read
aloud (`SPOKEN_REPLIES`) and the voice they are read in (`VOICE_SETTINGS`, one of what
the speech engine offers), and signs the outside servers of this copy's connections
settings in and out (`Connections`).

Voice and pictures are each switched on and off while the app runs (`/v0/features`):
a feature the machine file installs starts off until the person switches it on, and
the switch is kept in the same file (`SWITCHES`). A switch waits for a moment when no
turn runs.

A message can carry pictures: each is uploaded to its chat first
(`/v0/threads/{id}/attachments`, at most `MAX_ATTACHMENT_BYTES`, kept beside the
database by `attachments`), then named by its id in the message (at most
`MAX_ATTACHMENTS`). The model is sent them when it sees pictures (`gateway.takes`); when
it does not, the turn says so (`engine.UNSUPPORTED`).

With a picture engine (the machine file's `[pictures]`) and pictures switched on, the
model can make a picture: the turn that asks starts a job and ends at once, the app's
one worker draws the jobs one after another, and a done job's picture is a file of its
chat (`media_jobs`). The worker runs while the app runs, whatever the switch: switched
off, a stand-in takes the tool's place on the menu (`picture_tools.switched_off`), and
the pictures already asked for are still drawn. A job starts only once the turn that
asked for it has ended and the chat's answer is no longer being spoken
(`runs.Runs.job_held`; the page says when it finished playing an answer,
`/v0/threads/{id}/speech/played`). Once a job ended done or failed, what Splash says of
it is recorded in its chat (`engine.add_said`), and read aloud when the page asks
(`/v0/jobs/{id}/speech`). A turn read back carries the jobs made in it (`/v0/jobs/{id}`
reads one, and cancels it). At start-up the jobs an earlier run left unfinished are
failed.

With a video engine (the machine file's `[video]`) the model can ask for a video, always
asking first (`tools.videos`); the same worker makes it. While a video is made Splash is
away (`media.keeper.Keeper`): the door closes (a new message and a decision's answer are
refused with `409 {"error": "away"}`, and the sweeps, the mail sync, the model's
read-ahead and its warm-ups skip their turn), the running turns end, then the model and
the voice are put away; all of it comes back when the video ends in any way. `GET
/v0/status` says while it is (`away`). A chat's file is read in pieces too (`Range`), as
a video player seeks.

When the built web app is there (`web_dist`), its files are served at `/`, and any
other `GET` outside `/v0` gets its `index.html`: the app routes in the browser.

Only pages this server served reach it (`LocalOnly`): the conversations hold the
user's mail and calendar, and a browser on this Mac carries any website's requests to
the loopback address.

The page owns the screen: a message may say what is on it (its `screen`, kept with the
turn, `agent.snapshot`), and each app offers its items to the page through its provider
(`assistant.apps.PROVIDERS`: `/v0/apps`, `/v0/apps/{app}/items`, an item, a change by
hand, which leaves a quiet line in the chat it names). The questions waiting across
chats are `/v0/waiting`. At start-up the screen state an older version kept with each
chat is dropped once (`conversations.drop_screen_state`). The copy of the mail
(`assistant.mail_copy`) is brought up to date when the app starts, every
`MAIL_SYNC_MINUTES` on the sweeps' scheduler, and after a change (`_sync_mail`).

Voice is off unless the machine file installs it (`[voice]`) and the person switches
it on: then the speech engines that are installed are loaded in the background
(`voice.load`; switched off, `voice.unload` stops all speaking and gives their memory
back), a clip the page recorded is turned into words (`/v0/voice/transcribe`), and the
answer to a spoken message is read aloud on a stream of its own
(`/v0/threads/{id}/speech`) while the turn streams as a typed message's does, in the
voice saved when the turn started. The saved voice can be heard on its own
(`/v0/voice/preview`). Each of these needs the engines loaded (`voice.state` ready).
The page's stopwatch of each spoken turn is appended to `TIMINGS_FILE`, beside the
database.
"""

import asyncio
import base64
import binascii
import importlib.metadata
import json
import logging
import os
import re
import tempfile
import threading
import time
import urllib.parse
from collections.abc import Callable
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Annotated

import httpx
from apscheduler.schedulers.background import BackgroundScheduler
from fastapi import Body, FastAPI, Query, Request, Response
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import FileResponse, JSONResponse
from fastapi.sse import EventSourceResponse, format_sse_event
from pydantic import BaseModel, ConfigDict, StrictBool, StrictFloat
from starlette.datastructures import FormData, Headers, UploadFile
from starlette.exceptions import HTTPException
from starlette.formparsers import MultiPartException, MultiPartParser
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from assistant import (
    app_view,
    apps,
    clock,
    ingest,
    knowledge_view,
    mail_copy,
    mcp,
    meeting,
    owner,
    volatile,
)
from assistant import voice as speech_engines
from assistant.agent import changes, engine, reading, snapshot
from assistant.api import (
    aloud,
    labels,
    listen,
    private_chat,
    profile,
    runs,
    storage_management,
)
from assistant.api import meeting as meeting_routes
from assistant.api import owner as owner_routes
from assistant.api import preparation as day_preparation
from assistant.api.speech import Speech
from assistant.conversations import attachments as files
from assistant.conversations import distiller, harvest, record, retirement
from assistant.conversations import store as conversations
from assistant.ingest import blobs, documents, queue
from assistant.jobs import control, reminder_alerts
from assistant.jobs.scheduler import build_scheduler
from assistant.machine import QUALITIES, Machine, Voice
from assistant.mcp import keychain, signin
from assistant.mcp import settings as connection_settings
from assistant.mcp.keychain import KeychainProblem
from assistant.mcp.settings import Server
from assistant.media import jobs as media_jobs
from assistant.media.keeper import Keeper
from assistant.models import gateway
from assistant.storage import APP_DB_PATH
from assistant.today import calendar_watch, chat_context, daily
from assistant.today import routes as day_routes
from assistant.tools import memory_actions, registry
from assistant.tools import pictures as picture_tools
from assistant.tools import videos as video_tools

log = logging.getLogger(__name__)

VERSION = importlib.metadata.version("assistant")
API = "/v0"
WEB_DIST_ENV = "ASSISTANT_WEB_DIST"
# The least time between two warm-ups while the model could not start.
HEAL_SECONDS = 10.0
# The names a browser on this Mac reaches the server by.
LOCAL_HOSTS = ("127.0.0.1", "localhost")
MAIL_SYNC_MINUTES = 3  # how often the copy of the mail is brought up to date
# How long a save the person asked for waits out chat turns that take the model from it
# (`gateway.Preempted`), from the request on.
SAVE_WAIT_SECONDS = 30 * 60
MAX_CLIP_BYTES = 10 * 1024 * 1024  # the largest clip `/v0/voice/transcribe` takes
MAX_ATTACHMENT_BYTES = 5 * 1024 * 1024  # the largest file a message can carry
MAX_ATTACHMENTS = 4  # the most files one message can carry
MAX_FILE_BYTES = 20 * 1024 * 1024  # the largest file Knowledge takes
MOST_FILE_TEXT = knowledge_view.MOST_FILE_TEXT
# The kinds of file Knowledge takes, by the end of their name: those the file reader has
# been offered to read since it was built (Docling reads more, some with engines and
# models of their own).
FILE_KINDS = (".pdf", ".md", ".txt")
# What the form around the one file may add to its bytes, at most.
FORM_ROOM = 64 * 1024
# The stopwatch of each spoken turn, one JSON line each, beside the database.
TIMINGS_FILE = "voice-timings.jsonl"
# What was chosen in Settings (`{"spoken_replies", "voice", "voice_style", "voice_pace",
# "voice_on", "pictures_on", "picture_quality"}`), beside the database.
SETTINGS_FILE = "settings.json"
# Each feature switched on and off (`/v0/features`), and its switch in `SETTINGS_FILE`:
# true or false, false when missing.
SWITCHES = {"voice": "voice_on", "pictures": "pictures_on"}
# Which answers the page has read aloud: those to a spoken message (the default), all,
# or none. The page applies it when it sends a message.
SPOKEN_REPLIES = ("spoken", "always", "never")
# The voice an answer is read aloud in: a voice, a style and a pace (None: the voice's
# own), each one of those the speech engine offers (`tts.choices`); their defaults are
# the installed voice's (`_voice_defaults`).
VOICE_SETTINGS = ("voice", "voice_style", "voice_pace")
# What a Mac with no machine file runs: no pictures, no video, no voice.
NO_MACHINE_FILE = Machine()
# What the voice preview (`/v0/voice/preview`) says.
PREVIEW_LINE = "Hi, I'm Splash. This is how I sound, and this is how fast I talk."
# How long what Splash says of an ended job (`/v0/jobs/{id}/speech`) waits for the voice
# put away while the job was made to be loaded again, and how often it looks.
VOICE_BACK_SECONDS = 60.0
VOICE_BACK_POLL_SECONDS = 0.25
# How often what Splash says of an ended job is tried again while a turn holds its chat
# or a question waits there (`engine.add_said`).
SAID_RETRY_SECONDS = 2.0


def _default_dist() -> Path:
    """`ASSISTANT_WEB_DIST`, else the repository's `web/dist`."""
    named = os.environ.get(WEB_DIST_ENV)
    return Path(named) if named else Path(__file__).resolve().parents[3] / "web/dist"


class ModelStatus:
    """Is the model ready: "waking" while a warm-up runs (at start-up, or after a video
    was made), then "ready", or why not: "in_use" by another Splash, "missing" from this
    Mac, or "unreachable". While it is not ready, reading it starts one more warm-up in
    the background, at most one every `HEAL_SECONDS`, so it heals by itself. Only the
    latest warm-up's outcome is kept: one begun before it ends unheard."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._state = "waking"
        self._warming = False
        self._tried_at = 0.0
        self._round = 0  # the latest warm-up's number

    def warm_up(self) -> None:
        """Start a warm-up on a thread of its own."""
        with self._lock:
            self._round += 1
            self._state, self._warming = "waking", True
            self._tried_at = time.monotonic()
            number = self._round
        self._start(number)

    def _start(self, number: int) -> None:
        threading.Thread(
            target=self._warm, args=(number,), name="model-status", daemon=True
        ).start()

    def _warm(self, number: int) -> None:
        """Start the model, on the calling thread, and keep the outcome when this is
        still the latest warm-up (`number`)."""
        state = "ready"
        try:
            gateway.warm()
        except (httpx.HTTPError, ValueError) as exc:
            log.warning("the model did not start: %s", exc)
            reason = getattr(exc, "reason", None)
            state = reason if reason in ("in_use", "missing") else "unreachable"
        except Exception:
            log.exception("the model warm-up failed")
            state = "unreachable"
        with self._lock:
            if number == self._round:
                self._state, self._warming = state, False

    def read(self, *, heal: bool = True) -> str:
        """The state; while the model could not start, one more warm-up may, unless
        `heal` is false (Splash is away: nothing is loaded)."""
        with self._lock:
            state = self._state
            heal = (
                heal
                and state not in ("ready", "waking")
                and not self._warming
                and time.monotonic() - self._tried_at >= HEAL_SECONDS
            )
            if heal:  # decided and claimed at once: two calls never start two
                self._round += 1
                self._warming, self._tried_at = True, time.monotonic()
                number = self._round
        if heal:
            self._start(number)
        return state


class LocalOnly:
    """Refuse (403) a request that a page of another website sent through the user's
    browser. Listening on the loopback address keeps other machines out, not other
    websites: a browser on this Mac sends there whatever a page asks it to.

    Three checks, on every request. Its `Host` names this Mac (`LOCAL_HOSTS`): a
    website that points a name of its own at 127.0.0.1, to be read as if it were this
    app, is turned away. When the browser says which page sent it (`Origin`, on every
    request that changes something), that page is one this server served: the origin
    is the host the request came to. And when the browser says where the request comes
    from (`Sec-Fetch-Site`, on every request a modern browser sends, reads included),
    it is this server's own page (``same-origin``) or the person (``none``: the address
    bar, a bookmark). A request with neither header (a command line) passes the last
    two."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and not _local(Headers(scope=scope)):
            refused = JSONResponse({"error": "forbidden"}, status_code=403)
            await refused(scope, receive, send)
            return
        await self.app(scope, receive, send)


class KeepsTheTop:
    """After a request that may have changed something, and before its answer goes out:
    the files of what every chat begins with are made to fit (`reading.refresh`), so
    what the person erased is in none of them once they are told it is gone.

    Not after a ``GET``, which changes nothing; not after the voice's requests, which
    come many a second and change no text, or what is read while the person speaks
    (``/ahead``), which waits for nothing; not in a private chat, of which nothing is in
    those files."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope["type"] != "http"
            or scope["method"] in ("GET", "HEAD")
            or volatile.current.get() is not None
            or _of_the_voice(scope["path"])
        ):
            await self.app(scope, receive, send)
            return
        done = False

        async def refresh() -> None:
            nonlocal done
            if not done:
                done = True
                await asyncio.to_thread(reading.refresh)

        async def answer(message: Message) -> None:
            await refresh()
            await send(message)

        try:
            await self.app(scope, receive, answer)
        finally:  # it raised: something may have been changed all the same
            await refresh()


def _of_the_voice(path: str) -> bool:
    return path.startswith((f"{API}/voice/", f"{API}/ahead")) or path.endswith(
        ("/speech", "/speech/played")
    )


def _local(headers: Headers) -> bool:
    host = headers.get("host", "")
    return (
        host.split(":")[0] in LOCAL_HOSTS
        and headers.get("origin") in (None, f"http://{host}")
        and headers.get("sec-fetch-site") in (None, "same-origin", "none")
    )


def _open_door(*, demo_mail: bool) -> None:
    """Start the door to the outside servers (`mcp.start`), as every surface does when
    it starts: mail is read through it. Each problem of its settings is logged. It
    returns at once and never raises."""
    try:
        for problem in mcp.start(demo_mail=demo_mail):
            log.warning("%s", problem)
    except Exception:
        log.exception("the door to the outside servers could not start")


def _behind(work: Callable[[], None]) -> None:
    """Run `work` on a thread of its own, now."""
    threading.Thread(target=work, name="behind", daemon=True).start()


def _sync_mail(keeper: Keeper) -> None:
    """Bring the copy of the mail up to date (`mail_copy.sync`, which never raises).
    Nothing while Splash is away (`keeper`)."""
    if keeper.away() is not None:
        log.info("the mail sync skipped: Splash is away")
        return
    mail_copy.sync()


def _signs_in(server: Server) -> bool:
    """Whether the server needs a sign-in (`mcp.signin`): a url and sign-in scopes."""
    return server.url is not None and bool(server.sign_in_scopes)


# The note of a sign-in the browser did not come back from (the wait ran out), and of
# one that did not go through while an earlier sign-in stays kept.
UNFINISHED = "The sign-in wasn't finished."
NOT_THROUGH = "The sign-in didn't go through, so the earlier one is kept."
TAKE_UP_SECONDS = 1.0  # how often a sign-in to take up looks for a moment no turn runs


class Connections:
    """The servers this copy's connections settings define (`mcp.settings.load`, read
    again at each call), as Settings lists them, and their sign-in from the page. Only
    a server the settings define is ever named: a name from a request alone reaches
    nothing, not even the Keychain. No client id, secret, token or scope name leaves
    this class.

    Each entry is `{"name", "service", "state"}`, with `"detail"` (a plain sentence)
    when the state is "problem", and `"client_kept"` when that problem is a failed
    sign-in with a client kept (it signs in again, with that client or another). The
    states: "connected", "signed_out" (a client is kept, no sign-in: it signs in from
    the page), "needs_setup" (no client kept on this Mac: the page gives the client
    with the first sign-in), "signing_in", "problem". A server that needs no sign-in
    is "connected", or "problem" while the door finds it down. While it signs in,
    `"wait_seconds"` says how long the sign-in waits for the browser at most.
    Connected with a sign-in that lacks some of what the settings ask for, the
    entry says what it can not do yet (`"lacks"`, "send email") and what a new sign-in
    asks for (`"allow"`, "sending"), in the person's words (`_lacking`). `"note"` is
    one line about the last sign-in, when it ended unfinished or did not go through
    and the state stayed what it was.

    A sign-in runs a `signin.Round` with the kept client on a thread of its own (it
    opens the browser and waits for the service's answer): any sign-in kept before
    stays kept, and in use, until the new one is granted. While no sign-in is kept, the
    page may give a client with it, which is kept first, in place of any kept before,
    as `connections login` keeps it: it stays kept however the sign-in ends. While it
    waits, the page can be opened again in the browser (`reopen`) and the sign-in
    cancelled (`cancel`), which gives back the state from before at once (signed out,
    for a client given with it). A sign-out runs `signin.logout`,
    which keeps the client: the server is then signed out, and signs in from the page
    again. What a failed sign-in said is the server's problem until the next sign-in or
    sign-out, or until it is signed in. A sign-in or a sign-out that changed what the
    Keychain holds is taken up by the door at once (`mcp.reconnect`), at a moment when
    no turn runs and no chat is held (`runs.Runs.when_idle`), so a turn never sees the
    account change under it; and either is refused while a turn runs or a chat is held
    (409 ``busy``), as a model switch is."""

    def __init__(self, turns: runs.Runs, *, desktop: bool = False) -> None:
        self._desktop = desktop
        self._lock = threading.Lock()
        self._rounds: dict[str, signin.Round] = {}
        self._problems: dict[str, str] = {}
        self._notes: dict[str, str] = {}
        self._turns = turns

    def listed(self) -> list[dict]:
        return [self._entry(server) for server in connection_settings.load()[0]]

    def _server(self, name: str) -> Server | None:
        found = connection_settings.load()[0]
        return next((server for server in found if server.name == name), None)

    def _entry(self, server: Server) -> dict:
        state, detail, kept = self._state(server)
        entry: dict = {
            "name": server.name,
            "service": server.definition.service,
            "state": state,
        }
        if detail is not None:
            entry["detail"] = detail
        if state == "problem" and kept is not None:
            entry["client_kept"] = True  # a failed sign-in: kept holds no tokens
        if state == "signing_in":
            entry["wait_seconds"] = round(signin.CALLBACK_SECONDS)
        if state == "connected" and kept is not None:
            lacks = _lacking(server, keychain.granted(kept))
            if lacks:
                entry["lacks"] = " or ".join(cannot for cannot, _ in lacks)
                entry["allow"] = lacks[0][1] if len(lacks) == 1 else _more()[1]
        with self._lock:
            note = self._notes.get(server.name)
        if note is not None and state in ("connected", "signed_out"):
            entry["note"] = note
        return entry

    def _state(self, server: Server) -> tuple[str, str | None, keychain.SignIn | None]:
        """The server's state, the problem's sentence, and the sign-in kept for it."""
        name, service = server.name, server.definition.service
        if not _signs_in(server):
            down = any(s.name == name and s.state == "down" for s in mcp.status())
            if down:
                return "problem", f"{service} can't be reached just now.", None
            return "connected", None, None
        with self._lock:
            if name in self._rounds:
                return "signing_in", None, None
            problem = self._problems.get(name)
        try:
            kept = keychain.read(name)
        except KeychainProblem as exc:
            return "problem", f"The sign-in can't be read: {exc}.", None
        if kept is not None and kept.tokens is not None:
            return "connected", None, kept
        if problem is not None:
            return "problem", problem, kept
        return ("needs_setup" if kept is None else "signed_out"), None, kept

    def _signing_in(self, name: str) -> tuple[Server | None, tuple[int, dict] | None]:
        """The server `name` that signs in; else None and the refusal."""
        server = self._server(name)
        if server is None:
            return None, (404, {"error": "not_found"})
        if not _signs_in(server):
            return None, (422, {"error": "no_sign_in"})
        return server, None

    def _idle(self) -> bool:
        """No turn runs and no chat is held, now."""
        return self._turns.when_idle(lambda: None)

    def _install_gmail(self) -> None:
        """First setup, under the same idle lock as a change of account.

        The personal app started with an empty tool registry for mail. Rebuild
        that empty hub now so the first sign-in works without a relaunch.
        """
        connection_settings.install_personal_gmail()
        mcp.stop()
        _open_door(demo_mail=False)

    def sign_in(
        self, name: str, given: tuple[str, str] | None = None
    ) -> tuple[int, dict]:
        """Start the sign-in of the server `name`: 202 and its entry. It signs in with
        the client `given` (its id and secret), kept first, when there is one, else
        with the kept client. Refused: no such server here (404), one that has no
        sign-in (422), one with no client kept and none given (400 ``client``), a
        client given while a sign-in is kept (409 ``signed_in``: nothing is written),
        one signing in already, or with a Keychain that can not be read or written
        (409), and while a turn runs or a chat is held (409 ``busy``)."""
        if self._desktop and name == signin.MAIL:
            fresh = not connection_settings.CONNECTIONS_PATH.exists()
            if fresh and given is None:
                # The button to use a previous setup copies only its app client.
                # No mailbox, token or account is imported. Consent runs again.
                if not self._idle():
                    return 409, {"error": "busy"}
                try:
                    given = keychain.previous_client(name)
                except KeychainProblem:
                    return 409, {"error": "keychain"}
                if given is None:
                    return 400, {"error": "no_saved_client"}
            if given and not re.fullmatch(
                r"[0-9]+(?:-[a-zA-Z0-9_-]+)?\.apps\.googleusercontent\.com", given[0]
            ):
                return 400, {"error": "client"}
            if fresh:
                try:
                    if not self._turns.when_idle(self._install_gmail):
                        return 409, {"error": "busy"}
                except OSError:
                    return 409, {"error": "setup"}
        server, refused = self._signing_in(name)
        if server is None:
            return refused
        if not self._idle():
            return 409, {"error": "busy"}
        with self._lock:
            if name in self._rounds:
                return 409, {"error": "signing_in"}
            try:
                kept = keychain.read(name)
            except KeychainProblem:
                return 409, {"error": "keychain"}
            if given is not None:
                if kept is not None and kept.tokens is not None:
                    return 409, {"error": "signed_in"}
                client = signin.registered(*given)
                try:
                    keychain.write(name, keychain.SignIn(client))
                except KeychainProblem:
                    return 409, {"error": "keychain"}
            elif kept is None:
                return 400, {"error": "client"}
            else:
                client = kept.client
            started = signin.Round(server, client)
            self._rounds[name] = started
            self._problems.pop(name, None)
            self._notes.pop(name, None)
        threading.Thread(
            target=self._sign_in, args=(started,), name=f"signin-{name}", daemon=True
        ).start()
        return 202, self._entry(server)

    def _sign_in(self, started: signin.Round) -> None:
        name = started.server.name
        try:
            outcome = started.run()
        except Exception:
            log.exception("the sign-in of %s failed", name)
            outcome = signin.Outcome(False, f"{name} is not signed in.")
        still = not outcome.ok and _signed_in(name)
        with self._lock:
            if self._rounds.get(name) is started:
                del self._rounds[name]
            if started.cancelled:
                pass  # the person cancelled it: the state from before, nothing said
            elif not outcome.finished:
                self._notes[name] = UNFINISHED
            elif not outcome.ok and still:
                self._notes[name] = NOT_THROUGH
            elif not outcome.ok:
                self._problems[name] = outcome.said
        if started.changed:
            self._take_up(name)

    def reopen(self, name: str) -> tuple[int, dict]:
        """Send the browser to the sign-in page of the sign-in under way again: 200
        and the entry. Refused as a sign-in is, and when none waits on the browser
        (409 ``not_signing_in``)."""
        server, refused = self._signing_in(name)
        if server is None:
            return refused
        with self._lock:
            started = self._rounds.get(name)
        if started is None or not started.reopen():
            return 409, {"error": "not_signing_in"}
        return 200, self._entry(server)

    def cancel(self, name: str) -> tuple[int, dict]:
        """Cancel the sign-in under way: 200 and the entry, in the state from before
        it (nothing the sign-in got is kept; a client given with it stays kept, so it
        is signed out). Refused as a sign-in is, and when none is under way (409
        ``not_signing_in``)."""
        server, refused = self._signing_in(name)
        if server is None:
            return refused
        with self._lock:
            started = self._rounds.pop(name, None)
        if started is None:
            return 409, {"error": "not_signing_in"}
        started.cancel()
        return 200, self._entry(server)

    def sign_out(self, name: str) -> tuple[int, dict]:
        """Sign the server `name` out (`signin.logout`), its client kept: 200 and its
        entry. Refused as a sign-in is, and while it signs in (409)."""
        server, refused = self._signing_in(name)
        if server is None:
            return refused
        if not self._idle():
            return 409, {"error": "busy"}
        with self._lock:
            if name in self._rounds:
                return 409, {"error": "signing_in"}
        outcome = signin.logout(server, keep_client=True)
        with self._lock:
            self._problems.pop(name, None)
            self._notes.pop(name, None)
            if not outcome.ok:
                self._problems[name] = outcome.said
        self._take_up(name)
        return 200, self._entry(server)

    def _take_up(self, name: str) -> None:
        """Have the door connect to the server again with what the Keychain holds now
        (`mcp.reconnect`), at the first moment no turn runs and no chat is held: at
        once when this is one, else from a thread of its own that looks again every
        `TAKE_UP_SECONDS`. For the mail server the copy of the mailbox is erased once
        more between the two connections: until the old one is let go of, a read made
        through it is kept under the sign-in the Keychain holds now. This narrows that
        window but does not close it: a read whose answer came before the erase may
        still be kept after it, since the copy's mark follows the Keychain, not the
        connection."""
        then = mail_copy.erase if name == signin.MAIL else None

        def again() -> None:
            mcp.reconnect(name, then)

        if self._turns.when_idle(again):
            reading.refresh()  # it says whether their mail is connected
            return

        def later() -> None:
            while not self._turns.when_idle(again):
                time.sleep(TAKE_UP_SECONDS)
            reading.refresh()

        threading.Thread(target=later, name=f"take-up-{name}", daemon=True).start()


def _client_given(sent: bytes) -> tuple[str, str] | None:
    """The client's id and secret of a sign-in's body, `{"client_id", "client_secret"}`,
    each trimmed; None for any other body, or one blank once trimmed."""
    try:
        body = json.loads(sent)
    except ValueError:
        return None
    if not (isinstance(body, dict) and body.keys() == {"client_id", "client_secret"}):
        return None
    client_id, client_secret = body["client_id"], body["client_secret"]
    if not (isinstance(client_id, str) and isinstance(client_secret, str)):
        return None
    client_id, client_secret = client_id.strip(), client_secret.strip()
    return (client_id, client_secret) if client_id and client_secret else None


def _signed_in(name: str) -> bool:
    """Whether a sign-in of the server `name` is kept; False when the Keychain can not
    be read."""
    try:
        return keychain.signed_in(name)
    except KeychainProblem:
        return False


def _more() -> tuple[str, str]:
    """The words of an ability no service names: "more access"."""
    from assistant.mcp.shapers import gmail  # it reads the mail app: not at import

    return gmail.MORE


def _lacking(server: Server, granted: frozenset[str]) -> list[tuple[str, str]]:
    """What the kept sign-in of `server`, which grants `granted`, can not do of what
    the settings ask for, in the person's words: for the mail server, each of Gmail's
    abilities (`gmail.lacking`); for another, "more access" when anything asked for is
    not granted."""
    from assistant.mcp.shapers import gmail  # it reads the mail app: not at import

    if server.name == signin.MAIL:
        return gmail.lacking(server.sign_in_scopes, granted)
    return [gmail.MORE] if set(server.sign_in_scopes) - granted else []


def _offered(key: str, value: object, offered: dict) -> bool:
    """Whether `value` is one the speech engine `offered` (`tts.choices`) for the voice
    setting `key`; a pace may also be None, the voice's own."""
    if key == "voice_pace" and value is None:
        return True
    names = {
        "voice": [voice["name"] for voice in offered["voices"]],
        "voice_style": offered["styles"],
        "voice_pace": offered["paces"],
    }[key]
    return isinstance(value, str) and value in names


def _voice_defaults(installed: Voice | None) -> dict:
    """The defaults of `VOICE_SETTINGS`: the installed voice's default voice and style
    (the machine file's), at the voice's own pace; with no voice installed, those of a
    config that names none (`tts.DEFAULT_TTS`)."""
    default = (
        speech_engines.tts.DEFAULT_TTS
        if installed is None
        else speech_engines.TTSConfig(voice=installed.voice, style=installed.style)
    )
    return {
        "voice": default.voice,
        "voice_style": default.style,
        "voice_pace": default.pace,
    }


def _saved_settings(db_path: Path, offered: dict | None, voice_defaults: dict) -> dict:
    """What was chosen in Settings, from `SETTINGS_FILE` beside the database:
    `{"spoken_replies", "voice", "voice_style", "voice_pace", "voice_on", "pictures_on",
    "picture_quality"}`. Missing or unreadable choices fall back to
    `SPOKEN_REPLIES[0]`, `voice_defaults`, switches off and `media_jobs.DEFAULT_QUALITY`
    for a new picture. A file that can not be read at all uses the defaults.
    The voice's are checked against what the speech engine `offered` (`tts.choices`),
    read whether voice is switched on or not; when the app can not speak
    (`offered` None) there is nothing to check them against, and they are kept as saved
    when they are text (a pace: text or null), so a start without voice does not lose
    them."""
    path = db_path.parent / SETTINGS_FILE
    chosen = {
        "spoken_replies": SPOKEN_REPLIES[0],
        **voice_defaults,
        **dict.fromkeys(SWITCHES.values(), False),
    }
    try:
        saved = json.loads(path.read_text())
    except FileNotFoundError:
        return chosen
    except (OSError, ValueError) as exc:
        log.warning("the settings in %s could not be read: %r", path, exc)
        return chosen
    if not isinstance(saved, dict):
        log.warning("the settings in %s are not an object", path)
        return chosen
    spoken = saved.get("spoken_replies", SPOKEN_REPLIES[0])
    if spoken in SPOKEN_REPLIES:
        chosen["spoken_replies"] = spoken
    else:
        log.warning("the settings in %s: unknown spoken_replies %r", path, spoken)
    if saved.get("picture_quality") in QUALITIES:
        chosen["picture_quality"] = saved["picture_quality"]
    for key in VOICE_SETTINGS:
        value = saved.get(key, voice_defaults[key])
        if offered is not None:
            readable = _offered(key, value, offered)
        else:
            readable = isinstance(value, str) or (key == "voice_pace" and value is None)
        if readable:
            chosen[key] = value
        else:
            log.warning("the settings in %s: unknown %s %r", path, key, value)
    for preference in ("review_voice", "expressive"):
        if isinstance(saved.get(preference), bool):
            chosen[preference] = saved[preference]
    for key in SWITCHES.values():
        value = saved.get(key, False)
        if isinstance(value, bool):
            chosen[key] = value
        else:
            log.warning(
                "the settings in %s: %s is not true or false: %r", path, key, value
            )
    return chosen


def _save_settings(chosen: dict, db_path: Path) -> None:
    """Write what was chosen in Settings to `SETTINGS_FILE` beside the database, all
    at once: a reader sees the old file or the new one, never half of one."""
    path = db_path.parent / SETTINGS_FILE
    handle, name = tempfile.mkstemp(dir=path.parent, prefix=f".{SETTINGS_FILE}.")
    written = Path(name)
    try:
        with os.fdopen(handle, "w") as file:
            json.dump(chosen, file)
            file.flush()
            os.fsync(file.fileno())
        os.replace(written, path)
    except BaseException:
        written.unlink(missing_ok=True)
        raise


def _retire_idle(db_path: Path, keeper: Keeper) -> None:
    """The retirement sweep (`retirement.run_sweep`): a state change, no model call.
    Nothing while background jobs are paused or Splash is away (`keeper`); a failure
    is logged."""
    if not control.jobs_enabled():
        log.info("retirement skipped: background jobs are paused")
        return
    if keeper.away() is not None:
        log.info("retirement skipped: Splash is away")
        return
    try:
        retired = retirement.run_sweep(db_path=db_path)
        if retired:
            log.info("retired %d idle chat(s)", len(retired))
    except Exception:
        log.exception("retiring idle chats failed")


def _harvest_retired(
    db_path: Path,
    distill: harvest.Distill,
    live: runs.Runs,
    harvesting: threading.Lock,
    keeper: Keeper,
) -> None:
    """The harvest sweep (`harvest.harvest_pending`) with the app's distiller. Nothing
    while background jobs are paused, while Splash is away (`keeper`), while a web turn
    runs (the model has one slot), or while a chat is being saved on request
    (`harvesting`: the sweep begins by releasing every harvest claim, that chat's
    included). A failure is logged."""
    if not control.jobs_enabled():
        log.info("harvest skipped: background jobs are paused")
        return
    if keeper.away() is not None:
        log.info("harvest skipped: Splash is away")
        return
    if live.any_running():
        log.info("harvest skipped: a turn is running")
        return
    if not harvesting.acquire(blocking=False):
        log.info("harvest skipped: a chat is being saved")
        return
    try:
        harvested = harvest.harvest_pending(
            datetime.now(UTC), distill=distill, db_path=db_path
        )
        if harvested:
            log.info("harvested %d chat(s)", len(harvested))
    except Exception:
        log.exception("harvesting retired chats failed")
    finally:
        harvesting.release()


def _prepare_calendar(db_path: Path, keeper: Keeper) -> None:
    if control.jobs_enabled() and keeper.away() is None:
        calendar_watch.prepare(db_path, clock.local_now())


def _sweeps(
    db_path: Path,
    distill: harvest.Distill,
    live: runs.Runs,
    harvesting: threading.Lock,
    keeper: Keeper,
) -> BackgroundScheduler:
    """A scheduler, not started, that runs the two sweeps every
    `retirement.SWEEP_INTERVAL_MINUTES`, and brings the copy of the mail up to date
    every `MAIL_SYNC_MINUTES` (`_sync_mail`). Check reminders on startup and at
    short intervals, coalescing ticks missed in sleep into one check."""
    sweeps = build_scheduler()
    sweeps.add_job(
        _prepare_calendar,
        "interval",
        hours=1,
        args=[db_path, keeper],
        id="today-calendar",
        next_run_time=datetime.now(UTC),
        max_instances=1,
        coalesce=True,
        misfire_grace_time=None,
    )
    sweeps.add_job(
        _retire_idle,
        "interval",
        minutes=retirement.SWEEP_INTERVAL_MINUTES,
        args=[db_path, keeper],
        id="conversation-retirement",
    )
    sweeps.add_job(
        _harvest_retired,
        "interval",
        minutes=retirement.SWEEP_INTERVAL_MINUTES,
        args=[db_path, distill, live, harvesting, keeper],
        id="conversation-harvest",
    )
    sweeps.add_job(
        storage_management.expire,
        "interval",
        minutes=retirement.SWEEP_INTERVAL_MINUTES,
        args=[db_path, live, keeper],
        id="conversation-expiry",
        max_instances=1,
        coalesce=True,
        misfire_grace_time=None,
    )
    sweeps.add_job(
        _sync_mail,
        "interval",
        minutes=MAIL_SYNC_MINUTES,
        args=[keeper],
        id="mail-sync",
    )
    sweeps.add_job(
        reminder_alerts.poll,
        "interval",
        seconds=reminder_alerts.POLL_SECONDS,
        args=[db_path, keeper],
        id="reminder-alerts",
        next_run_time=datetime.now(UTC),
        max_instances=1,
        coalesce=True,
        misfire_grace_time=None,
    )
    return sweeps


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


def _byte_range(header: str | None, size: int) -> tuple[int, int] | str | None:
    """The one range of a file of `size` bytes that the `Range` header asks for, as its
    first and last byte: ``bytes=a-b`` (b past the end is the end), ``bytes=a-`` or
    ``bytes=-n`` (the last n). ``"unsatisfiable"`` for a range that starts past the
    end, or the last 0 bytes; None for no header, several ranges, or one it can not
    read: the whole file is sent."""
    if header is None or not header.startswith("bytes="):
        return None
    spec = header[len("bytes=") :].strip()
    start, dash, end = spec.partition("-")
    if not dash or "," in spec:
        return None
    start, end = start.strip(), end.strip()
    if not (start.isdigit() or start == "") or not (end.isdigit() or end == ""):
        return None
    if start == "":
        if end == "":
            return None
        if int(end) == 0 or size == 0:
            return "unsatisfiable"
        return max(0, size - int(end)), size - 1
    first = int(start)
    last = size - 1 if end == "" else min(int(end), size - 1)
    if first >= size:
        return "unsatisfiable"
    if last < first:
        return None
    return first, last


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


def _speech_stream(speech: Speech) -> EventSourceResponse:
    """A run's speech: an ``audio`` message per piece (`Speech.read`), then
    ``end``. However the response ends, the speech is cancelled."""

    async def lines():
        async for audio in speech.read():
            yield format_sse_event(data_str=json.dumps(audio), event="audio")
        yield format_sse_event(data_str="{}", event="end")

    class SpeechResponse(EventSourceResponse):
        async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
            try:
                await super().__call__(scope, receive, send)
            finally:
                # A client can close while send() owns a chunk. The generator
                # is suspended then, and a background task can itself be cancelled.
                speech.finish_reader()

    return SpeechResponse(
        lines(), headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    )


class Preview:
    """The voice's preview: one at a time, so a new one cancels the one before it."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._speech: Speech | None = None

    def start(self, config: speech_engines.TTSConfig, playful: bool = False) -> Speech:
        """`PREVIEW_LINE`, to be read aloud in `config`, from now."""
        if playful:
            spoken = Speech(time.monotonic(), config, request="Give a little chuckle")
            spoken.hear("delta", {"text": "Okay, that was a good one. You got me."}, 1)
            spoken.hear("done", {}, 2)
        else:
            spoken = Speech(time.monotonic(), config)
            spoken.speaker.feed(PREVIEW_LINE)
            spoken.speaker.end()
        with self._lock:
            if self._speech is not None:
                self._speech.cancel()
            self._speech = spoken
        return spoken


class NewMessage(BaseModel):
    text: str  # may be empty when the message carries a file
    client_id: str
    speak: bool = False  # Request audio output.
    voice_input: StrictBool | None = None  # Typed messages may also be read aloud.
    # it can be taken back (`runs.Runs.take_back`): a spoken message with no files
    open: StrictBool = False
    # the files it carries: ids uploaded to its chat, at most `MAX_ATTACHMENTS`
    attachments: list[str] = []
    edit: StrictBool = False
    animate: StrictBool = False
    region: tuple[StrictFloat, StrictFloat, StrictFloat, StrictFloat] | None = None
    # the texts the person pasted into it, each as it stands in `text`
    pasted: list[str] = []
    # what is on the person's screen (`snapshot.from_screen`), null for nothing open;
    # checked by the call, which also tells it from a message that has none
    screen: object = None


class Ahead(BaseModel):
    """The next message while the person is saying it: its chat (None: a new one), the
    words that are certain, and the `screen` it will carry."""

    model_config = ConfigDict(extra="forbid")

    thread_id: str | None
    text: str
    screen: dict | None


class TakeBack(BaseModel):
    client_id: str


class Timings(BaseModel):
    """The stopwatch of a spoken turn, as the page measured it on its own clock, in
    ms, from the release of the microphone unless named otherwise. Numbers and
    yes-or-no only."""

    model_config = ConfigDict(extra="forbid")

    warm: bool | None = None  # the microphone was already open at the press
    preroll_ms: float | None = None  # sound kept from before the press
    # what the browser reports for the microphone track
    noise_suppression: bool | None = None
    press_to_capture_ms: float | None = None
    held_ms: float | None = None
    release_to_words_ms: float | None = None
    release_to_agent_ms: float | None = None
    release_to_tool_ms: float | None = None
    release_to_result_ms: float | None = None
    first_partial_ms: float | None = None
    endpoint_ms: float | None = None
    interrupt_ms: float | None = None
    stt_ms: float | None = None
    release_to_first_text_ms: float | None = None
    release_to_first_audio_ms: float | None = None
    release_to_first_sound_ms: float | None = None
    first_synth_ms: float | None = None
    first_piece_ms: float | None = None  # the length of sound of the first piece
    gaps: int | None = None  # times the sound ran dry inside a sentence
    # times the sound had ended before a sentence's first piece came
    waits: int | None = None
    longest_gap_ms: float | None = None
    # the `seq` of the first piece that came late inside a sentence
    first_gap_piece: int | None = None
    first_sentence_chars: int | None = None
    output_latency_ms: float | None = None


class Answer(BaseModel):
    client_id: str | None = None
    answer: object = None  # checked by the call: anything but "yes" or "no" is a 422


# An answer to a question a change by hand waited on, by the change it ends: its quiet
# line is that change's.
_ENDS = {"send_answer": "send"}


class Act(BaseModel):
    """A change by hand of an app's item; checked by the call (a 422 for what it can
    not read)."""

    action: object = None  # one of the app's actions (`Provider.actions`)
    thread_id: object = None  # the chat the quiet line goes to, or none
    text: object = None  # the person's new words, for an action that takes them
    fields: object = None  # an item's new field values, for an edit: names to strings
    items: object = None  # other items' ids, for an action that takes them: strings
    before: object = None  # original membership when setting an item's spaces


class NewSpace(BaseModel):
    """A space made by hand in Knowledge; checked by the call and the app (a 422 for
    what they can not read)."""

    name: object = None
    description: object = None  # none is a description too
    thread_id: object = None  # the chat the quiet line goes to, or none


def _cursor(inner: str, tab: str | None, q: str | None) -> str:
    """The cursor the page is given for the next batch of a list: the app's own
    cursor, and the list it is of."""
    raw = json.dumps([inner, tab, q]).encode()
    return base64.urlsafe_b64encode(raw).decode()


def _uncursor(cursor: str, tab: str | None, q: str | None) -> str | None:
    """The app's own cursor of a cursor `_cursor` made for this list; None for any
    other."""
    try:
        inner, was_tab, was_q = json.loads(base64.urlsafe_b64decode(cursor))
    except (binascii.Error, ValueError, TypeError):
        return None
    if (was_tab, was_q) != (tab, q) or not isinstance(inner, str):
        return None
    return inner


_REFUSED: dict[type, tuple[int, str]] = {
    app_view.NotFound: (404, "not_found"),
    app_view.Unreachable: (502, "unreachable"),
    app_view.NotConnected: (409, "not_connected"),
}


def _refused(exc: Exception) -> JSONResponse:
    """How the call answers a provider's refusal (`app_view.NotFound`, ...): its word,
    and the source's own words (`detail`) when a `Conflict` or an `Unreachable` has
    them."""
    if isinstance(exc, app_view.BadRequest):
        word = exc.args[0] if exc.args else "request"
        return JSONResponse({"error": word}, status_code=422)
    if isinstance(exc, app_view.Conflict):
        status, word = 409, exc.args[0]
    else:
        status, word = _REFUSED[type(exc)]
    body = {"error": word}
    detail = getattr(exc, "detail", None)
    if detail:
        body["detail"] = detail
    return JSONResponse(body, status_code=status)


_PROVIDER_ERRORS = (
    app_view.NotFound,
    app_view.BadRequest,
    app_view.Conflict,
    app_view.Unreachable,
    app_view.NotConnected,
)


class _TooBig(MultiPartException):
    """A form past `MAX_FILE_BYTES` and `FORM_ROOM`: it is read no further."""


async def _form(request: Request) -> FormData:
    """The request's multipart form, of at most one file and one other field, read with
    a cap, as `upload` reads a picture: `_TooBig` past `MAX_FILE_BYTES` and `FORM_ROOM`,
    `MultiPartException` for a form of any other shape."""

    async def capped():
        seen = 0
        async for part in request.stream():
            seen += len(part)
            if seen > MAX_FILE_BYTES + FORM_ROOM:
                raise _TooBig("the form is too big")
            yield part

    parser = MultiPartParser(request.headers, capped(), max_files=1, max_fields=1)
    return await parser.parse()


def _file_name(given: str | None) -> str:
    """A file's name as the person named it: what follows the last ``/`` or ``\\`` (a
    path's folders are not part of it). Kept as words only, never used as a path."""
    return re.split(r"[/\\]", given or "")[-1]


def _plain(name: str) -> bool:
    """Whether `name` is plain text: no control character (a NUL among them)."""
    return not any(ord(c) < 32 or 127 <= ord(c) < 160 for c in name)


def _cut(text: str, most: int) -> str:
    """The first `most` characters of `text`, cut back to the end of its last whole
    word (cut where they end when one word is longer), with no space at the end."""
    head = text[:most]
    if not text[most].isspace():
        word_end = max(head.rfind(" "), head.rfind("\n"), head.rfind("\t"))
        if word_end > 0:
            head = head[:word_end]
    return head.rstrip()


def _attachment(name: str) -> str:
    """A ``Content-Disposition`` that saves the bytes as a file named `name`: its
    letters as UTF-8 (RFC 5987), and a plain name of its own for an older reader, of
    letters, figures, ``.``, ``-`` and ``_``; no quote, control character or folder
    of the name reaches the header."""
    name = _file_name(name)
    fallback = re.sub(r"[^A-Za-z0-9._-]", "_", name).strip("._") or "file"
    return (
        f'attachment; filename="{fallback}"; '
        f"filename*=UTF-8''{urllib.parse.quote(name, safe='')}"
    )


def _add_file(data: bytes, name: str, kind: str) -> str | None:
    """Hand a file's bytes to the ingestion front door (`ingest.ingest`) under a name of
    the app's own, ``file<kind>``, in a folder of its own removed after; a new document
    is then given the person's `name` (`documents.rename`). The document's id; None,
    with nothing handed, when the same bytes are a file already read, or being read. A
    file whose reading failed is read again: the front door queues it once more, under
    the name it has."""
    key = blobs.sha256_bytes(data)
    # A chat write-up can have identical bytes but a different lifetime.
    # Only an earlier upload can make this user's upload a duplicate.
    same = next(
        (
            doc
            for doc in documents.list_documents()
            if doc.blob_key == key and doc.origin == "upload" and not doc.origin_ref
        ),
        None,
    )
    if same is not None and queue.task_for_doc(
        same.doc_id, statuses=("queued", "processing", "done")
    ):
        return None
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / f"file{kind}"
        path.write_bytes(data)
        handle = ingest.ingest(path)
    if handle.created:
        documents.rename(handle.doc_id, name)
    return handle.doc_id


def create_app(
    *,
    db_path: Path = APP_DB_PATH,
    web_dist: Path | None = None,
    distill: harvest.Distill | None = None,
    machine: Machine = NO_MACHINE_FILE,
    morning_demo: bool = False,
    product_demo: bool = False,
    desktop: bool = False,
    decision_answer: Callable[[str], str] | None = None,
    initiative_answer: Callable[[str, str], str] | None = None,
) -> FastAPI:
    """The app. Every call that reads or writes conversations uses `db_path`; the
    built web app is served from `web_dist` (default: `_default_dist`) when that
    folder exists. `distill` writes a chat's meaning into memory when it is harvested
    (default: the distiller, `distiller.distill_thread`). The scheduler of the sweeps
    is `app.state.sweeps` while the app runs. `machine` is what this
    Mac runs (the machine file's, `machine.load`): the gateway answers with its chat
    models. With its voice, the app listens and speaks with the speech engines that
    are installed, while voice is switched on and the engines are loaded; without it
    no engine is looked for. With its picture engine, when the engine's command is a
    file this process may run and its model folder holds its add-ons, the app's media
    worker (`media_jobs.Worker`) runs while the app runs, and the model can ask for a
    picture (`tools.pictures`) while pictures are switched on; else pictures are off.
    With its video engine, when the engine's Python is a file this process may run,
    its model folder is there and ffmpeg is found, the same worker makes videos; else
    video is off. `desktop` is the personal Mac app: its database has a profile
    (`profile.prepare`), and its page a mark that says so. Only the fictional morning may
    route text to a scoped handler. Neither trial saves chats to memory or warms a second
    model with their contents."""
    if decision_answer is not None and initiative_answer is not None:
        raise ValueError("Choose one scoped chat handler.")
    scoped_chat = None
    scoped_answer = initiative_answer
    if decision_answer is not None:
        scoped_chat = "decision_chat"

        def scoped_answer(thread_id: str, text: str) -> str:
            return decision_answer(text)

    elif initiative_answer is not None:
        scoped_chat = "initiative_chat"
    desktop = desktop and not morning_demo
    if scoped_chat and not morning_demo:
        raise ValueError("A scoped handler requires the fictional morning demo.")
    if product_demo and (not morning_demo or scoped_chat):
        raise ValueError("The product demo needs Today and normal assistant turns.")
    if desktop:
        profile.prepare(db_path)
    with_today = product_demo or not morning_demo  # an item open there reaches the chat
    dist = web_dist if web_dist is not None else _default_dist()
    voice = machine.voice
    if voice is not None:
        speech_engines.use(voice)
    # the engines installed, loaded or not
    listening = voice is not None and speech_engines.stt_available()
    speaking = voice is not None and speech_engines.tts_available()
    # what the voice can be: the engine's voices, styles and paces, read from its
    # files (nothing is loaded), so they are known while voice is switched off
    offered = speech_engines.tts.choices() if speaking else None
    voice_defaults = _voice_defaults(voice)
    # what Settings holds, as saved
    chosen = _saved_settings(db_path, offered, voice_defaults)
    # A personal profile starts with voice on. The Mac launcher uses local
    # weights only. Loading them never opens a microphone.
    if (
        desktop
        and listening
        and speaking
        and not (db_path.parent / SETTINGS_FILE).exists()
    ):
        chosen["voice_on"] = True

    def voice_ready() -> bool:
        """Voice is installed, switched on, and its engines are loaded (not held)."""
        return (
            voice is not None
            and chosen["voice_on"]
            and speech_engines.state() == speech_engines.lifecycle.READY
        )

    def listen_ready() -> bool:
        return (
            listening and voice_ready() and speech_engines.lifecycle.available("listen")
        )

    def speak_ready() -> bool:
        return (
            speaking and voice_ready() and speech_engines.lifecycle.available("speak")
        )

    status = ModelStatus()
    # the door, the models and the voice, while a video is made
    keeper = Keeper(
        running=lambda: (
            live.any_running() or (sessions is not None and sessions.any_running())
        ),
        warm=status.warm_up,
    )

    def away() -> bool:
        return keeper.away() is not None

    def turn_settings() -> engine.Settings:
        return replace(
            runs.settings(),
            personal=desktop,
            picture_quality=chosen.get("picture_quality", media_jobs.DEFAULT_QUALITY),
        )

    live = runs.Runs(
        db_path,
        speaking=lambda: not scoped_chat and speak_ready(),
        away=away,
        turn_settings=turn_settings,
        on_change=lambda: _behind(lambda: _sync_mail(keeper)),
        scoped_answer=scoped_answer,
    )
    connections = Connections(live, desktop=desktop)
    if distill is None:

        def distill(
            thread: conversations.Thread, said: list[conversations.Message]
        ) -> None:
            distiller.distill_thread(thread, said, path=db_path)

    # One harvest at a time in this app: the sweep, or a chat saved on request (its
    # save call, or its delete with unsaved=save).
    harvesting = threading.Lock()
    closing = threading.Event()  # set as the app shuts down
    timing = threading.Lock()  # one stopwatch line written at a time
    previewing = Preview()
    said_aloud: set[str] = set()  # the jobs whose line was read aloud (`job_speech`)
    said_aloud_lock = threading.Lock()
    choosing = threading.Lock()  # one change of Settings (and its file) at a time
    adding = threading.Lock()  # one file added to Knowledge at a time
    pictures = machine.pictures
    can_draw = pictures is not None and media_jobs.usable(pictures)
    if pictures is not None and not can_draw:
        # A missing generation adapter still leaves a complete native editor
        # usable. Never offer to generate a first frame in this configuration.
        if not media_jobs.edit_usable(pictures):
            pictures = None
        log.warning(
            "Picture generation is unavailable. Editing is %s.",
            "available" if pictures else "off",
        )
    video = machine.video
    if video is not None and not media_jobs.video_usable(video):
        log.warning(
            "the video engine %s can not be run, its model is not in %s, or ffmpeg is "
            "not found: video is off",
            video.python,
            video.model,
        )
        video = None

    def said(job: media_jobs.Job) -> None:
        """What Splash says of the ended `job`, recorded in its chat on a thread of its
        own (the worker goes on to the next job): tried again every
        `SAID_RETRY_SECONDS` while a turn holds the chat or a question waits in it,
        until it is recorded, the chat is gone or the app shuts down."""
        line = media_jobs.said(job)
        if line is None:
            return

        def record_it() -> None:
            while True:
                try:
                    outcome = engine.add_said(
                        job.thread_id,
                        job.turn_id,
                        line,
                        job_id=job.id,
                        settings=runs.settings(),
                        db_path=db_path,
                    )
                except Exception:
                    log.exception("what Splash says of the job %s failed", job.id)
                    return
                if outcome in ("recorded", "gone"):
                    return
                if closing.wait(SAID_RETRY_SECONDS):
                    log.warning(
                        "what Splash says of the job %s was not recorded: the app "
                        "shut down",
                        job.id,
                    )
                    return

        threading.Thread(target=record_it, name=f"said-{job.id}", daemon=True).start()

    drawing = (
        None
        if pictures is None and video is None
        else media_jobs.Worker(
            pictures,
            video,
            db_path=db_path,
            keeper=keeper,
            hold=lambda job: live.job_held(job.thread_id, job.id),
            on_end=said,
        )
    )
    # the group of `picture_tools.SOURCE` for each place of the pictures' switch: the
    # tool, or its stand-in that says where to switch pictures on
    picture_groups: dict[bool, tuple] = {}

    sessions = (
        None
        if scoped_chat
        else private_chat.Sessions(
            db_path, live, drawing, can_draw, lambda: chosen.get("pictures_on", False)
        )
    )

    def idle_for_review():
        return (
            not away()
            and not live.any_running()
            and not (sessions and sessions.any_running())
        )

    worker = daily.Worker(db_path, idle_for_review)

    def notes_left_over() -> None:
        """The notes with no vector get theirs, and what was said last before the app
        was closed is noted."""
        try:
            owner.find_all(db_path)
        except Exception:
            log.exception("notes with no vector are found by none")
        live.read_instructions()
        live.catch_up()

    def runtime():
        session = private_chat.current()
        return (session.path, session.live) if session else (db_path, live)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if scoped_chat:
            # No account workers, warm-up, harvesting or file indexing in this trial.
            try:
                yield
            finally:
                listeners.clear()
                await asyncio.to_thread(live.stop_all)
            return
        # once in the database's life: the screen state an older version kept with
        # each chat; a failure is logged and the app starts all the same
        try:
            dropped, drafts = conversations.drop_screen_state(db_path=db_path)
        except Exception:
            log.exception("the screen state an older version kept was not dropped")
        else:
            log.info(
                "screen state: %d old entries dropped, %d hidden drafts deleted",
                dropped,
                drafts,
            )
        if voice is not None and chosen["voice_on"]:
            speech_engines.load()  # on the speech engines' own thread: returns at once
        status.warm_up()
        # Read-ahead needs the final tool menu. A personal desktop with no
        # configured mailbox should offer local drafts only.
        _open_door(demo_mail=not desktop)
        media_jobs.fail_unfinished(db_path=db_path)  # nothing finishes them any more
        previous_memory = None
        installed_memory = False
        try:
            if desktop:
                previous_memory = registry.swap(
                    memory_actions.SOURCE, [memory_actions.tool(db_path)]
                )
                installed_memory = True
            # The file reader queues files left half read by a crash first.
            ingest.start_worker()
            if drawing is not None:
                drawing.start()
            if pictures is not None:  # after the door: at the menu's end
                # made whatever the switch: it keeps the engine's qualities for the
                # lines of the pictures already started (`picture_tools.result_lines`)
                picture_groups[True] = picture_tools.tools(drawing, can_draw=can_draw)
                picture_groups[False] = picture_tools.switched_off()
                registry.install(
                    picture_tools.SOURCE, picture_groups[chosen["pictures_on"]]
                )
            if video is not None:  # after the pictures: at the menu's end
                registry.install(video_tools.SOURCE, video_tools.tools(drawing))
            # the copy of the mail brought up to date: never waited on
            _behind(lambda: _sync_mail(keeper))
            reading.start(settings=turn_settings, db_path=db_path, away=away)
            reading.ready()
            app.state.sweeps = _sweeps(db_path, distill, live, harvesting, keeper)
            app.state.sweeps.add_job(
                worker.run,
                "interval",
                minutes=5,
                id="today-preparation",
                next_run_time=datetime.now(UTC),
                coalesce=True,
                max_instances=1,
                misfire_grace_time=None,
            )
            sessions.start()
            app.state.sweeps.start()
            if desktop:
                _behind(notes_left_over)
            yield
            worker.closed.set()
            closing.set()  # a save waiting for the model stops waiting
            app.state.sweeps.shutdown(wait=False)
            await asyncio.to_thread(live.stop_all)
        finally:
            await asyncio.to_thread(reading.stop)
            listeners.clear()
            if desktop:
                owner.close(db_path)
            await asyncio.to_thread(sessions.shutdown)
            if installed_memory:
                if previous_memory:
                    registry.swap(memory_actions.SOURCE, *previous_memory)
                else:
                    registry.remove(memory_actions.SOURCE)
            if pictures is not None:  # once no turn runs: none reads the menu
                registry.remove(picture_tools.SOURCE)
            if video is not None:
                registry.remove(video_tools.SOURCE)
            if drawing is not None:
                await asyncio.to_thread(drawing.stop)
            await asyncio.to_thread(ingest.stop_worker)

    app = FastAPI(title="assistant", version=VERSION, lifespan=lifespan)
    listeners = listen.install(app, prefix=API, ready=listen_ready)

    app.add_middleware(KeepsTheTop)  # the innermost: it sees which chat is private
    if sessions is not None:
        storage_management.install(app, db_path, machine, live)
        sessions.install(app, clear_voice=listeners.clear)
        app.state.daily_worker = worker
        day_preparation.install(app, API, worker)
        app.state.private_sessions = sessions
    app.add_middleware(LocalOnly)
    if morning_demo:
        # Only the explicitly launched fictional profile has a demo clock.
        from assistant.today import morning

        morning.install(app, API, db_path, product=product_demo)
    else:
        day_routes.install(app, API, db_path)
        if desktop:
            profile.install(app, API, db_path)
            owner_routes.install(app, API, db_path)

    def chat(thread_id: str) -> conversations.Thread | None:
        """The thread, when it exists and is not deleted."""
        db_path, _ = runtime()
        thread = conversations.get_thread(thread_id, db_path=db_path)
        return thread if thread is not None and thread.status != "deleted" else None

    def memory(thread: conversations.Thread, stored: str) -> dict:
        """Only pending chats can need a retry. A manual save takes precedence
        as soon as it holds the chat, before the worker claims it."""
        if private_chat.current() is not None:
            return {"memory": "none"}
        if stored == "pending":
            if live.held(thread.thread_id):
                return {"memory": "saving"}
            if thread.memory_paused:
                return {"memory": "pending", "memory_paused": True}
        return {"memory": stored}

    def in_background(work, thread_id: str) -> None:
        """Start `work` on the chat on a worker thread of its own."""
        threading.Thread(
            target=work, args=(thread_id,), name=f"save-{thread_id}", daemon=True
        ).start()

    def harvested(thread_id: str) -> bool | None:
        """Harvest the chat now (`harvest.harvest_chat`), one harvest at a time
        (`harvesting`, held throughout, so the sweep does not harvest the chat
        meanwhile). A harvest that gave the model to a person's call
        (`gateway.Preempted`) is tried again once no person's call has the model
        (`gateway.wait_unwanted`), until `SAVE_WAIT_SECONDS` from now. False when the
        harvest is not won, which is logged; None when it did not complete in that
        time, or the app shut down meanwhile (the chat is left retired and unsaved,
        for the harvest sweep); a failure is raised."""
        until = time.monotonic() + SAVE_WAIT_SECONDS
        with harvesting:
            while True:
                try:
                    saved = harvest.harvest_chat(
                        thread_id, datetime.now(UTC), distill=distill, db_path=db_path
                    )
                    break
                except gateway.Preempted:
                    log.info(
                        "saving the chat %s gave the model to a person; it waits",
                        thread_id,
                    )
                if not gateway.wait_unwanted(until, closing):
                    return None
        if not saved:
            log.warning("the chat %s was not saved (not claimed); kept", thread_id)
        return saved

    def save_now(thread_id: str) -> None:
        """On a worker thread: harvest the chat (`harvested`). The chat stays; a
        failure is logged. A save not done in its time, or before the app shut down, is
        left to the harvest sweep. The chat's hold ends either way."""
        try:
            if harvested(thread_id) is None:
                log.info("the chat %s was not saved yet; the sweep saves it", thread_id)
        except Exception:
            log.exception("saving the chat %s failed", thread_id)
        finally:
            live.release(thread_id, gone=False)

    def save_then_delete(thread_id: str) -> None:
        """On a worker thread: harvest the chat (`harvested`), and delete it if it was
        saved, once the engine's work in it has ended (`runs.Runs.settle`). If the
        harvest fails, is not won or does not complete in its time, or that work does
        not end in time, the chat is kept and the failure is logged. Something of the
        deleted chat that could not be erased is logged as an error by the delete. The
        chat's hold ends either way."""
        gone = False
        try:
            saved = harvested(thread_id)
            if saved is None:
                log.warning(
                    "the chat %s was not saved for its delete (%s); kept",
                    thread_id,
                    "the app shut down" if closing.is_set() else "out of time",
                )
                return
            if not saved:
                return
            if not live.settle(thread_id):
                log.warning("the saved chat %s was not deleted: busy", thread_id)
                return
            outcome = conversations.delete_chat(
                thread_id, discard=False, db_path=db_path
            )
            gone = outcome in ("deleted", "leftovers")
            if not gone:
                log.warning("the saved chat %s was not deleted: %s", thread_id, outcome)
        except Exception:
            log.exception(
                "saving the chat %s before its delete failed; kept", thread_id
            )
        finally:
            live.release(thread_id, gone=gone)

    def turns(thread_id: str, running: bool) -> list[dict]:
        """The thread's turns as the screen reads them back (`engine.turns`), each with
        the picture jobs made in it (`media_jobs`, oldest first), and the picture of
        each one done after the files its replies carry, and with its steps, in the
        lines its stream gave them (`labels.steps`), and what its message changed in the
        notes about the person (`owner.noted`; null for nothing). A turn that is waiting
        on a question (a tool that asks before it changes something) reads as stopped
        with ``needs_decision``, as its stream ended; it is the thread's last turn,
        until the question is answered or the next message is sent. A change that was
        begun and has no result while no turn is `running` in the chat reads
        ``uncertain``: Splash stopped while making it."""
        db_path, _ = runtime()
        found = engine.turns(thread_id, db_path=db_path)
        made: dict[str, list[media_jobs.Job]] = {}
        for job in media_jobs.of_thread(thread_id, db_path=db_path):
            made.setdefault(job.turn_id, []).append(job)
        steps = labels.steps(record.entries(thread_id, db_path=db_path))
        noted = owner.noted(db_path, thread_id)
        for turn in found:
            turn["noted"] = noted.get(turn["turn_id"])
            turn["steps"] = steps.get(turn["turn_id"], [])
            own = made.get(turn["turn_id"], [])
            turn["jobs"] = [media_jobs.page(job, db_path=db_path) for job in own]
            drawn = [media_jobs.attachment(job) for job in own]
            turn["reply_attachments"] += [each for each in drawn if each]
        if found and engine.pending_approval(thread_id, db_path=db_path) is not None:
            found[-1]["stopped"] = "needs_decision"
        if not running:
            for turn in found:
                for part in turn["parts"]:
                    if part.get("outcome") == "doing":
                        part["outcome"] = "uncertain"
        storage_management.hide_removed(found, thread_id, db_path)
        return found

    @app.get(f"{API}/status")
    def get_status() -> dict:
        """Is the model ready, the version, and while Splash is away, the video it is
        away for (`Keeper.away`), else null."""
        held = keeper.away()
        return {
            # The scoped handler is ready without warming the general model.
            "model": "ready" if scoped_chat else status.read(heal=held is None),
            "model_label": gateway.model_label(),
            **({scoped_chat: True} if scoped_chat else {}),
            **(
                {"demo_at": clock.local_now().replace(tzinfo=None).isoformat()}
                if product_demo
                else {}
            ),
            "version": VERSION,
            "away": held,
            # Configuration only. macOS owns whether a person sees an alert.
            "reminder_alerts": reminder_alerts.enabled(),
        }

    def settable(key: str, value: object) -> bool:
        if key in ("review_voice", "expressive"):
            return isinstance(value, bool)
        if key == "spoken_replies":
            return value in SPOKEN_REPLIES
        if key == "picture_quality":
            return can_draw and value in QUALITIES
        if key in VOICE_SETTINGS:
            return offered is not None and _offered(key, value, offered)
        return False

    def voice_saved() -> speech_engines.TTSConfig:
        """The voice saved in Settings, as an answer is read aloud in it."""
        return speech_engines.TTSConfig(
            voice=chosen["voice"],
            style=chosen["voice_style"],
            pace=chosen["voice_pace"],
            expressive=chosen.get("expressive", True)
            and chosen["voice"] != "pocket-alba",
        )

    def read_aloud(line: str) -> Speech:
        """`line` in the saved voice, from now, with its one reader."""
        spoken = Speech(time.monotonic(), voice_saved())
        spoken.speaker.feed(line)
        spoken.speaker.end()
        spoken.claim()
        return spoken

    @app.get(f"{API}/settings")
    def get_settings() -> dict:
        """Spoken replies, voice and the default quality of new pictures."""
        saved = {key: chosen[key] for key in ("spoken_replies", *VOICE_SETTINGS)}
        for preference in ("review_voice", "expressive"):
            if preference in chosen:
                saved[preference] = chosen[preference]
        if can_draw:
            saved["picture_quality"] = chosen.get(
                "picture_quality", media_jobs.DEFAULT_QUALITY
            )
        return saved

    @app.put(f"{API}/settings")
    def put_settings(body: Annotated[dict, Body()]):
        """Change some of `get_settings`'s (the keys given), and keep them across
        restarts (`SETTINGS_FILE`). A key or a value it does not know is a 422, and
        nothing changes; so is any voice key when the app can not speak."""
        if not all(settable(key, value) for key, value in body.items()):
            return JSONResponse({"error": "settings"}, status_code=422)
        with choosing:
            _save_settings({**chosen, **body}, db_path)
            chosen.update(body)
        return get_settings()

    installed = {"voice": voice is not None, "pictures": pictures is not None}

    def voice_state() -> str:
        """Where voice is: "off" when it is not installed or not switched on; "away"
        when it is on and held (`voice.hold`); else the engines' state: "loading",
        "ready" or "failed". The engines are asked to load whenever voice is switched
        on and not held, so they read as loading until that load has begun (the
        start-up's)."""
        if voice is None or not chosen["voice_on"]:
            return "off"
        if speech_engines.held():
            return "away"
        engines = speech_engines.state()
        if engines == speech_engines.lifecycle.UNLOADED:
            return "loading"
        return engines

    @app.get(f"{API}/features")
    def get_features() -> dict:
        """Voice and pictures: whether this Mac installs each, whether the person has
        switched it on, and for voice, where its engines are (`voice_state`)."""
        return {
            "voice": {
                "installed": installed["voice"],
                "on": chosen["voice_on"],
                "state": voice_state(),
            },
            "pictures": {
                "installed": installed["pictures"],
                "on": chosen["pictures_on"],
                **(
                    {
                        "generation": can_draw,
                        "editing": media_jobs.edit_usable(pictures),
                    }
                    if pictures
                    else {}
                ),
            },
            **({"video": {"installed": True}} if video else {}),
        }

    def apply_switch(name: str, on: bool) -> None:
        """Under the turns' lock: voice on loads the engines in the background (none
        while held), off stops all speaking and unloads them; pictures swap the tool
        and its stand-in."""
        if name == "voice":
            if on:
                speech_engines.load()
            else:
                listeners.clear()
                speech_engines.unload()
        else:
            registry.swap(picture_tools.SOURCE, picture_groups[on])

    def switch_feature(name: str, on: bool):
        with choosing:
            if not installed[name]:
                if on:
                    return JSONResponse({"error": "not_installed"}, status_code=422)
                return get_features()
            key = SWITCHES[name]
            if chosen[key] == on:
                return get_features()

            def change() -> None:
                """Under the turns' lock (`runs.Runs.when_idle`): no turn starts
                between the check and the change, so none sees the feature change
                under it."""
                _save_settings({**chosen, key: on}, db_path)
                chosen[key] = on
                apply_switch(name, on)

            if not live.when_idle(change):
                return JSONResponse({"error": "busy"}, status_code=409)
        return get_features()

    @app.put(f"{API}/features/{{name}}")
    async def put_feature(name: str, request: Request):
        """Switch voice or pictures on or off, with the body ``{"on": true|false}``,
        and keep the switch across restarts (`SETTINGS_FILE`); answered with
        `get_features`. Refused, with nothing saved: a body that is anything else
        (422 ``features``), switching on a feature this Mac does not install (422
        ``not_installed``; off is answered and changes nothing), and any switch while
        a turn runs or a chat is held for its save or its delete (409 ``busy``), as
        the model switch is. A switch to where it is already changes nothing."""
        if name not in SWITCHES:
            return _not_found()
        try:
            body = json.loads(await request.body())
        except ValueError:
            body = None
        if not (
            isinstance(body, dict)
            and body.keys() == {"on"}
            and isinstance(body["on"], bool)
        ):
            return JSONResponse({"error": "features"}, status_code=422)
        return await asyncio.to_thread(switch_feature, name, body["on"])

    @app.get(f"{API}/about")
    def about() -> dict:
        """Where this copy keeps its data: the database's folder."""
        return {"data_folder": str(db_path.parent.resolve())}

    @app.get(f"{API}/connections")
    def list_connections() -> dict:
        return {"connections": connections.listed()}

    @app.post(f"{API}/connections/{{name}}/signin")
    async def sign_in(name: str, request: Request):
        """Start a sign-in (`Connections.sign_in`): with no body, with the kept client;
        with the body ``{"client_id", "client_secret"}``, both text that is not blank
        once trimmed, with that client. Any other body is refused (400 ``client``).
        The body is read by hand: a refusal never says what was sent."""
        given = None
        sent = await request.body()
        if sent.strip():
            given = _client_given(sent)
            if given is None:
                return JSONResponse({"error": "client"}, status_code=400)
        code, body = await asyncio.to_thread(connections.sign_in, name, given)
        return JSONResponse(body, status_code=code)

    @app.post(f"{API}/connections/{{name}}/signin/again")
    def sign_in_again(name: str):
        code, body = connections.reopen(name)
        return JSONResponse(body, status_code=code)

    @app.post(f"{API}/connections/{{name}}/signin/cancel")
    def cancel_sign_in(name: str):
        code, body = connections.cancel(name)
        return JSONResponse(body, status_code=code)

    @app.post(f"{API}/connections/{{name}}/signout")
    def sign_out(name: str):
        code, body = connections.sign_out(name)
        return JSONResponse(body, status_code=code)

    @app.get(f"{API}/threads")
    def list_threads() -> dict:
        """The chats for the page's list: a chat with no message from the user in it
        (a new chat, or one where only an app was opened) is not one yet, though it is
        read like any chat (`get_thread`)."""
        threads = conversations.list_threads(
            with_message=True, limit=None, db_path=db_path
        )
        return {
            "threads": [
                {
                    "thread_id": thread.thread_id,
                    "title": thread.title,
                    **({"pinned": True} if thread.pinned else {}),
                    "last_message_at": thread.last_message_at,
                    "running": live.running(thread.thread_id),
                    "naming": live.naming(thread.thread_id),
                    **memory(thread, conversations.memory_with_message(thread)),
                    "deleting": live.deleting(thread.thread_id),
                }
                for thread in threads
            ]
        }

    @app.post(f"{API}/threads", status_code=201)
    def new_thread() -> dict:
        return {"thread_id": conversations.create_thread(db_path=db_path)}

    def nothing_runs(thread: conversations.Thread, live: runs.Runs) -> bool:
        """Whether the model may read the chat ahead: no turn runs there, and its
        answer is no longer being spoken. Its name can still be on its way: that call
        makes way (`runs`)."""
        thread_id = thread.thread_id
        return (
            not live.running(thread_id)
            and not live.deleting(thread_id)
            and live.speech_over(thread_id)
        )

    @app.get(f"{API}/threads/{{thread_id}}")
    def get_thread(thread_id: str):
        db_path, live = runtime()
        thread = chat(thread_id)
        if thread is None:
            return _not_found()
        running = live.running(thread_id)
        if nothing_runs(thread, live):
            reading.ready(thread_id, opened=True, db_path=db_path)
        stored = conversations.memory_states([thread], db_path=db_path)[thread_id]
        opening = meeting.opening(thread_id, db_path=db_path)
        return {
            "thread_id": thread_id,
            "title": thread.title,
            **({"hello": opening.hello} if opening is not None else {}),
            **({"pinned": True} if thread.pinned else {}),
            "turns": turns(thread_id, running),
            "running": running,
            "naming": live.naming(thread_id),
            "noting": live.noting(thread_id),
            **memory(thread, stored),
            "deleting": live.deleting(thread_id),
            "created_at": thread.created_at,
            "stats": {
                **record.stats(thread_id, db_path=db_path),
                "window_tokens": gateway.WINDOW,
            },
        }

    @app.delete(f"{API}/threads/{{thread_id}}")
    def delete(thread_id: str, unsaved: str | None = None) -> Response:
        """Delete a chat; what it does follows the chat's `memory` and `unsaved`
        (web/API.md, "Deleting a chat"). The chat is held for its delete (no turn starts
        in it) until it is gone or kept, and the engine's work in it after its last
        answer is stopped and waited for (`runs.Runs.settle`) before it is erased. A
        chat with something unsaved is never deleted unsaved without
        ``unsaved=discard``: `conversations.delete_chat` refuses it.

        A chat deleted but not wholly erased answers 500 ``{"error": "leftovers"}``
        (the store logs what was left); it reads as gone, and deleting it again (a 404)
        erases what it can still find of it (`conversations.delete_chat`)."""
        if unsaved not in (None, "save", "discard"):
            return JSONResponse({"error": "unsaved"}, status_code=422)
        if scoped_chat and unsaved == "save":
            return JSONResponse({"error": scoped_chat}, status_code=409)
        thread = conversations.get_thread(thread_id, db_path=db_path)
        if thread is not None and (
            thread.status == "deleted" or thread.job_id is not None
        ):
            return _not_found()
        held = live.hold(thread_id, "deleting")
        if held == "busy":
            return JSONResponse({"error": "busy"}, status_code=409)
        if held == "deleting" and unsaved == "save":
            return JSONResponse({"memory": "saving"}, status_code=202)
        if held in ("deleting", "saving"):
            return JSONResponse({"error": "saving"}, status_code=409)
        gone = handed_over = False
        try:
            thread = chat(thread_id)  # as it is now that it is held
            stored = (
                None
                if thread is None
                else conversations.memory_states([thread], db_path=db_path)[thread_id]
            )
            if unsaved == "save" and stored == "pending":
                in_background(save_then_delete, thread_id)
                handed_over = True  # the worker ends the hold
                return JSONResponse({"memory": "saving"}, status_code=202)
            refused = stored == "saving" or (
                stored == "pending" and unsaved != "discard"
            )  # by `delete_chat`, which decides: nothing needs to settle for it
            if not refused and not live.settle(thread_id):
                return JSONResponse({"error": "busy"}, status_code=409)
            outcome = conversations.delete_chat(
                thread_id, discard=unsaved == "discard", db_path=db_path
            )
            gone = outcome in ("deleted", "leftovers")
            if outcome == "deleted":
                return Response(status_code=204)
            if outcome == "leftovers":
                return JSONResponse({"error": "leftovers"}, status_code=500)
            if outcome == "missing":
                return _not_found()
            return JSONResponse({"error": outcome}, status_code=409)
        finally:
            if not handed_over:
                live.release(thread_id, gone=gone)

    @app.post(f"{API}/threads/{{thread_id}}/save")
    def save(thread_id: str) -> Response:
        """Save a chat to memory now; the chat stays (web/API.md, "Saving a chat to
        memory now"). A chat with something unsaved is held for its save (no turn
        starts in it, and it is not deleted) until the harvest ends."""
        if scoped_chat:
            return JSONResponse({"error": scoped_chat}, status_code=409)
        thread = chat(thread_id)
        if thread is None or thread.job_id is not None:
            return _not_found()
        held = live.hold(thread_id, "saving")
        if held in ("busy", "deleting"):
            return JSONResponse({"error": "busy"}, status_code=409)
        if held == "saving":
            return JSONResponse({"memory": "saving"}, status_code=202)
        handed_over = False
        try:
            thread = chat(thread_id)  # as it is now that it is held
            if thread is None:
                return _not_found()
            stored = conversations.memory_states([thread], db_path=db_path)[thread_id]
            if stored == "pending":
                in_background(save_now, thread_id)
                handed_over = True  # the worker ends the hold
            if stored in ("pending", "saving"):
                return JSONResponse({"memory": "saving"}, status_code=202)
            return Response(status_code=204)
        finally:
            if not handed_over:
                live.release(thread_id, gone=False)

    def shown(
        thread_id: str, screen: object, db_path: Path
    ) -> snapshot.Snapshot | chat_context.Selection | None:
        """What a message's `screen` says is on it, as its turn takes it. Raises
        ValueError for one that can not be read."""
        if screen is None:
            return None
        if isinstance(screen, dict) and screen.get("app") == "today":
            if not with_today:
                return None
            return chat_context.Selection.model_validate(screen)
        found = snapshot.from_screen(thread_id, screen, db_path=db_path)
        if found is None:
            raise ValueError("this is no screen")
        # with no words for the app, the model reads what it reads with none open
        return found if found.app in apps.APPS else None

    @app.post(f"{API}/ahead", status_code=204)
    def ahead(message: Ahead) -> None:
        """The person is saying their next message: the model reads what is certain of
        it, while they speak (`reading.along`). Nothing waits for that, and nothing is
        kept of the words. Nothing is read of a chat that is not there, in which
        something runs, or that is private or of a scope; nor with an item of Today
        open, a screen that can not be read, or pictures uploaded for the message
        (`engine.read_ahead`)."""
        db_path, live = runtime()
        thread_id = message.thread_id
        live.begins()
        if scoped_chat or private_chat.current() is not None:
            return
        if thread_id is not None:
            thread = chat(thread_id)
            if thread is None or not nothing_runs(thread, live):
                return
        try:
            on_screen = shown(thread_id or "", message.screen, db_path)
        except ValueError:
            return
        if isinstance(on_screen, chat_context.Selection):
            return
        reading.along(thread_id, message.text.strip(), on_screen, db_path=db_path)

    @app.post(f"{API}/threads/{{thread_id}}/messages")
    def send(thread_id: str, message: NewMessage):
        """Send a message and start its turn (`runs.Runs.start`). Its files are ids
        uploaded to this chat (`upload`), each once, at most `MAX_ATTACHMENTS`: any
        other list is a 422 and nothing starts. Its text may be empty only when it
        carries a file. What it says is on the person's screen (`screen`) is checked
        (`snapshot.from_screen`): one it can not read is a 422 ``screen``; ``null`` is a
        page with nothing open, and so is the screen of an app the model is not told of
        (one with no words in `apps.APPS`); a message with no `screen` at
        all is from a surface with no screen (`snapshot.NO_SCREEN`). 409 ``away`` while
        Splash is away, ``busy`` while a turn runs in the chat or it is held."""
        db_path, live = runtime()
        text = message.text.strip()
        ids = message.attachments
        if message.animate and (
            message.edit
            or message.region is not None
            or len(ids) != 1
            or not text
            or len(text) > picture_tools.MAX_DESCRIPTION
        ):
            return JSONResponse({"error": "animate"}, status_code=422)
        if message.edit and (
            not text or not ids or len(text) > picture_tools.MAX_DESCRIPTION
        ):
            return JSONResponse({"error": "edit"}, status_code=422)
        if message.region is not None and (
            not message.edit or not files.valid_region(message.region)
        ):
            return JSONResponse({"error": "region"}, status_code=422)
        if message.open and (message.voice_input is not True or ids):
            return JSONResponse({"error": "open"}, status_code=422)
        if scoped_chat and ids:
            return JSONResponse({"error": "attachments"}, status_code=422)
        if len(ids) > MAX_ATTACHMENTS or len(set(ids)) != len(ids):
            return JSONResponse({"error": "attachments"}, status_code=422)
        if not text and not ids:
            return JSONResponse({"error": "empty"}, status_code=422)
        if chat(thread_id) is None:
            return _not_found()
        attached = files.described(thread_id, ids, db_path=db_path)
        if attached is None:
            return JSONResponse({"error": "attachments"}, status_code=422)
        on_screen: (
            snapshot.Snapshot | snapshot.NoScreen | chat_context.Selection | None
        ) = snapshot.NO_SCREEN
        if (
            not scoped_chat
            and private_chat.current() is None
            and "screen" in message.model_fields_set
        ):
            try:
                on_screen = shown(thread_id, message.screen, db_path)
            except ValueError:
                return JSONResponse({"error": "screen"}, status_code=422)
        run = live.start(
            thread_id,
            text,
            message.client_id,
            speak=message.speak,
            voice_input=message.voice_input,
            open=message.open,
            voice=voice_saved(),
            attachments=attached,
            screen=on_screen,
            edit=message.edit,
            animate=message.animate,
            region=message.region,
            pasted=[
                piece
                for each in message.pasted
                if (piece := each.strip()) and piece in text
            ],
        )
        if isinstance(run, str):
            return JSONResponse({"error": run}, status_code=409)
        return _stream(run, 0)

    @app.post(f"{API}/threads/{{thread_id}}/attachments")
    async def upload(thread_id: str, request: Request):
        """Keep a file for a message of the chat to carry (`attachments.upload`): the
        request's body, at most `MAX_ATTACHMENT_BYTES` (read with that cap), a picture
        its `Content-Type` names, one of `attachments.ACCEPTED`, that its own first
        bytes show it is. 201 ``{"id", "kind", "media_type", "bytes"}``; 415 for any
        other type, or bytes that are not that type or can not be opened as a picture;
        413 over the cap; 404 when there is no such chat; 409 ``{"error": "busy"}``
        while it is being deleted. A chat deleted while its file was saved keeps
        nothing: it is looked at again once the file is saved (its delete has erased its
        row before it removes its files). The model reads the picture while the message
        is still being written, unless something runs in the chat
        (`reading.uploaded`)."""
        db_path, live = runtime()
        if scoped_chat:
            return JSONResponse({"error": scoped_chat}, status_code=409)
        if await asyncio.to_thread(chat, thread_id) is None:
            return _not_found()
        if live.deleting(thread_id):
            return JSONResponse({"error": "busy"}, status_code=409)
        claimed = request.headers.get("content-type", "")
        claimed = claimed.partition(";")[0].strip().lower()
        if claimed not in files.ACCEPTED:
            return JSONResponse({"error": "media_type"}, status_code=415)
        body = bytearray()
        async for part in request.stream():
            body += part
            if len(body) > MAX_ATTACHMENT_BYTES:
                return JSONResponse({"error": "too_large"}, status_code=413)
        if files.media_type(bytes(body)) != claimed:
            return JSONResponse({"error": "media_type"}, status_code=415)
        try:
            saved = await asyncio.to_thread(
                files.upload, thread_id, bytes(body), db_path=db_path
            )
        except files.NotAPicture:
            return JSONResponse({"error": "media_type"}, status_code=415)
        except ValueError:  # a chat whose id can not be part of a path
            return _not_found()
        thread = await asyncio.to_thread(chat, thread_id)
        if thread is None:
            await asyncio.to_thread(files.remove, thread_id, db_path=db_path)
            return _not_found()
        if live.deleting(thread_id):
            await asyncio.to_thread(
                files.discard, thread_id, saved["id"], db_path=db_path
            )
            return JSONResponse({"error": "busy"}, status_code=409)
        reading.uploaded(thread_id, saved["id"])
        if nothing_runs(thread, live):
            reading.ready(thread_id, db_path=db_path)
        return JSONResponse(saved, status_code=201)

    @app.get(f"{API}/threads/{{thread_id}}/attachments/{{attachment_id}}")
    def attachment(thread_id: str, attachment_id: str, request: Request):
        """A file of the chat (`upload`), as its media type, shown in place and never
        sniffed as another; never stored by the browser, so a deleted chat's pictures
        are not left in its cache. 404 for any file or chat that is not there; an id
        `upload` could not have given is not looked for. One range of its bytes
        (`Range: bytes=a-b`, `a-` or `-n`) is answered 206 with its `Content-Range`, as
        a video player seeks; a range that starts past the end is 416; any other
        `Range` is answered with the whole file."""
        db_path, _ = runtime()
        if not files.is_id(attachment_id) or chat(thread_id) is None:
            return _not_found()
        try:
            data, media_type = files.read(thread_id, attachment_id, db_path=db_path)
        except LookupError:
            return _not_found()
        headers = {
            "X-Content-Type-Options": "nosniff",
            "Content-Disposition": "inline",
            "Cache-Control": "no-store",
            "Accept-Ranges": "bytes",
        }
        size = len(data)
        wanted = _byte_range(request.headers.get("range"), size)
        if wanted == "unsatisfiable":
            return Response(
                status_code=416, headers={**headers, "Content-Range": f"bytes */{size}"}
            )
        if wanted is None:
            return Response(data, media_type=media_type, headers=headers)
        first, last = wanted
        return Response(
            data[first : last + 1],
            status_code=206,
            media_type=media_type,
            headers={**headers, "Content-Range": f"bytes {first}-{last}/{size}"},
        )

    @app.get(f"{API}/jobs/{{job_id}}")
    def get_job(job_id: str):
        """A picture job (web/API.md, Job); 404 when there is none."""
        db_path, _ = runtime()
        job = media_jobs.get(job_id, db_path=db_path)
        if job is None:
            return _not_found()
        return media_jobs.page(job, db_path=db_path)

    @app.post(f"{API}/jobs/{{job_id}}/cancel")
    def cancel_job(job_id: str):
        """Cancel a picture job that waits or works (its engine is stopped); an ended
        one is left as it is. The job as it is afterwards; 404 when there is none."""
        db_path, _ = runtime()
        job = media_jobs.cancel(job_id, db_path=db_path)
        if job is None:
            return _not_found()
        return media_jobs.page(job, db_path=db_path)

    @app.post(f"{API}/threads/{{thread_id}}/decisions/{{request_id}}")
    def decide(thread_id: str, request_id: str, body: Answer):
        """Answer the question a turn waits on (web/API.md, "Answering"): the rest of
        that turn, run like a message's turn (`runs.Runs.answer`)."""
        _, live = runtime()
        if scoped_chat:
            return JSONResponse({"error": scoped_chat}, status_code=409)
        if body.answer not in ("yes", "no"):
            return JSONResponse({"error": "answer"}, status_code=422)
        if chat(thread_id) is None:
            return _not_found()
        run = live.answer(
            thread_id,
            request_id,
            body.answer == "yes",
            client_id=body.client_id,
            voice=voice_saved(),
        )
        if isinstance(run, str):
            return JSONResponse({"error": run}, status_code=409)
        return _stream(run, 0)

    @app.post(f"{API}/threads/{{thread_id}}/decisions/{{request_id}}/speech")
    def ask_again(thread_id: str, request_id: str):
        """What Splash says to a spoken answer that does not count, read aloud
        (`aloud.again`, `_speech_stream`). 404 when that question is not waiting, or the
        speech-out engine is not installed; 409 ``voice_off`` while voice is not
        switched on or its engines are not loaded."""
        db_path, _ = runtime()
        waiting = engine.pending_approval(thread_id, db_path=db_path)
        asked = waiting is not None and waiting["request_id"] == request_id
        return say(aloud.again(waiting["decision"]) if asked else None)

    @app.post(f"{API}/threads/{{thread_id}}/changes/{{request_id}}/undo")
    def undo_change(thread_id: str, request_id: str):
        """Take back a change Splash made in the chat, by its receipt's Undo
        (`changes.take_back`), also while a turn runs there: ``undo``, what the receipt
        offers from now on ("done", or null when the change could not be put back: what
        it changed was changed again since, or is gone), the refs of the items it is
        about (``changed``), and what there is to tell the person (``line``). 404 for a
        change that has none, 409 ``away`` while Splash is away and ``busy`` while the
        chat is held for its save or its delete."""
        db_path, live = runtime()
        if chat(thread_id) is None:
            return _not_found()
        if away():
            return JSONResponse({"error": "away"}, status_code=409)
        if live.held(thread_id) is not None:
            return JSONResponse({"error": "busy"}, status_code=409)
        note = changes.find(record.entries(thread_id, db_path=db_path), request_id)
        if note is None:
            return _not_found()
        undone = changes.take_back(note, by_hand=True, db_path=db_path)
        return {
            "undo": "done" if undone.back else None,
            "changed": [ref.page() for ref in undone.refs],
            "line": undone.line,
        }

    def say(line: str | None) -> Response:
        """`line` read aloud; 404 when there is none, or no engine to speak it; 409
        ``voice_off`` while voice is off or still loading."""
        if not speaking or line is None:
            return _not_found()
        if not speak_ready():
            return JSONResponse({"error": "voice_off"}, status_code=409)
        return _speech_stream(read_aloud(line))

    if desktop:
        meeting_routes.install(app, API, db_path, say, live.wait_for_goodbye)

    @app.get(f"{API}/waiting")
    def get_waiting() -> dict:
        """The questions waiting across chats, oldest first (`snapshot.waiting`)."""
        return {"waiting": snapshot.waiting(db_path=db_path)}

    @app.get(f"{API}/apps")
    def list_apps() -> dict:
        """The apps the page can open, in order, with what each offers."""
        listed = []
        for name, provider in apps.PROVIDERS.items():
            listed.append(
                {
                    "app": name,
                    "title": provider.title,
                    "kind": provider.kinds[0],
                    "kinds": list(provider.kinds),
                    "search": provider.search,
                    "open": provider.opens,
                    "actions": list(provider.actions),
                    "tabs": [
                        {"id": tab, "label": label}
                        for tab, label in provider.tabs.items()
                    ],
                }
            )
        return {"apps": listed}

    @app.get(f"{API}/apps/{{name}}/items")
    def list_items(
        name: str,
        tab: str | None = None,
        q: str | None = None,
        cursor: str | None = None,
    ):
        """One batch of an app's list: a tab (its first when neither is given) or the
        person's search words (`q`), not both but on a tab whose search reads its own
        items alone (`apps.SEARCHED_TABS`); each row with its ref and its position in
        the list as the app counts it (`app_view.Listed.first`), the cursor of the next
        batch (null at the end), and the list's label."""
        provider = apps.PROVIDERS.get(name)
        if provider is None:
            return _not_found()
        searched_tab = tab in apps.SEARCHED_TABS.get(name, ())
        if tab is not None and q is not None and not searched_tab:
            return JSONResponse({"error": "query"}, status_code=422)
        if q is not None:
            q = q.strip()
            if not q or not provider.search:
                return JSONResponse({"error": "query"}, status_code=422)
        elif tab is None:
            tab = next(iter(provider.tabs), None)
        elif tab not in provider.tabs:
            return JSONResponse({"error": "tab"}, status_code=422)
        inner = None
        if cursor is not None:
            inner = _uncursor(cursor, tab, q)
            if inner is None:
                return JSONResponse({"error": "cursor"}, status_code=422)
        try:
            listed = provider.list(tab, q, inner)
        except _PROVIDER_ERRORS as exc:
            return _refused(exc)
        rows = [
            {"ref": item.ref.page(), "pos": listed.first + index, **item.fields}
            for index, item in enumerate(listed.items)
        ]
        following = None if listed.next is None else _cursor(listed.next, tab, q)
        return {"rows": rows, "next": following, "what": listed.what}

    @app.get(f"{API}/apps/{{name}}/items/{{item_id}}")
    def get_item(name: str, item_id: str):
        """An app's item opened, as the page shows it."""
        provider = apps.PROVIDERS.get(name)
        if provider is None or not provider.opens:
            return _not_found()
        try:
            opened = provider.open(item_id)
        except _PROVIDER_ERRORS as exc:
            return _refused(exc)
        if opened is None:
            return _not_found()
        return app_view.opened_page(opened)

    @app.get(f"{API}/apps/knowledge/items/{{item_id}}/text")
    def file_text(item_id: str, limit: str | None = None):
        """The text Splash read from a file of Knowledge, for the page alone
        (`knowledge_view.Knowledge.text`): ``{"text", "cut"}``, its first ``limit``
        characters (a whole number from 1, of at most 7 digits), or whole up to
        `MOST_FILE_TEXT` characters, cut back to the end of a word, with ``cut`` true
        when there is more; ``""`` for a file with no words. 404 for an id that is no
        file; 422 ``limit`` for one that is not such a number; 409 ``being_read`` while
        it is being read, ``not_read`` when its reading failed or it can not be read
        now."""
        most = MOST_FILE_TEXT
        if limit is not None:
            if not (limit.isdecimal() and len(limit) <= 7) or int(limit) < 1:
                return JSONResponse({"error": "limit"}, status_code=422)
            most = min(int(limit), MOST_FILE_TEXT)
        try:
            text = apps.PROVIDERS["knowledge"].text(item_id)
        except _PROVIDER_ERRORS as exc:
            return _refused(exc)
        if len(text) <= most:
            return {"text": text, "cut": False}
        return {"text": _cut(text, most), "cut": True}

    @app.get(f"{API}/apps/knowledge/items/{{item_id}}/original")
    def file_original(item_id: str):
        """The bytes of a file of Knowledge as they were added, to be saved, never shown
        in the page: an attachment named after the file, of no type the browser reads
        (`application/octet-stream`, not sniffed). 404 for an id that is no file, or a
        file whose bytes are gone."""
        try:
            data, shown = apps.PROVIDERS["knowledge"].original(item_id)
        except _PROVIDER_ERRORS as exc:
            return _refused(exc)
        return Response(
            data,
            media_type="application/octet-stream",
            headers={
                "Content-Disposition": _attachment(shown),
                "X-Content-Type-Options": "nosniff",
            },
        )

    @app.post(f"{API}/apps/{{name}}/items/{{item_id}}/act")
    def act(name: str, item_id: str, body: Act):
        """A change by hand of an app's item (one of its `actions`): code does it, with
        no model call, and the chat the page names (`thread_id`) gets its quiet line
        (`snapshot.hand_line`); none in a chat that is not there or is being deleted
        (the answer's ``line`` is null). A line for the person about how it went comes
        as ``note`` (`app_view.Noted`). A change that waits on the person's answer to a
        question its source asked answers ``{"asks": {"id", "text"}}``
        (`app_view.Asks`), and nothing is written until the answer ("send_answer")
        ends it, as the change it answers. `text` carries the person's new words to an
        action that takes them (an answer's question id), `fields` an item's new field
        values to an edit (an object of strings), `items` the ids of other items it acts
        with (a list of at most `app_view.MOST_ITEMS` strings). A change of Spaces
        membership needs the same kind of list in `before` for the original set. A
        change whose quiet line tells another action (`app_view.Told`) is written as
        that one. Refused while Splash is away (409 ``away``), while a turn runs in that
        chat or it is held for its save (409 ``busy``), while a question waits on the
        item or on one of `items` (409 ``waiting``), and when the item's state refuses
        the change (409 with the app's word)."""
        provider = apps.PROVIDERS.get(name)
        if provider is None:
            return _not_found()
        if not isinstance(body.action, str) or body.action not in provider.actions:
            return JSONResponse({"error": "action"}, status_code=422)
        thread_id = body.thread_id
        if thread_id is not None and not isinstance(thread_id, str):
            return JSONResponse({"error": "thread_id"}, status_code=422)
        if body.text is not None and not isinstance(body.text, str):
            return JSONResponse({"error": "text"}, status_code=422)
        fields = body.fields
        if fields is not None and not (
            isinstance(fields, dict)
            and all(isinstance(value, str) for value in fields.values())
        ):
            return JSONResponse({"error": "fields"}, status_code=422)
        items = body.items
        placing = name == "knowledge" and body.action == knowledge_view.PLACE
        before = body.before if placing else None
        for field, ids in (("items", items), ("before", before)):
            if ids is not None and not (
                isinstance(ids, list)
                and len(ids) <= app_view.MOST_ITEMS
                and all(isinstance(each, str) for each in ids)
            ):
                return JSONResponse({"error": field}, status_code=422)
        if away():
            return JSONResponse({"error": "away"}, status_code=409)
        if thread_id is not None and (
            live.running(thread_id) or live.held(thread_id) == "saving"
        ):
            return JSONResponse({"error": "busy"}, status_code=409)
        if thread_id is not None and live.deleting(thread_id):
            thread_id = None  # no line: the chat is being deleted
        # The item as its store names it: an id written another way ("042" for 42)
        # names no item, so the ref checked below is the one the change acts on.
        try:
            item = provider.get([item_id]).get(item_id)
            # A removed space can have a pending decision too.
            affected = [*(items or []), *(before or [])]
            others = provider.get(affected, fetch=False) if affected else {}
        except _PROVIDER_ERRORS as exc:
            return _refused(exc)
        if item is None or item.ref.id != item_id:
            return _not_found()
        ref = item.ref
        if snapshot.is_waiting(ref, db_path=db_path):
            return JSONResponse({"error": "waiting"}, status_code=409)
        if others:
            asked = [
                each for q in snapshot.waiting(db_path=db_path) for each in q["refs"]
            ]
            if any(other.ref.page() in asked for other in others.values()):
                return JSONResponse({"error": "waiting"}, status_code=409)
        try:
            if placing and isinstance(provider, knowledge_view.Knowledge):
                changed = provider.act(item_id, body.action, items=items, before=before)
            else:
                changed = provider.act(item_id, body.action, body.text, fields, items)
        except _PROVIDER_ERRORS as exc:
            return _refused(exc)
        if isinstance(changed, app_view.Asks):
            return {"asks": changed.page()}
        # Reviewing an uncertain attempt neither sends mail nor changes its text.
        if name == "mail" and body.action == "acknowledge_send":
            return {"changed": [each.page() for each in changed], "line": None}
        told = changed.action if isinstance(changed, app_view.Told) else None
        line = snapshot.hand_line(
            thread_id,
            name,
            told or _ENDS.get(body.action, body.action),
            changed or [ref],
            db_path=db_path,
            before=item,
        )
        _behind(lambda: _sync_mail(keeper))
        answer = {"changed": [each.page() for each in changed], "line": line}
        if isinstance(changed, app_view.Noted):
            answer["note"] = changed.note
        return answer

    @app.post(f"{API}/apps/knowledge/spaces")
    def make_space(body: NewSpace):
        """Make a space in Knowledge by hand: its ``name`` and ``description``, which
        the app checks (`knowledge_view.Knowledge.make`), with the chat on the screen as
        the optional ``thread_id``, where the quiet line is written
        (`snapshot.hand_line`, as `act` writes one): 201 ``{"changed": [its ref],
        "line"}``. Refused while Splash is away (409 ``away``), while a turn runs in
        that chat or it is held for its save (409 ``busy``); a ``thread_id`` that is not
        words (422 ``thread_id``); a name or description the app can not take (422
        ``text``); a name another space has, in any case (409 ``exists``)."""
        thread_id = body.thread_id
        if thread_id is not None and not isinstance(thread_id, str):
            return JSONResponse({"error": "thread_id"}, status_code=422)
        if away():
            return JSONResponse({"error": "away"}, status_code=409)
        if thread_id is not None and (
            live.running(thread_id) or live.held(thread_id) == "saving"
        ):
            return JSONResponse({"error": "busy"}, status_code=409)
        if thread_id is not None and live.deleting(thread_id):
            thread_id = None  # no line: the chat is being deleted
        try:
            ref = apps.PROVIDERS["knowledge"].make(body.name, body.description)
        except _PROVIDER_ERRORS as exc:
            return _refused(exc)
        line = snapshot.hand_line(
            thread_id, "knowledge", knowledge_view.MAKE, [ref], db_path=db_path
        )
        return JSONResponse({"changed": [ref.page()], "line": line}, status_code=201)

    @app.post(f"{API}/apps/knowledge/files")
    async def add_file(request: Request):
        """Add a file to Knowledge by hand: one file, the form's ``file`` part, with the
        chat on the screen as its optional ``thread_id`` field, where the quiet line is
        written (`snapshot.hand_line`, as `act` writes one). The file is handed to the
        ingestion front door (`_add_file`) and the call answers at once, 201
        ``{"changed": [its ref], "line"}``; the file reader reads it after. Its name is
        the part's file name without any folder (`_file_name`), kept as words: the file
        is stored under a name of the app's own. Refused while Splash is away (409
        ``away``), while a turn runs in that chat or it is held for its save (409
        ``busy``); a name with a control character (422 ``name``); a name that does not
        end in one of `FILE_KINDS` (415 ``type``); over `MAX_FILE_BYTES` (413
        ``too_big``); no bytes (422 ``empty``); the same bytes already read or being
        read (409 ``exists``); a body that is not a form of one ``file`` part and at
        most a ``thread_id`` of words (422 ``file``)."""
        if away():
            return JSONResponse({"error": "away"}, status_code=409)
        claimed = request.headers.get("content-type", "")
        if claimed.partition(";")[0].strip().lower() != "multipart/form-data":
            return JSONResponse({"error": "file"}, status_code=422)
        try:
            form = await _form(request)
        except _TooBig:
            return JSONResponse({"error": "too_big"}, status_code=413)
        except (MultiPartException, KeyError):  # KeyError: a form with no boundary
            return JSONResponse({"error": "file"}, status_code=422)
        try:
            upload = form.get("file")
            thread_id = form.get("thread_id")
            # a second file, as `thread_id` or any other, is refused by the form's read
            if not isinstance(upload, UploadFile) or isinstance(thread_id, UploadFile):
                return JSONResponse({"error": "file"}, status_code=422)
            if thread_id is not None and (
                live.running(thread_id) or live.held(thread_id) == "saving"
            ):
                return JSONResponse({"error": "busy"}, status_code=409)
            name = _file_name(upload.filename)
            if not _plain(name):
                return JSONResponse({"error": "name"}, status_code=422)
            kind = PurePosixPath(name).suffix.lower()
            if kind not in FILE_KINDS:
                return JSONResponse({"error": "type"}, status_code=415)
            data = await upload.read()
        finally:
            await form.close()
        if len(data) > MAX_FILE_BYTES:
            return JSONResponse({"error": "too_big"}, status_code=413)
        if not data:
            return JSONResponse({"error": "empty"}, status_code=422)

        def add() -> str | None:
            with adding:
                return _add_file(data, name, kind)

        doc_id = await asyncio.to_thread(add)
        if doc_id is None:
            return JSONResponse({"error": "exists"}, status_code=409)
        ref = app_view.Ref("file", f"file-{doc_id}")
        if thread_id is not None and live.deleting(thread_id):
            thread_id = None  # no line: the chat is being deleted
        line = await asyncio.to_thread(
            snapshot.hand_line,
            thread_id,
            "knowledge",
            "add_file",
            [ref],
            db_path=db_path,
        )
        return JSONResponse({"changed": [ref.page()], "line": line}, status_code=201)

    @app.get(f"{API}/threads/{{thread_id}}/events")
    def join(thread_id: str, after: Annotated[int, Query(ge=0)] = 0):
        _, live = runtime()
        run = live.get(thread_id)
        if run is None:
            return Response(status_code=204)
        return _stream(run, after)

    @app.post(f"{API}/prepare", status_code=204)
    def prepare() -> None:
        """Today opens: what a new chat begins with is made ready, as after every request
        that may have changed it (`KeepsTheTop`). There is nothing else to do."""

    @app.post(f"{API}/threads/{{thread_id}}/stop")
    def stop(thread_id: str) -> dict:
        _, live = runtime()
        return {"stopped": live.stop(thread_id)}

    @app.post(f"{API}/threads/{{thread_id}}/take-back")
    def take_back(thread_id: str, message: TakeBack):
        """Take the chat's latest message back, when it was sent `open` and nothing has
        come of it yet (`runs.Runs.take_back`)."""
        if chat(thread_id) is None:
            return _not_found()
        _, live = runtime()
        return {"taken": live.take_back(thread_id, message.client_id)}

    @app.post(f"{API}/threads/{{thread_id}}/turns/{{turn_id}}/unnote", status_code=204)
    def unnote(thread_id: str, turn_id: str):
        """Take back what the message of this turn changed in the notes about the person
        (`owner.untell`)."""
        db_path, _ = runtime()
        if chat(thread_id) is None:
            return _not_found()
        owner.untell(db_path, thread_id, {turn_id}, mark=True)

    @app.get(f"{API}/threads/{{thread_id}}/speech")
    def speech(thread_id: str, client_id: str):
        """The answer of the run that the message `client_id` started in the chat, read
        aloud (`_speech_stream`). 404 when that run is not known here or is not
        spoken; 409 when its speech has a reader already."""
        _, live = runtime()
        run = live.get(thread_id)
        if run is None or run.client_id != client_id or run.speech is None:
            return _not_found()
        if not run.speech.claim():
            return JSONResponse({"error": "taken"}, status_code=409)
        return _speech_stream(run.speech)

    @app.post(f"{API}/threads/{{thread_id}}/speech/played", status_code=204)
    def speech_played(thread_id: str, client_id: str) -> Response:
        """The page finished playing the answer of the run the message `client_id`
        started in the chat, or stopped it (`Speech.played`): a picture or a video
        held for it may start. 404 when that run is not known here or is not
        spoken."""
        _, live = runtime()
        run = live.get(thread_id)
        if run is None or run.client_id != client_id or run.speech is None:
            return _not_found()
        run.speech.played()
        return Response(status_code=204)

    @app.post(f"{API}/jobs/{{job_id}}/speech")
    async def job_speech(job_id: str):
        """What Splash says of an ended job (`media_jobs.said`), read aloud as a run's
        answer is (`_speech_stream`), once. It waits, at most `VOICE_BACK_SECONDS`,
        for the voice put away while the job was made to be back. 404 when there is no
        such job, it has nothing said, or the speech-out engine is not installed; 409
        ``voice_off`` while voice is not switched on or its engines are not loaded;
        ``busy`` while a turn runs in its chat or its chat's answer is still being
        spoken; ``spoken`` once it was read aloud."""
        db_path, live = runtime()
        job = await asyncio.to_thread(media_jobs.get, job_id, db_path=db_path)
        line = None if job is None else media_jobs.said(job)
        if line is None or not speaking:
            return _not_found()
        deadline = time.monotonic() + VOICE_BACK_SECONDS
        while not speak_ready() and time.monotonic() < deadline:
            if not chosen["voice_on"] or speech_engines.state() not in (
                speech_engines.lifecycle.LOADING,
                speech_engines.lifecycle.UNLOADED,
            ):
                break  # switched off, failed, or ready
            await asyncio.sleep(VOICE_BACK_POLL_SECONDS)
        if not speak_ready():
            return JSONResponse({"error": "voice_off"}, status_code=409)
        if live.running(job.thread_id) or not live.speech_over(job.thread_id):
            return JSONResponse({"error": "busy"}, status_code=409)
        session = private_chat.current()
        spoken_jobs = session.spoken if session else said_aloud
        with said_aloud_lock:
            if job_id in spoken_jobs:
                return JSONResponse({"error": "spoken"}, status_code=409)
            spoken_jobs.add(job_id)
        return _speech_stream(read_aloud(line))

    @app.get(f"{API}/voice")
    def get_voice() -> dict:
        """What the app can do by voice at the moment: turn speech into words
        (`listen`) and read an answer aloud (`speak`), each while its engine is
        installed, voice is switched on and the engines are loaded; where voice is
        (`voice_state`); and,
        whenever the speech-out engine is installed, the sample rate of its speech
        (else null) and the voices, styles and paces it can speak in, in the engine's
        order (else none)."""
        can_listen = listen_ready()
        return {
            "listen": can_listen,
            "speak": speak_ready(),
            **(
                {"streaming": True}
                if can_listen and speech_engines.stt.streaming_available()
                else {}
            ),
            "state": voice_state(),
            "sample_rate": speech_engines.tts.SAMPLE_RATE if speaking else None,
            "voices": offered["voices"] if offered else [],
            "styles": offered["styles"] if offered else [],
            "paces": offered["paces"] if offered else [],
        }

    @app.post(f"{API}/voice/preview")
    def preview(playful: bool = False):
        """The saved voice, heard: `PREVIEW_LINE` read aloud in it, as a run's speech
        is (`_speech_stream`), timed from this request. 404 when the speech-out engine
        is not installed; 409 ``voice_off`` while voice is not switched on or its
        engines are not loaded. A preview cancels the one before it; a run's speech is
        not touched."""
        if not speaking:
            return _not_found()
        if not speak_ready():
            return JSONResponse({"error": "voice_off"}, status_code=409)
        return _speech_stream(previewing.start(voice_saved(), playful))

    @app.post(f"{API}/voice/transcribe")
    async def transcribe(request: Request):
        """The words of a clip the page recorded (WAV, at most `MAX_CLIP_BYTES`), and
        the time the engine took (`ms`). Empty words when nothing was heard. 503 when
        the speech-in engine is not installed; 409 ``voice_off`` while voice is not
        switched on or its engines are not loaded (also when they are unloaded while
        the clip waits for the engine)."""
        if not listening:
            return JSONResponse({"error": "unavailable"}, status_code=503)
        if not listen_ready():
            return JSONResponse({"error": "voice_off"}, status_code=409)
        clip = bytearray()
        async for part in request.stream():
            clip += part
            if len(clip) > MAX_CLIP_BYTES:
                return JSONResponse({"error": "too_large"}, status_code=413)
        began = time.monotonic()
        try:
            text = await asyncio.to_thread(speech_engines.recognize, bytes(clip))
        except speech_engines.NotLoaded:
            return JSONResponse({"error": "voice_off"}, status_code=409)
        return {"text": text, "ms": round((time.monotonic() - began) * 1000)}

    @app.post(f"{API}/voice/timings", status_code=204)
    def timings(body: Timings) -> None:
        """Append the stopwatch of a spoken turn to `TIMINGS_FILE`, with the time it
        came."""
        if private_chat.current() is not None:
            return
        line = {
            "at": datetime.now(UTC).isoformat(),
            **body.model_dump(exclude_none=True),
        }
        with timing, (db_path.parent / TIMINGS_FILE).open("a") as file:
            file.write(json.dumps(line) + "\n")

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
                if desktop and page == dist.resolve() / "index.html":
                    return Response(
                        page.read_bytes().replace(
                            b"<html ", b"<html data-splash-personal ", 1
                        ),
                        media_type="text/html",
                        headers={"Cache-Control": "no-store"},
                    )
                return FileResponse(page, headers={"Cache-Control": "no-cache"})
        return await http_exception_handler(request, exc)

    return app
