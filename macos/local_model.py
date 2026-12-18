"""Share the Mac’s Ollama, or own a local instance for the lifetime of Splash."""

import os
import shutil
import socket
import subprocess
from contextlib import contextmanager
from pathlib import Path
from time import monotonic, sleep


def say(message):
    print(message, flush=True)


def listening():
    try:
        with socket.create_connection(("127.0.0.1", 11434), timeout=0.5):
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
