"""Own one disconnected, disposable Splash profile for one Mac window."""

import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "experiments"), str(ROOT / "src")]
import splash_demo as demo


def say(message):
    print(message, flush=True)


def parent_watch():
    # If the native process crashes, the write end of this private pipe closes.
    if not os.read(0, 1):
        os.kill(os.getpid(), signal.SIGTERM)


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
    with tempfile.TemporaryDirectory(prefix="splash-maya-") as tmp:
        with socket.socket() as probe:
            probe.bind((demo.HOST, 0))
            port = probe.getsockname()[1]
        try:
            demo.preflight(port)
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
    except (SystemExit, OSError, ValueError, subprocess.SubprocessError):
        say("server-error")
        result = 1
    sys.exit(result)
