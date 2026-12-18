"""Own one disconnected, disposable Splash profile for one Mac window."""

import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
from contextlib import contextmanager
from pathlib import Path
from time import monotonic, sleep

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments"))
import splash_demo as demo


def say(message):
    print(message, flush=True)


def parent_watch():
    # If the native process crashes, the write end of this private pipe closes.
    if not os.read(0, 1):
        os.kill(os.getpid(), signal.SIGTERM)


def listening():
    try:
        with socket.create_connection((demo.HOST, 11434), timeout=0.5):
            return True
    except OSError:
        return False


@contextmanager
def models():
    # Reuse a running Ollama instance. Never stop an existing service.
    started = None
    try:
        if not listening():
            binary = (
                shutil.which("ollama")
                or "/Applications/Ollama.app/Contents/Resources/ollama"
            )
            if not Path(binary).is_file():
                raise SystemExit("ollama")
            say("models")
            env = {
                "HOME": str(Path.home()),
                "PATH": os.environ["PATH"],
                "OLLAMA_HOST": "127.0.0.1:11434",
                "OLLAMA_NO_CLOUD": "1",
            }
            started = subprocess.Popen(
                [binary, "serve"],
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            deadline = monotonic() + 25
            while not listening():
                if monotonic() > deadline or started.poll() is not None:
                    raise SystemExit("ollama")
                sleep(0.3)
        yield
    finally:
        if started and started.poll() is None:
            started.terminate()
            try:
                started.wait(timeout=5)
            except subprocess.TimeoutExpired:
                started.kill()
                started.wait()


def owns_port(server, port):
    return (
        server.poll() is None
        and subprocess.run(
            [
                "/usr/sbin/lsof",
                "-nP",
                "-a",
                "-p",
                str(server.pid),
                f"-iTCP@{demo.HOST}:{port}",
                "-sTCP:LISTEN",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
            check=False,
        ).returncode
        == 0
    )


def main():
    os.umask(0o077)
    threading.Thread(target=parent_watch, daemon=True).start()
    with models(), tempfile.TemporaryDirectory(prefix="splash-maya-") as tmp:
        with socket.socket() as probe:
            probe.bind((demo.HOST, 0))
            port = probe.getsockname()[1]
        try:
            demo.preflight(demo.DEFAULT_MODEL, port)
        except SystemExit:
            say("model-error")
            return 1
        say("preparing")
        target = Path(tmp) / "profile"
        shutil.copytree(ROOT / "sample", target)
        command = [
            sys.executable,
            "-IBu",
            str(ROOT / "experiments/mira_morning.py"),
            str(target),
            "--persona",
            "maya",
            "--local-project",
            "--product",
            "--model",
            demo.DEFAULT_MODEL,
            "--port",
            str(port),
        ]
        with demo.child(command, Path(tmp), silent=True) as server:
            demo.wait_ready(server, port)
            if not owns_port(server, port):
                raise SystemExit("owner")
            say(f"ready {port}")
            return server.wait()


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, demo.stop)
    signal.signal(signal.SIGHUP, demo.stop)
    try:
        result = main()
    except KeyboardInterrupt:
        result = 0
    except SystemExit as exc:
        say("ollama-error" if exc.code == "ollama" else "server-error")
        result = 1
    except (OSError, ValueError, subprocess.SubprocessError):
        say("server-error")
        result = 1
    sys.exit(result)
