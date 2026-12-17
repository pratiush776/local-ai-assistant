"""Exercise the demo startup contract without Ollama, a browser or any account."""

import importlib.util
import sys
from pathlib import Path
from unittest.mock import MagicMock, Mock

import pytest


@pytest.fixture
def demo(monkeypatch, tmp_path):
    path = Path(__file__).resolve().parents[1] / "experiments/splash_demo.py"
    spec = importlib.util.spec_from_file_location("splash_demo", path)
    launcher = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(launcher)
    monkeypatch.setattr(launcher, "ROOT", tmp_path)
    monkeypatch.setattr(launcher.socket, "socket", MagicMock())
    monkeypatch.setattr(launcher, "local_json", Mock())
    monkeypatch.setattr(launcher.subprocess, "run", Mock())
    monkeypatch.setattr(launcher.subprocess, "Popen", MagicMock())
    site = tmp_path / "web/dist"
    site.mkdir(parents=True)
    (site / "index.html").touch()
    return launcher


@pytest.fixture
def morning():
    return {
        "name": "Ren",
        "night_status": "ready",
        "minutes_free": 97,
        "ideas": [{"id": "a", "minutes": 24}, {"id": "b", "minutes": 7}],
        "suggested_id": "a",
    }


def test_two_items_do_not_guarantee_a_ready_demo(demo, morning):
    assert demo.ready(morning)
    for key, value in (
        ("night_status", "partial"),
        ("minutes_free", 14),
        ("suggested_id", "b"),
        ("nudge", {"title": "uninvited"}),
        ("ideas", None),
    ):
        assert not demo.ready({**morning, key: value})


def test_busy_port_does_not_start_a_second_server(demo):
    sock = demo.socket.socket.return_value.__enter__.return_value
    sock.bind.side_effect = OSError("busy")
    with pytest.raises(SystemExit, match="8091"):
        demo.preflight("example")
    demo.local_json.assert_not_called()
    demo.subprocess.Popen.assert_not_called()


def test_server_and_model_must_be_available_locally(demo):
    demo.local_json.side_effect = ConnectionRefusedError
    with pytest.raises(SystemExit, match="Start local Ollama"):
        demo.preflight("example")
    demo.local_json.side_effect = None
    demo.local_json.return_value = {"models": []}
    with pytest.raises(SystemExit, match="ollama pull example"):
        demo.preflight("example")
    demo.subprocess.Popen.assert_not_called()


@pytest.mark.parametrize("count", [0, 1, 2])
def test_disposable_session_opens_only_when_both_suggestions_are_ready(
    demo, monkeypatch, count, morning
):
    monkeypatch.setattr(sys, "argv", ["demo", "--model", "example"])
    monkeypatch.setenv("ASSISTANT_DB_PATH", "unused")
    morning["ideas"] = morning["ideas"][:count]
    demo.local_json.side_effect = [
        {"models": [{"name": "example:latest"}, {"name": "nomic-embed-text:latest"}]},
        {"capabilities": ["completion", "tools"]},
        {"capabilities": ["embedding"]},
        {"morning": morning},
        {"model": "ready", "demo_at": "2026-12-16T08:48:00"},
    ]
    prep = Mock()
    prep.wait.return_value = prep.poll.return_value = 0
    server = Mock()
    server.poll.return_value = None
    demo.subprocess.Popen.side_effect = [prep, server]
    if count == 2:
        demo.main()
        demo.subprocess.run.assert_called_once_with(
            ["/usr/bin/open", demo.URL], check=False
        )
    else:
        with pytest.raises(SystemExit, match="both demo activities"):
            demo.main()
        demo.subprocess.run.assert_not_called()
        server.terminate.assert_called_once()
    first, second = demo.subprocess.Popen.call_args_list
    assert first.kwargs == second.kwargs
    assert "ASSISTANT_DB_PATH" not in first.kwargs["env"]
    scratch = first.kwargs["cwd"]
    assert first.kwargs["env"]["HOME"] == str(scratch)
    assert str(scratch / "profile") in first.args[0]
    assert "--product" in second.args[0]
    assert first.args[0][:-1] == second.args[0][:-2]
    assert first.args[0][-1] == "--prepare"
    assert second.args[0][-2:] == ["--port", "8091"]
    assert not scratch.exists()


@pytest.mark.parametrize(
    "status",
    [
        {"model": "ready"},
        {"model": "ready", "demo_at": "2026-12-16T08:48:00", "initiative_chat": True},
        {"model": "ready", "demo_at": "2026-12-16T08:48:00", "decision_chat": True},
        {"model": "unreachable", "demo_at": "2026-12-16T08:48:00"},
    ],
)
def test_ready_morning_alone_cannot_pass_for_the_full_assistant(demo, morning, status):
    demo.local_json.side_effect = [{"morning": morning}, status]
    server = Mock()
    server.poll.return_value = None
    with pytest.raises(SystemExit):
        demo.wait_ready(server)


@pytest.mark.parametrize(
    ("shown", "error"),
    [
        ({"capabilities": ["completion"]}, "tools"),
        ({"remote_model": "example"}, "locally installed"),
        ({"capabilities": ["completion", "tools"]}, "nomic-embed-text"),
    ],
)
def test_require_local_chat_tools_and_knowledge(demo, shown, error):
    demo.local_json.side_effect = [{"models": [{"name": "example"}]}, shown]
    with pytest.raises(SystemExit, match=error):
        demo.preflight("example")
    demo.subprocess.Popen.assert_not_called()
