import os
import sqlite3
import tempfile
import time
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace

# ---------- the suite never touches the owner's data ----------
#
# The code's data paths default to files under ./data, and tests run from the repository
# root: in the owner's checkout those defaults are the LIVE application database, the
# live knowledge index, the real traces and the stored files. Passing `db_path` in each
# test is not a guarantee: one call that forgets it writes into live data (it happened:
# a start-up step run with the default path migrated the live database).
#
# So, before anything of the package is imported (every module binds its default path
# at import): the application database and the settings of the outside servers are
# scratch files for the whole session, and opening either live database through
# sqlite3 fails loudly instead of succeeding. The machine file is an empty scratch one
# (no pictures, no voice), never the one this Mac runs on.
_SCRATCH = Path(tempfile.mkdtemp(prefix="assistant-tests-"))
os.environ["ASSISTANT_DB_PATH"] = str(_SCRATCH / "assistant.db")
os.environ["ASSISTANT_CONNECTIONS"] = str(_SCRATCH / "connections.json")
(_SCRATCH / "machine.toml").touch()
os.environ["ASSISTANT_MACHINE"] = str(_SCRATCH / "machine.toml")
_LIVE_DATABASES = {
    (Path.cwd() / "data" / name).resolve() for name in ("assistant.db", "rag.db")
}
_real_connect = sqlite3.connect


def _never_the_live_data(database, *args, **kwargs):
    target = os.fsdecode(database) if not isinstance(database, str) else database
    if target.startswith("file:"):
        target = target[len("file:") :].split("?", 1)[0]
    if target != ":memory:" and Path(target).resolve() in _LIVE_DATABASES:
        raise RuntimeError(
            f"a test tried to open the owner's live database ({target}): pass a "
            "scratch path, or rely on the session's scratch default"
        )
    return _real_connect(database, *args, **kwargs)


sqlite3.connect = _never_the_live_data

# ---------- the suite never touches the real Keychain ----------
#
# A server's sign-in is kept in the macOS Keychain. In the suite every Keychain call
# fails, in this process and in any child process, unless a test asks for the
# in-memory one (`memory_keychain`); `_no_real_keychain` checks that before each test.
os.environ["PYTHON_KEYRING_BACKEND"] = "keyring.backends.fail.Keyring"

import keyring
from keyring.backend import KeyringBackend
from keyring.backends import fail
from keyring.errors import PasswordDeleteError

keyring.set_keyring(fail.Keyring())

import httpx
import pytest
from fake_model_server import MARK, FakeModelServer

from assistant import clock, ingest, mcp, storage
from assistant.ingest import blobs
from assistant.mcp import demo
from assistant.models import gateway, kept, server
from assistant.retrieval import sqlite as retrieval_sqlite
from assistant.trace import recorder

# The other places the code writes by default: the knowledge index, the stored bytes of
# the files, the per-turn traces and the per-call log (which a delete rewrites, even with
# its listener off). Module variables read at each call, so setting them here moves them
# for the whole session.
assert storage.APP_DB_PATH == _SCRATCH / "assistant.db", storage.APP_DB_PATH
retrieval_sqlite.DB_PATH = _SCRATCH / "rag.db"
blobs.store = blobs.LocalBlobStore(_SCRATCH / "blobs")
recorder.TRACE_DIR = _SCRATCH / "traces"
gateway.CALL_LOG_DIR = _SCRATCH / "traces" / "model_calls"


def _no_model_server(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("tests run without a model server", request=request)


# Set once, at import — before any test module (and anything it imports) can make a call:
# the suite never reaches a real model server, whether or not one is running on this
# machine, and never writes into the real per-call log. A test that wants the model to
# answer asks for the `model_server` fixture.
_OFFLINE = httpx.MockTransport(_no_model_server)
gateway.use_transport(_OFFLINE)
gateway.remove_listener(gateway.log_call)

# And it never starts one: Splash's own servers have no engine here, so a test that puts
# real HTTP back without a server of its own fails instead of loading 8 GB.
_NO_ENGINE = _SCRATCH / "no-engine"
server.chat = server.Server(_SCRATCH / "no-model", (), engine=_NO_ENGINE)
server.embeddings = server.Server(_SCRATCH / "no-model", (), engine=_NO_ENGINE)


# ---------- the door: started, not connected ----------
#
# The suite runs with the door started as the app starts it, but not connected: the
# menu holds the mail entries everywhere (the demo `gmail` server stands in, the
# connections file above does not exist), no process is launched by accident, and a
# call to an unconnected mail tool says the server is not connected. Started before
# the tests are collected: a test module reads the tool list at collection.
_SUITE_CONNECTIONS = _SCRATCH / "connections.json"


def pytest_configure(config):
    mcp.start(_SUITE_CONNECTIONS, connect=False)


def pytest_unconfigure(config):
    mcp.stop()


@pytest.fixture
def door_of_its_own():
    """For a test that starts the door itself: the suite's door is stopped for the test
    and started again after it, as it was."""
    mcp.stop()
    yield
    mcp.stop()
    mcp.start(_SUITE_CONNECTIONS, connect=False)


def _settled(hub, server) -> None:
    """Wait for the server's first connect to end (ready or down), at most its connect
    deadline, so a test reads its state as settled."""
    deadline = time.monotonic() + server.connect_seconds
    while time.monotonic() < deadline and any(
        s.state == "starting" for s in hub.status()
    ):
        time.sleep(0.02)


@pytest.fixture(scope="module")
def demo_mail():
    """Mail served for the test module: the Gmail double over the demo mailbox, on the
    persona's day, through the door. Its hub, connected."""
    server = demo.gmail(today=clock.PERSONA_ANCHOR)
    with mcp.connected([server]) as hub:
        _settled(hub, server)
        yield hub


@pytest.fixture
def mail_from():
    """Mail served for one test from a mailbox file of its own: `mail_from(path)`
    connects the Gmail double over `path`, on the persona's day, until the test ends,
    and gives back its hub, connected."""
    with ExitStack() as stack:

        def connect(mailbox: Path):
            server = demo.gmail(mailbox=mailbox, today=clock.PERSONA_ANCHOR)
            hub = stack.enter_context(mcp.connected([server]))
            _settled(hub, server)
            return hub

        yield connect


class MemoryKeychain(KeyringBackend):
    """A Keychain held in memory, for one test (`memory_keychain`)."""

    priority = 0

    def __init__(self) -> None:
        super().__init__()
        self.items: dict[tuple[str, str], str] = {}

    def get_password(self, service, username):
        return self.items.get((service, username))

    def set_password(self, service, username, password):
        self.items[(service, username)] = password

    def delete_password(self, service, username):
        if self.items.pop((service, username), None) is None:
            raise PasswordDeleteError("no such item")


@pytest.fixture(autouse=True)
def _no_real_keychain():
    """Every test starts with the Keychain that always fails."""
    assert isinstance(keyring.get_keyring(), fail.Keyring), keyring.get_keyring()


@pytest.fixture
def memory_keychain():
    """An in-memory Keychain for the test; the failing one is put back after it."""
    kept = MemoryKeychain()
    keyring.set_keyring(kept)
    yield kept
    keyring.set_keyring(fail.Keyring())


@pytest.fixture(autouse=True)
def _persona_clock(monkeypatch):
    """Pin 'today' to the persona anchor so tests that assert behaviour against Emma's
    (2024-dated) fixtures see a matching clock. The runtime default is the REAL date; a test
    about the real clock overrides this env."""
    monkeypatch.setenv("ASSISTANT_TODAY", clock.PERSONA_ANCHOR)


@pytest.fixture(autouse=True)
def _us_clock(monkeypatch):
    """Pin the clock's style to the US one (12-hour, month first), so no test depends on
    how the machine's clock is set; a test about another style sets its own."""
    monkeypatch.setenv("ASSISTANT_CLOCK", "us")


class Behind:
    """The work code started behind a call (`api.app._behind`), held for the test."""

    def __init__(self) -> None:
        self.work: list = []

    def run(self) -> None:
        """Run the work held, in the order it was started, and any it starts."""
        while self.work:
            self.work.pop(0)()


@pytest.fixture(autouse=True)
def behind(monkeypatch):
    """Work code starts behind a call on a thread of its own (`api.app._behind`:
    bringing the copy of the mail up to date) runs only when the test runs it
    (`behind.run()`), so no test sees a call it did not ask for, or one made after it
    ended."""
    from assistant.api import app

    held = Behind()
    monkeypatch.setattr(app, "_behind", held.work.append)
    return held


@pytest.fixture(autouse=True)
def file_reader(monkeypatch):
    """The file reader the app starts (`ingest.start_worker`) and stops is not started:
    the starts and stops are counted instead, so no test's app reads a file it did not
    add, from the session's shared queue, with the real reader. A test that wants it
    running puts the real ones back, with a reader of its own (`worker.process_one`)."""
    seen = SimpleNamespace(started=0, stopped=0)

    def start() -> None:
        seen.started += 1

    def stop() -> None:
        seen.stopped += 1

    monkeypatch.setattr(ingest, "start_worker", start)
    monkeypatch.setattr(ingest, "stop_worker", stop)
    return seen


class PaceClock:
    """A clock for Google's pace (`mail_copy._Pace`) that never really waits: a sleep
    moves it on by the time slept."""

    def __init__(self) -> None:
        self.at = 0.0

    def now(self) -> float:
        return self.at

    def sleep(self, seconds: float) -> None:
        self.at += seconds


@pytest.fixture(autouse=True)
def _no_texts_kept(monkeypatch):
    """Every test starts as the app does: with no text of a screen kept in memory
    (`agent.snapshot.keep`), since tests share the ids of their chats and messages."""
    from assistant.agent import snapshot

    monkeypatch.setattr(snapshot, "_texts", {})


@pytest.fixture(autouse=True)
def _empty_mail_copy(monkeypatch):
    """Every test starts with the copy of the mailbox empty (`mail_copy.erase`): it
    lives in the session's scratch database, so a test would otherwise read the mail
    an earlier one kept. Google's pace (`mail_copy.PACE`) is timed by a clock of the
    test's own, so no test really sleeps."""
    from assistant import mail_copy

    clock = PaceClock()
    monkeypatch.setattr(mail_copy, "PACE", mail_copy._Pace(clock.now, clock.sleep))
    # and with the sync not resting from a limit an earlier test met
    monkeypatch.setattr(mail_copy, "_rests", 0)
    monkeypatch.setattr(mail_copy, "_rest_until", 0.0)
    mail_copy.erase()


@pytest.fixture(autouse=True)
def _fresh_gateway(monkeypatch):
    """Every test starts with the gateway's process-wide state as a new process has it:
    no call holding the gate, the models not put away, nothing known of what its places
    have read. A pause (`wait_unwanted`) is over at once."""
    monkeypatch.setattr(gateway, "_gate", gateway._Gate())
    monkeypatch.setattr(gateway, "_QUIET_SECONDS", 0.01)
    monkeypatch.setattr(gateway, "_away", False)
    files = kept.Files()
    monkeypatch.setattr(gateway, "_files", files)
    for number, place in enumerate(gateway.PLACES):
        monkeypatch.setitem(gateway._places, place, kept.Place(number, files))


@pytest.fixture(autouse=True)
def _nothing_reads_on():
    """No test leaves the worker that reads ahead running (`agent.reading`)."""
    yield
    from assistant.agent import reading

    reading.stop()


@pytest.fixture
def model_server(monkeypatch):
    """A scripted model server as the gateway's transport (see fake_model_server.py)."""
    fake = FakeModelServer()
    monkeypatch.setattr(server.chat, "mark", lambda: MARK)
    gateway.use_transport(httpx.MockTransport(fake.handle))
    yield fake
    gateway.use_transport(_OFFLINE)


@pytest.fixture
def keeping(tmp_path, monkeypatch):
    """A scripted model server that keeps what its places have read in files, as
    Splash's own does: its `folder` is this test's."""
    fake = FakeModelServer(tmp_path / "reading")
    fake.folder.mkdir()
    monkeypatch.setattr(server.chat, "reading", fake.folder)
    monkeypatch.setattr(server.chat, "mark", lambda: MARK)
    gateway.use_transport(httpx.MockTransport(fake.handle))
    yield fake
    gateway.use_transport(_OFFLINE)


@pytest.fixture
def real_http():
    """Let the gateway use real sockets for one test (against a listener the test owns
    on localhost — still no model server)."""
    gateway.use_transport(None)
    yield
    gateway.use_transport(_OFFLINE)


@pytest.fixture
def model_calls():
    """The per-call records the gateway emits during the test, in order."""
    records: list[dict] = []
    gateway.add_listener(records.append)
    yield records
    gateway.remove_listener(records.append)


@pytest.fixture
def asks_first(monkeypatch):
    """A chat in the app asks before every change, as it does in a turn that has read
    text written by others (`engine._at_once`)."""
    from assistant import surface
    from assistant.api import runs

    monkeypatch.setattr(runs, "settings", surface.settings)
