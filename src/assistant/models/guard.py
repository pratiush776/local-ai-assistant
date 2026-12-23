"""Runs the model server for Splash and ends it when Splash is gone: `server.py` starts
this file as a process of its own, between Splash and the server.

Splash holds the other end of this process's standard input and never writes to it. The
pipe closes when Splash stops the server, quits, crashes or is killed, and then the
server is ended at once: left behind, it would keep 8 GB of the Mac's memory. It has
nothing to save, so it is not asked first.

    python guard.py FOLDER LOCK COMMAND...

FOLDER is the server's own (its socket file is in it) and is deleted at the end. LOCK is
a file only one server on this Mac may hold, or empty for a server that may run twice.
The server inherits the held file, so it stays held for as long as the server runs, even
without this guard. What the server writes, only this user can open: it inherits the
umask set here."""

import fcntl
import os
import shutil
import subprocess
import sys
import threading
import time

IN_USE = 75  # this process's exit code when another server holds LOCK
WAIT_SECONDS = 2  # for a server that is just ending, as when Splash is reopened


def hold(path: str) -> int | None:
    """The lock file's descriptor once it is held, or None when it stays taken."""
    file = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    until = time.monotonic() + WAIT_SECONDS
    while True:
        try:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return file
        except BlockingIOError:
            if time.monotonic() > until:
                return None
            time.sleep(0.1)


def main(folder: str, lock: str, *command: str) -> int:
    held = ()
    os.umask(0o077)
    try:
        if lock:
            file = hold(lock)
            if file is None:
                return IN_USE
            held = (file,)
        server = subprocess.Popen(command, stdin=subprocess.DEVNULL, pass_fds=held)

        def splash_is_gone() -> None:
            os.read(0, 1)  # returns when the pipe closes: nothing is ever written
            server.kill()

        threading.Thread(target=splash_is_gone, daemon=True).start()
        return server.wait()
    finally:
        shutil.rmtree(folder, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
