import httpx
import pytest
from fake_model_server import FakeModelServer

from assistant import clock, deliberation
from assistant.models import gateway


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
