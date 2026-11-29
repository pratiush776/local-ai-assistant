import pytest

from assistant import deliberation


@pytest.fixture(autouse=True)
def _offline_difficulty(monkeypatch):
    """Keep the deliberation layer offline and deterministic in tests: the difficulty
    classifier otherwise makes a model call. Default it to "low" and reset the human
    toggle; tests that exercise the classifier or the toggle override these."""
    monkeypatch.setattr(deliberation, "_difficulty", lambda request: "low")
    monkeypatch.setattr(deliberation, "FORCED", None)
