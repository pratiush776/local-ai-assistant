"""Exercise the demo startup contract without Ollama, a browser or any account."""

import importlib.util
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

import pytest

ROOT = Path(__file__).resolve().parents[1]


def script(name):
    path = ROOT / "experiments" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    launcher = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(launcher)
    return launcher


@pytest.fixture
def demo(monkeypatch, tmp_path):
    launcher = script("splash_demo")
    monkeypatch.setenv("HOME", str(tmp_path))
    for key in ("HF_HOME", "HF_HUB_CACHE", "ASSISTANT_MACHINE"):
        monkeypatch.delenv(key, raising=False)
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
        "name": "Maya",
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


@pytest.mark.parametrize(
    ("count", "port"), [(0, 8091), (1, 8091), (2, 8091), (2, 8094)]
)
def test_disposable_session_opens_only_when_both_suggestions_are_ready(
    demo, monkeypatch, count, port, morning
):
    extra = ["--port", str(port)] if port != 8091 else []
    monkeypatch.setattr(sys, "argv", ["demo", "--model", "example", *extra])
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
            ["/usr/bin/open", f"http://127.0.0.1:{port}/today"], check=False
        )
    else:
        with pytest.raises(SystemExit, match="both demo activities"):
            demo.main()
        demo.subprocess.run.assert_not_called()
        server.terminate.assert_called_once()
    first, second = demo.subprocess.Popen.call_args_list
    scratch = first.kwargs["cwd"]
    for call in (first, second):
        assert call.kwargs["cwd"] == scratch
        assert call.kwargs["env"]["HOME"] == str(scratch)
        assert "ASSISTANT_DB_PATH" not in call.kwargs["env"]
    demo.socket.socket.return_value.__enter__.return_value.bind.assert_called_once_with(
        ("127.0.0.1", port)
    )
    assert [call.args[0] for call in demo.local_json.call_args_list[-2:]] == [
        port,
        port,
    ]
    assert str(scratch / "profile") in first.args[0]
    assert "--product" in second.args[0]
    assert second.args[0][second.args[0].index("--persona") + 1] == "maya"
    assert first.args[0][:-1] == second.args[0][:-2]
    assert first.args[0][-1] == "--prepare"
    assert second.args[0][-2:] == ["--port", str(port)]
    assert not scratch.exists()


@pytest.mark.parametrize(
    ("custom", "direct"), [(False, False), (True, False), (False, True)]
)
def test_sample_profile_uses_installed_engines_without_personal_settings(
    demo, tmp_path, monkeypatch, custom, direct
):
    mira = script("mira_morning")
    scratch = tmp_path / "profile"
    hub = tmp_path / ".cache/huggingface/hub"
    machine = tmp_path / "Library/Application Support/Splash/machine.toml"
    if custom:
        hub = tmp_path / "weights"
        machine = tmp_path / "custom.toml"
        monkeypatch.setenv("HF_HUB_CACHE", str(hub))
        monkeypatch.setenv("ASSISTANT_MACHINE", str(machine))
    hub.mkdir(parents=True)
    machine.parent.mkdir(parents=True, exist_ok=True)
    machine.write_bytes((ROOT / "docs/machine.example.toml").read_bytes())
    for key in (
        "GOOGLE_TOKEN",
        "HF_TOKEN",
        "ASSISTANT_CONNECTIONS",
        "ASSISTANT_DB_PATH",
    ):
        monkeypatch.setenv(key, "private")
    monkeypatch.setattr(demo.shutil, "which", lambda cmd: "/tools/bin/ffmpeg")
    audit = Mock()
    monkeypatch.setattr(sys, "addaudithook", audit)
    with demo.child(["python", "--product"], scratch):
        env = demo.subprocess.Popen.call_args.kwargs["env"]
    assert "private" not in env.values()
    assert env["HF_HUB_CACHE"] == str(hub.resolve())
    assert {"/opt/homebrew/bin", "/tools/bin"} <= set(env["PATH"].split(os.pathsep))
    with patch.dict(os.environ, {} if direct else env, clear=not direct):
        args = SimpleNamespace(product=True, prepare=False, week=True)
        mira.configure_profile(
            args, scratch / "data/assistant.db", scratch / "connections.json"
        )
        assert os.environ["HOME"] == str(scratch)
        assert "private" not in os.environ.values()
        assert os.environ["HF_HUB_CACHE"] == str(hub.resolve())
        assert os.environ["ASSISTANT_MACHINE"] == str(machine.resolve())
        assert os.environ["ASSISTANT_CONNECTIONS"] == str(scratch / "connections.json")
        assert os.environ["ASSISTANT_DB_PATH"] == str(scratch / "data/assistant.db")
        assert os.environ["PYTHON_KEYRING_BACKEND"] == "keyring.backends.fail.Keyring"
        assert os.environ["HF_HUB_OFFLINE"] == "1"
        assert os.environ["ASSISTANT_LOCAL_MODELS_ONLY"] == "1"
        assert "ASSISTANT_OFFLINE" not in os.environ
        audit.assert_not_called()
        installed = mira.product_machine("chosen")
        assert installed.chat.default == "chosen"
        assert installed.voice and installed.video and installed.pictures


@pytest.mark.parametrize(
    ("product", "prepare"), [(True, True), (False, True), (False, False)]
)
def test_only_serving_the_product_can_go_online(
    demo, tmp_path, monkeypatch, product, prepare
):
    mira = script("mira_morning")
    audit = Mock()
    monkeypatch.setattr(sys, "addaudithook", audit)
    monkeypatch.setenv("ASSISTANT_MACHINE", str(tmp_path / "machine.toml"))
    command = [
        "python",
        *(["--product"] if product else []),
        *(["--prepare"] if prepare else []),
    ]
    with demo.child(command, tmp_path):
        env = demo.subprocess.Popen.call_args.kwargs["env"]
    assert "ASSISTANT_MACHINE" not in env
    with patch.dict(os.environ, env, clear=True):
        args = SimpleNamespace(product=product, prepare=prepare, week=True)
        mira.configure_profile(
            args, tmp_path / "data/assistant.db", tmp_path / "connections.json"
        )
        assert os.environ["ASSISTANT_OFFLINE"] == "1"
        audit.assert_called_once()
        guard = audit.call_args.args[0]
        guard("socket.connect", (None, ("127.0.0.1", 11434)))
        with pytest.raises(PermissionError):
            guard("socket.getaddrinfo", ("example.com", 443))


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
