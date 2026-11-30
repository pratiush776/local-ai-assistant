import os
import sqlite3
import tempfile
from pathlib import Path

# ---------- the suite never touches the owner's data ----------
#
# The code's data paths default to files under ./data, and tests run from the repository
# root: in the owner's checkout those defaults are the LIVE application database, the
# live knowledge index, the real traces and the stored files. Passing `db_path` in each
# test is not a guarantee: one call that forgets it writes into live data (it happened:
# a start-up step run with the default path migrated the live database).
#
# So, before anything of the package is imported (every module binds its default path
# at import): the application database is a scratch file for the whole session, and
# opening either live database through sqlite3 fails loudly instead of succeeding.
_SCRATCH = Path(tempfile.mkdtemp(prefix="assistant-tests-"))
os.environ["ASSISTANT_DB_PATH"] = str(_SCRATCH / "assistant.db")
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

import httpx
import pytest
from fake_model_server import FakeModelServer

from assistant import clock, deliberation, storage
from assistant.models import gateway
from assistant.retrieval import sqlite as retrieval_sqlite
from assistant.trace import recorder

# The other places the code writes by default: the knowledge index and the per-turn
# traces. Module variables read at each call, so setting them here moves them for the
# whole session.
assert storage.APP_DB_PATH == _SCRATCH / "assistant.db", storage.APP_DB_PATH
retrieval_sqlite.DB_PATH = _SCRATCH / "rag.db"
recorder.TRACE_DIR = _SCRATCH / "traces"
recorder.CHUNKS_FILE = recorder.TRACE_DIR / "chunks.jsonl"


def _no_model_server(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("tests run without a model server", request=request)


# Set once, at import — before any test module (and anything it imports) can make a call:
# the suite never reaches a real model server, whether or not one is running on this
# machine, and never writes into the real per-call log. A test that wants the model to
# answer asks for the `model_server` fixture.
_OFFLINE = httpx.MockTransport(_no_model_server)
gateway.use_transport(_OFFLINE)
gateway.remove_listener(gateway.log_call)


@pytest.fixture(autouse=True)
def _persona_clock(monkeypatch):
    """Pin 'today' to the persona anchor so tests that assert behaviour against Emma's
    (2024-dated) fixtures see a matching clock. The runtime default is the REAL date; a test
    about the real clock overrides this env."""
    monkeypatch.setenv("ASSISTANT_TODAY", clock.PERSONA_ANCHOR)


@pytest.fixture(autouse=True)
def _offline_difficulty(monkeypatch):
    """Keep the deliberation layer offline and deterministic in tests: the difficulty
    classifier otherwise makes a model call. Default it to "low" and reset the human
    toggle; tests that exercise the classifier or the toggle override these."""
    monkeypatch.setattr(deliberation, "_difficulty", lambda request, **_: "low")
    monkeypatch.setattr(deliberation, "FORCED", None)


@pytest.fixture(autouse=True)
def _fresh_gateway(monkeypatch):
    """Every test starts with the gateway's process-wide state as a new process has it:
    the default model, the finite keep-alive, nothing loaded, no call holding a gate."""
    monkeypatch.setattr(gateway, "_primary_model", gateway.DEFAULT_MODEL)
    monkeypatch.setattr(gateway, "_keep_alive", gateway.KEEP_ALIVE_DEFAULT)
    monkeypatch.setattr(gateway, "_loaded", set())
    monkeypatch.setattr(gateway, "_gates", {})


@pytest.fixture
def model_server():
    """A scripted model server as the gateway's transport (see fake_model_server.py)."""
    server = FakeModelServer()
    gateway.use_transport(httpx.MockTransport(server.handle))
    yield server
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
