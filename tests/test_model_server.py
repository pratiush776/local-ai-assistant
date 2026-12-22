"""The model server Splash runs itself (`assistant.models.server`), with a stand-in for
the engine (`stand_in_engine.py`): how it starts, is shared, ends and fails."""

import os
import signal
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path

import httpx
import pytest

import assistant
from assistant.models import server

ENGINE = Path(__file__).with_name("stand_in_engine.py")


@pytest.fixture
def make(tmp_path):
    """Makes servers whose "model" behaves as the given words say, and ends them."""
    engine = tmp_path / "llama-server"
    engine.write_text(f"#!{sys.executable} -IBS\n{ENGINE.read_text()}")
    engine.chmod(0o755)
    made = []

    def one(behaviour="", **options):
        model = tmp_path / f"model-{len(made)}.gguf"
        model.write_text(behaviour)
        made.append(server.Server(model, ("-c", "64"), engine=engine, **options))
        return made[-1]

    yield one
    for each in made:
        each.stop()


def pid(socket):
    """The engine's process id, asked over its socket file."""
    with httpx.Client(transport=server.transport(socket)) as client:
        return client.get("http://splash/health").json()["pid"]


def alive(process):
    try:
        os.kill(process, 0)
    except ProcessLookupError:
        return False
    return True


def ends(process, seconds=5):
    until = time.monotonic() + seconds
    while alive(process) and time.monotonic() < until:
        time.sleep(0.02)
    return not alive(process)


def test_first_call_starts_it_and_the_next_shares_it(make):
    one = make()
    assert not one.running()
    socket = one.address()
    engine = pid(socket)
    assert one.running()
    assert one.address() == socket
    assert pid(socket) == engine


def test_calls_at_the_same_time_start_one_engine(make):
    one, sockets = make(), []
    calls = [
        threading.Thread(target=lambda: sockets.append(one.address())) for _ in range(6)
    ]
    for call in calls:
        call.start()
    for call in calls:
        call.join()
    assert len(sockets) == 6
    assert len(set(sockets)) == 1


def test_only_this_user_can_reach_it(make):
    folder = make().address().parent
    assert folder.stat().st_mode & 0o777 == 0o700
    assert folder.stat().st_uid == os.getuid()


def test_stop_ends_the_engine_and_the_next_call_starts_another(make):
    one = make()
    socket = one.address()
    engine = pid(socket)
    one.stop()
    assert not alive(engine)
    assert not one.running()
    assert not socket.parent.exists()
    assert pid(one.address()) != engine


def test_an_engine_that_died_is_started_again(make):
    one = make()
    engine = pid(one.address())
    os.kill(engine, signal.SIGKILL)
    assert ends(engine)
    until = time.monotonic() + 5
    while one.running() and time.monotonic() < until:
        time.sleep(0.02)
    assert pid(one.address()) != engine


@pytest.mark.parametrize("how", [signal.SIGKILL, signal.SIGTERM, signal.SIGINT])
def test_the_engine_ends_with_splash_however_splash_ends(make, how):
    one = make()
    splash = subprocess.Popen(
        [
            sys.executable,
            "-c",
            textwrap.dedent("""
                import signal, sys, time, types
                from pathlib import Path
                # Ctrl-C as in a terminal, also where the tests run without one
                signal.signal(signal.SIGINT, signal.default_int_handler)
                # the package without its start (`assistant/__init__.py`), which
                # imports the whole app and takes seconds
                sys.modules["assistant"] = package = types.ModuleType("assistant")
                package.__path__ = [sys.argv[1]]
                from assistant.models import server
                model, engine = map(Path, sys.argv[2:])
                one = server.Server(model, (), engine=engine)
                print(one.address(), flush=True)
                time.sleep(20)
            """),
            str(Path(assistant.__file__).parent),
            str(one.model),
            str(one.engine),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
    )
    with splash:
        socket = Path(splash.stdout.readline().strip())
        engine = pid(socket)
        splash.send_signal(how)
    assert ends(engine)
    until = time.monotonic() + 5
    while socket.parent.exists() and time.monotonic() < until:
        time.sleep(0.02)
    assert not socket.parent.exists()


def test_a_second_splash_does_not_load_the_model_again(make, tmp_path, monkeypatch):
    lock = tmp_path / "in-use"
    first, second = make(lock=lock), make(lock=lock)
    first.address()
    with pytest.raises(server.NotRunning) as refused:
        second.address()
    assert refused.value.reason == "in_use"
    first.stop()
    second.address()


def test_reopening_waits_for_the_last_engine_to_end(make, tmp_path):
    lock = tmp_path / "in-use"
    first, second = make(lock=lock), make(lock=lock)
    first.address()
    threading.Timer(0.5, first.stop).start()
    assert second.address()


def test_an_engine_that_fails_says_so_at_once(make, caplog):
    began = time.monotonic()
    with pytest.raises(server.NotRunning) as failed:
        make("fail").address()
    assert failed.value.reason == "failed"
    assert time.monotonic() - began < 5
    assert "no such format" in caplog.text


def test_a_missing_model_is_named(make):
    one = make()
    one.model.unlink()
    with pytest.raises(server.NotRunning) as missing:
        one.address()
    assert missing.value.reason == "missing"
    assert one.model.name in str(missing.value)


def test_stop_ends_a_start_and_its_wait(make):
    one, ended = make("loading"), []

    def wait():
        with pytest.raises(server.NotRunning) as stopped:
            one.address()
        ended.append(stopped.value.reason)

    waiting = threading.Thread(target=wait)
    waiting.start()
    until = time.monotonic() + 5
    while not one.running() and time.monotonic() < until:
        time.sleep(0.02)
    one.stop()
    waiting.join(5)
    assert ended == ["stopped"]
    assert not one.running()


def test_a_caller_may_give_up_and_the_start_goes_on(make):
    one = make("loading")
    with pytest.raises(server.NotRunning) as given_up:
        one.address(given_up=lambda: True)
    assert given_up.value.reason == "stopped"
    assert one.running()
    with pytest.raises(server.NotRunning) as slow:
        one.address(timeout=0.3)
    assert slow.value.reason == "slow"


def test_the_line_about_a_slow_model_is_logged(make, caplog):
    one = make("slowly")
    one.address()
    one.stop()
    assert "the model will answer slowly" in caplog.text


def test_the_engine_gets_nothing_from_the_environment(make, monkeypatch):
    seen = []
    real = subprocess.Popen

    def popen(command, **options):
        seen.append(options["env"])
        return real(command, **options)

    monkeypatch.setenv("ANTHROPIC_API_KEY", "a secret")
    monkeypatch.setattr(server.subprocess, "Popen", popen)
    make().address()
    assert seen == [{"LLAMA_MOE_CACHE_DIRECT_IO": "1"}]
