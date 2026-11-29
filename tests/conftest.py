import pytest

from assistant import clock, deliberation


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
    monkeypatch.setattr(deliberation, "_difficulty", lambda request: "low")
    monkeypatch.setattr(deliberation, "FORCED", None)
