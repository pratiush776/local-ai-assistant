"""Exercise only scratch workspaces and a simulated profile Keychain."""

import fcntl
import importlib
import os
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

import pytest

from assistant.mcp import keychain


@pytest.fixture
def host(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "macos"))
    return importlib.import_module("personal")


@pytest.fixture
def launch(host, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    profile = tmp_path.resolve() / "test-profile"
    profile.mkdir(mode=0o700)
    (profile / ".lock").touch()
    data = profile / "data"
    data.mkdir()
    (data / ".connections-profile").write_text("b" * 32)
    (data / "connections.json").write_text('{"servers":{}}')
    (data / "assistant.db").touch()
    (data / "traces").mkdir()
    (data / "traces/test.json").write_text("demo")
    (data / "media").mkdir()
    (data / "media/cover.jpg").touch()
    (data / "voice-timings.jsonl").touch()
    (data / ".private").mkdir()
    (data / "reading").mkdir()  # beside the record: `server.chat.reading`
    (data / "reading/2-a.bin").write_text("what every chat begins with")
    outside = tmp_path / "keep"
    outside.mkdir()
    (outside / "export.jpg").write_text("outside")
    (data / "linked").symlink_to(outside)
    (profile / "unrelated").write_text("untouched")
    monkeypatch.setenv("ASSISTANT_CONNECTIONS", str(outside / "connections.json"))
    monkeypatch.setenv("ASSISTANT_DB_PATH", str(outside / "assistant.db"))
    for key in (
        "ASSISTANT_LOCAL_MODELS_ONLY",
        "HF_HUB_DISABLE_TELEMETRY",
        "HF_HUB_OFFLINE",
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(keychain, "SERVICE", keychain.DEFAULT_SERVICE)
    observed = []
    monkeypatch.setattr(host, "_clear_profile_keys", observed.append)
    monkeypatch.setattr(host, "say", observed.append)
    monkeypatch.setattr(host, "serve", lambda: pytest.fail("Splash opened"))
    saved = os.umask(0o077)
    try:
        yield host, profile, observed
    finally:
        os.umask(saved)
        assert (outside / "export.jpg").read_text() == "outside"
        assert not (outside / "connections.json").exists()
        assert not (outside / "assistant.db").exists()


def test_reset_only_leaves_models_and_exports_alone(launch):
    host, profile, events = launch
    assert host.run([str(profile), "--reset-only"]) == 0
    assert events == ["app.splash.personal." + "b" * 32, "reset-done"]
    assert list((profile / "data").iterdir()) == []
    assert {p.name for p in profile.iterdir()} == {"data", ".lock", "unrelated"}
    assert (profile / "unrelated").read_text() == "untouched"


def test_reset_relaunches_with_new_namespace_under_same_lock(launch, monkeypatch):
    host, profile, events = launch

    def serve():
        assert not list((profile / "data").iterdir())
        with (profile / ".lock").open() as handle, pytest.raises(BlockingIOError):
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        host.profile_keychain()
        assert keychain.SERVICE.startswith("app.splash.personal.")
        assert keychain.SERVICE != events[0]
        assert (profile / "data/.connections-profile").is_file()
        return 0

    monkeypatch.setattr(host, "serve", serve)
    assert host.run([str(profile), "--reset"]) == 0
    assert events == ["app.splash.personal." + "b" * 32, "reset-done", "opening"]


def test_legacy_workspace_does_not_clear_shared_service(launch):
    host, profile, events = launch
    (profile / "data/.connections-profile").unlink()
    with closing(sqlite3.connect(profile / "data/assistant.db")) as db:
        db.execute("CREATE TABLE desktop_profile (id INTEGER)")
    assert host.run([str(profile), "--reset-only"]) == 0
    assert events == ["reset-done"]
    assert keychain.SERVICE == keychain.DEFAULT_SERVICE


def test_reset_requires_closed_workspace(launch):
    host, profile, events = launch
    with (profile / ".lock").open() as handle:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert host.run([str(profile), "--reset-only"]) == 1
    assert events == ["in-use"]
    assert (profile / "data/traces/test.json").is_file()


def test_keychain_refusal_retains_workspace(launch, monkeypatch):
    host, profile, events = launch

    def denied(_):
        raise RuntimeError("private detail")

    monkeypatch.setattr(host, "_clear_profile_keys", denied)
    assert host.run([str(profile), "--reset"]) == 1
    assert events == ["reset-keychain"]
    assert (profile / "data/traces/test.json").is_file()
    assert not (profile / host.PENDING).exists()


def test_interrupted_erase_blocks_regular_start_and_recovers(launch, monkeypatch):
    host, profile, events = launch

    def interrupt(pending):
        (pending / ".connections-profile").unlink()
        raise OSError("disk error")

    with monkeypatch.context() as m:
        m.setattr(host.shutil, "rmtree", interrupt)
        interrupt.avoids_symlink_attacks = True
        assert host.run([str(profile), "--reset"]) == 1
    assert events[-1] == "reset-incomplete"
    assert not (profile / "data").exists()
    assert host.run([str(profile)]) == 1
    assert events[-1] == "reset-incomplete"
    assert host.run([str(profile), "--reset-only"]) == 0
    assert events.count("app.splash.personal." + "b" * 32) == 1
    assert not (profile / host.PENDING).exists()
    assert not list((profile / "data").iterdir())


@pytest.mark.parametrize(
    "name",
    [
        "data",
        ".lock",
        "data/.connections-profile",
        "data/assistant.db",
        "data/connections.json",
    ],
)
def test_metadata_links_are_never_followed(launch, name):
    host, profile, events = launch
    target = profile / name
    moved = profile.parent / "outside"
    target.rename(moved)
    target.symlink_to(moved)
    assert host.run([str(profile), "--reset-only"]) == 1
    assert events == ["reset-error"]
    assert moved.exists()


@pytest.mark.parametrize(
    "mode",
    [
        "wrong-id",
        "marker-missing",
        "sample",
        "symlink",
        "parent-link",
        "unknown",
        "pending",
    ],
)
def test_no_reset_through_unrelated_folders_or_unknown_flags(launch, mode):
    host, profile, events = launch
    target = profile
    marker = profile / "data/.connections-profile"
    if mode == "wrong-id":
        marker.write_text(keychain.DEFAULT_SERVICE)
    if mode == "marker-missing":
        marker.unlink()
    if mode == "sample":
        (profile / ".splash-mira").touch()
    if mode == "symlink":
        target = profile.parent / "linked"
        target.symlink_to(profile)
    if mode == "parent-link":
        other = profile.parent / "nested"
        other.symlink_to(profile.parent)
        target = other / profile.name
    if mode == "pending":
        (profile / host.PENDING).symlink_to(profile.parent / "keep")
    flag = "--oops" if mode == "unknown" else "--reset"
    assert host.run([str(target), flag]) == 1
    assert events == ["profile-error" if mode == "unknown" else "reset-error"]
    assert (profile / "data/traces/test.json").is_file()


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS Keychain bindings")
def test_deletes_only_scoped_generic_passwords(monkeypatch):
    from keyring.backends.macOS import api

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "macos"))
    host = importlib.import_module("personal")
    seen = []
    monkeypatch.setattr(api, "k_", str)
    monkeypatch.setattr(api, "create_query", lambda **fields: fields)
    results = iter([0, 0, api.error.item_not_found])

    def delete(query):
        seen.append(query)
        return next(results)

    monkeypatch.setattr(api, "SecItemDelete", delete)
    host._clear_profile_keys("app.splash.personal." + "c" * 32)
    assert (
        seen
        == [
            {
                "kSecClass": "kSecClassGenericPassword",
                "kSecAttrService": "app.splash.personal." + "c" * 32,
            }
        ]
        * 3
    )
    monkeypatch.setattr(api, "SecItemDelete", lambda _: api.error.keychain_denied)
    with pytest.raises(api.KeychainDenied):
        host._clear_profile_keys("app.splash.personal." + "c" * 32)


@pytest.mark.parametrize("name", ["data", "data/media"])
def test_mounted_storage_stops_reset_before_keychain(launch, monkeypatch, name):
    host, profile, events = launch
    original = Path.is_mount
    monkeypatch.setattr(Path, "is_mount", lambda p: p == Path(name) or original(p))
    assert host.run([str(profile), "--reset-only"]) == 1
    assert events == ["reset-error"]
    assert (profile / "data/media/cover.jpg").is_file()


def test_without_its_model_splash_says_so_and_does_not_open(host, monkeypatch):
    said = []
    monkeypatch.setattr(host, "say", said.append)
    assert host.serve() == 1
    assert said == ["model-error"]
