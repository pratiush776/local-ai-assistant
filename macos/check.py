"""Use the embedded interpreter and a private pipe to test a fresh startup."""

import json
import selectors
import sqlite3
import subprocess
import sys
import tempfile
import time
from contextlib import closing
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener


def check(resources, folder=None, *, restart=False):
    assert Path(sys.executable).is_relative_to(resources)
    if folder:
        launch = [str(resources / "launcher/personal.py"), str(folder)]
    else:
        launch = [str(resources / "experiments/session.py")]
    server = subprocess.Popen(
        [sys.executable, "-IBu", *launch],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        cwd=resources,
        env={
            "PATH": "/usr/bin:/bin:/opt/homebrew/bin:/usr/local/bin",
            "HOME": str(Path.home()),
            "LANG": "en_US.UTF-8",
        },
        bufsize=0,
    )
    try:
        with selectors.DefaultSelector() as wait:
            wait.register(server.stdout, selectors.EVENT_READ)
            deadline = time.monotonic() + 165
            while wait.select(deadline - time.monotonic()):
                msg = server.stdout.readline().decode().strip()
                if msg.startswith("ready "):
                    port = int(msg.split()[1])
                    break
                if msg not in ("preparing", "opening"):
                    raise RuntimeError("Failed to start the bundled model or server")
            else:
                raise TimeoutError("Startup timed out")
        base = f"http://127.0.0.1:{port}"
        opener = build_opener(ProxyHandler({}))

        headers = {}

        def get(endpoint, body=None):
            request = Request(base + "/v0/" + endpoint, headers=headers)
            if body is not None:
                request.method = "PUT"
                request.add_header("Content-Type", "application/json")
                request.data = json.dumps(body).encode()
            with opener.open(request, timeout=30) as resp:
                return json.load(resp)

        def forbidden(endpoint, code):
            try:
                get(endpoint)
            except HTTPError as exc:
                assert exc.code == code
            else:
                raise RuntimeError(f"Unexpected access to {endpoint}")

        if folder:
            forbidden("profile", 403)
            headers["Cookie"] = "splash_window=" + msg.split()[2]
            assert "demo_at" not in get("status")
            unmet = {"state": "new", "thread_id": None}
            if not restart:
                assert get("profile") == {"name": "", "meeting": unmet}
                with closing(
                    sqlite3.connect(
                        f"file:{folder / 'data/assistant.db'}?mode=ro", uri=True
                    )
                ) as db:
                    assert db.execute(
                        "SELECT name FROM desktop_profile"
                    ).fetchall() == [("",)]
                assert not get("owner")["notes"]
                get("profile", {"name": "Jo"})
            # The saved name must survive a restart.
            assert get("profile") == {"name": "Jo", "meeting": unmet}
            assert not get("connections")["connections"]
            assert not get("threads")["threads"]
            assert get("preparation")["state"] == "off"
            assert not get("apps/knowledge/items")["rows"]
            (name,) = get("owner")["notes"]
            assert name["kind"] == "name" and name["text"] == "Jo"
            morning = get("day?offset=0&overview=true")["morning"]
            assert morning["live"] and morning["name"] == "Jo"
            assert not any(morning[key] for key in ("items", "ideas", "findings"))
            assert (folder / "data/assistant.db").is_file()
            if not restart:
                # The packaged engine and the model work: it reads what every chat
                # begins with, which the next profile on this Mac then has.
                until = time.monotonic() + 120
                while not any((folder / "data/reading").glob("1-*.bin")):
                    if time.monotonic() > until:
                        raise TimeoutError("The model read nothing. Is Splash open?")
                    time.sleep(0.2)
            return

        assert get("status")["demo_at"]
        assert not get("connections")["connections"]
        assert not get("preparation")["topics"]
        assert get("day")["morning"]["name"] == "Maya"
        assert any(t["title"] == "Elm Clinic pilot" for t in get("threads")["threads"])
        assert get("apps/mail/items?tab=all")["rows"]
        assert get("apps/knowledge/items")["rows"]
        print("Verified sample, model, local mailbox and Knowledge")
    finally:
        server.stdin.close()
        try:
            assert server.wait(timeout=25) == 0
        except subprocess.TimeoutExpired:
            server.terminate()
            server.wait(timeout=15)
            raise


if __name__ == "__main__":
    resources = Path(sys.argv[1])
    if (resources / "launcher/personal.py").is_file():
        assert not (resources / "sample").exists()
        with tempfile.TemporaryDirectory() as tmp:
            profile = Path(tmp) / "profile"
            check(resources, profile)
            check(resources, profile, restart=True)
            print(
                "Verified clean first run, window-only access and persistence across restarts"
            )
    else:
        check(resources)
