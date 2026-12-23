"""The model server Splash runs itself (`assistant.models.server`), with a stand-in for
the engine (`stand_in_engine.py`): how it starts, is shared, ends and fails, and the
gateway's calls to it."""

import os
import re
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
from assistant.models import gateway, server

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
    assert not one.running() and not one.answers()
    socket = one.address()
    engine = pid(socket)
    assert one.running() and one.answers()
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


def test_a_model_in_parts_needs_every_part(tmp_path):
    parts = [tmp_path / f"big-0000{n}-of-00002.gguf" for n in (1, 2)]
    one = server.Server(parts[0], (), engine=ENGINE)
    assert one.model_files() == parts
    parts[0].touch()
    assert one.missing() == "big-00002-of-00002.gguf"
    parts[1].touch()
    assert one.missing() is None


def test_the_part_that_sees_pictures_is_one_of_its_files(make, tmp_path, monkeypatch):
    sight = tmp_path / "mmproj.gguf"
    one = make(sight=sight)
    assert one.model_files() == [one.model, sight]
    assert one.missing() == "mmproj.gguf"
    with pytest.raises(server.NotRunning, match="mmproj.gguf"):
        one.address()
    sight.write_text("it sees")
    assert one.missing() is None
    commands = []
    real = server._Run
    monkeypatch.setattr(
        server,
        "_Run",
        lambda command, lock: commands.append(command) or real(command, lock),
    )
    one.address()
    [command] = commands
    assert command[command.index("--mmproj") + 1] == str(sight)
    made = one.made_of()
    sight.write_text("it sees more")
    assert one.made_of() != made
    assert "--mmproj" not in make().flags


def test_each_start_has_another_mark_for_a_picture(make):
    one = make()
    assert one.mark() is None
    one.address()
    first = one.mark()
    assert re.fullmatch("<__media_[0-9a-f]{32}__>", first)
    assert one.mark() == first
    one.stop()
    assert one.mark() is None
    one.address()
    assert one.mark() != first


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
    assert one.running() and not one.answers()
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
    one = make()
    one.address()
    assert seen == [
        {"LLAMA_MOE_CACHE_DIRECT_IO": "1", "LLAMA_MEDIA_MARKER": one.mark()}
    ]


# ---------- the folder for what it has read ----------


@pytest.fixture
def no_backup(monkeypatch):
    """The folders Time Machine was asked to leave out (it is not asked)."""
    asked = []
    monkeypatch.setattr(server, "_leave_out_of_backups", asked.append)
    return asked


def test_what_it_has_read_only_this_user_can_open(make, tmp_path, no_backup):
    folder, shared = tmp_path / "profile" / "reading", tmp_path / "model" / "reading"
    one = make("writes", reading=folder, shared=shared)
    one.address()
    assert folder.stat().st_mode & 0o777 == shared.stat().st_mode & 0o777 == 0o700
    assert (folder / "1-a.bin").stat().st_mode & 0o777 == 0o600
    assert no_backup == [folder, shared]
    one.stop()
    one.address()
    assert no_backup == [folder, shared]  # once, when they are made


def test_without_a_folder_it_starts_all_the_same(make, tmp_path, no_backup, caplog):
    (tmp_path / "file").write_text("in the way")
    one = make(reading=tmp_path / "file" / "reading")
    assert pid(one.address())
    assert "is not kept in files" in caplog.text
    assert make(reading=tmp_path / "file")._files() == ()
    assert make()._files() == ()
    assert no_backup == []


def test_the_folder_is_left_out_of_backups_in_the_background(tmp_path, monkeypatch):
    asked, told = [], threading.Event()

    def refuses(command, **options):
        asked.append(command)
        told.set()
        raise OSError("no such program")

    monkeypatch.setattr(server.subprocess, "run", refuses)
    server._leave_out_of_backups(tmp_path)
    assert told.wait(5)
    assert asked == [["/usr/bin/tmutil", "addexclusion", str(tmp_path)]]


def test_the_chats_server_keeps_its_files_beside_the_record(tmp_path):
    """The real one, which the suite never holds: asked in a process of its own."""
    asked = """
import sys, types
sys.modules["assistant"] = package = types.ModuleType("assistant")
package.__path__ = [sys.argv[1]]  # without its start, which imports the whole app
from assistant.models import server
print(server.chat.reading, server.embeddings.reading, *server.chat.flags)
print(server.chat.shared == server.chat.model.with_name("reading"))
print(server.chat.model_files()[-1].name, server.TAKES[0])
"""
    package = str(Path(assistant.__file__).parent)
    said = subprocess.run(
        [sys.executable, "-c", asked, package],
        env={"ASSISTANT_DB_PATH": str(tmp_path / "data" / "assistant.db")},
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()
    assert said[:2] == [str(tmp_path / "data" / "reading"), "None"]
    assert " -ctxcp 6 -cms 20480 " in " ".join(said)
    assert "--mmproj" in said and said[-3:] == ["True", "mmproj-F16.gguf", "image"]
    assert not (tmp_path / "data").exists()  # made at the first start


def test_a_run_is_known_by_its_socket_and_a_file_by_what_it_was_made_with(make):
    one = make()
    assert one.socket() is None
    first = one.address()
    assert one.socket() == first
    one.stop()
    assert one.socket() is None
    assert one.address() != first
    made = one.made_of()
    assert made == one.made_of()
    one.model.write_text("another model of another size")
    assert one.made_of() != made


# ---------- the gateway's calls to it ----------

MSG = [{"role": "user", "content": "hi"}]


@pytest.fixture
def own(make, real_http, monkeypatch):
    """Gives the gateway a server of its own that behaves as the given words say."""

    def one(behaviour=""):
        monkeypatch.setattr(server, "chat", make(behaviour))
        return server.chat

    return one


def said(engine, words):
    """Wait until the engine has printed `words`."""
    until = time.monotonic() + 5
    while engine._run is None or not any(words in x for x in tuple(engine._run._said)):
        assert time.monotonic() < until, f"the engine never said {words!r}"
        time.sleep(0.01)


def reading_on_a_thread(stream):
    chunks = []
    thread = threading.Thread(target=lambda: chunks.extend(stream), daemon=True)
    thread.start()
    return thread, chunks


def test_the_first_message_starts_the_model(own, model_calls):
    engine = own()
    assert not engine.running()
    assert gateway.chat(MSG, purpose="eval").content == "ok"
    assert gateway.chat(MSG, purpose="eval").content == "ok"
    first, second = (record["load_ms"] for record in model_calls)
    assert first > second


def test_a_stop_reaches_the_model_while_it_reads(own):
    # It has not sent one byte yet: only the connection, a socket file, can tell it.
    engine = own("reading")
    stream = gateway.stream_chat(MSG, purpose="agent_step")
    reader, chunks = reading_on_a_thread(stream)
    said(engine, "a message came")
    assert stream._call._socket is not None  # httpx still tells the gateway of it

    stream.cancel()

    reader.join(2)
    assert not reader.is_alive()
    assert chunks == []
    assert stream.result.stop_reason == "cancelled"
    said(engine, "the caller left")


def test_a_message_taken_back_while_the_model_starts_ends_at_once(own):
    engine = own("loading")
    stream = gateway.stream_chat(MSG, purpose="agent_step")
    reader, _ = reading_on_a_thread(stream)
    until = time.monotonic() + 5
    while not engine.running() and time.monotonic() < until:
        time.sleep(0.01)

    stream.cancel()

    reader.join(2)
    assert not reader.is_alive()
    assert stream.result.stop_reason == "cancelled"
    assert engine.running()  # the start goes on, for the next message


def test_a_model_that_is_not_there_did_not_respond(real_http, model_calls):
    # The shared setup gives every test servers without an engine.
    for call in (gateway.chat, gateway.embed):
        with pytest.raises(httpx.HTTPError) as missing:
            call(MSG, purpose="eval")
        assert missing.value.reason == "missing"
    assert {record["error"] for record in model_calls} == {"NotRunning"}


def test_release_ends_both_and_the_next_message_starts_one(own, make, monkeypatch):
    engine = own()
    monkeypatch.setattr(server, "embeddings", make())
    gateway.chat(MSG, purpose="eval")
    server.embeddings.address()

    gateway.release()

    assert not engine.running()
    assert not server.embeddings.running()
    assert gateway.chat(MSG, purpose="eval").content == "ok"
