"""Use the embedded interpreter and a private pipe to test a fresh startup."""

import json
import selectors
import subprocess
import sys
import time
from pathlib import Path
from urllib.request import ProxyHandler, build_opener


def check(resources):
    assert Path(sys.executable).is_relative_to(resources)
    server = subprocess.Popen(
        [sys.executable, "-IBu", str(resources / "experiments/session.py")],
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
                if msg not in ("preparing", "models"):
                    raise RuntimeError("Failed to start the bundled model or server")
            else:
                raise TimeoutError("Startup timed out")
        base = f"http://127.0.0.1:{port}"
        opener = build_opener(ProxyHandler({}))

        def get(endpoint):
            with opener.open(base + "/v0/" + endpoint, timeout=20) as resp:
                return json.load(resp)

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
    check(Path(sys.argv[1]))
