"""Use the embedded interpreter and a private pipe to test a fresh startup."""

import json
import selectors
import subprocess
import sys
import tempfile
import time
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
                if msg not in ("preparing", "models", "opening"):
                    raise RuntimeError("Failed to start the bundled model or server")
            else:
                raise TimeoutError("Startup timed out")
        base = f"http://127.0.0.1:{port}"
        opener = build_opener(ProxyHandler({}))

        headers = {}

        def get(endpoint, body=None, *, method=None):
            request = Request(base + "/v0/" + endpoint, headers=headers, method=method)
            if body is not None:
                request.method = method or "PUT"
                request.add_header("Content-Type", "application/json")
                request.data = json.dumps(body).encode()
            with opener.open(request, timeout=30) as resp:
                if resp.headers.get_content_type() == "text/event-stream":
                    assert b"event: done" in resp.read().splitlines()
                    return None
                return None if resp.status == 204 else json.load(resp)

        def forbidden(endpoint, code, *, method="GET"):
            try:
                get(endpoint, method=method)
            except HTTPError as exc:
                assert exc.code == code
            else:
                raise RuntimeError(f"Unexpected access to {method} {endpoint}")

        if folder:
            forbidden("profile", 403)
            headers["Cookie"] = "splash_window=" + msg.split()[2]
            assert "demo_at" not in get("status")
            if not restart:
                first = get("profile")
                intro = first["setup"]
                assert intro and not first["name"] and not first["onboarded"]
                forbidden("threads", 409)
                forbidden("threads", 409, method="POST")
                forbidden("apps/knowledge/items", 409)
                thread = get("threads/" + intro)
                assert thread["meeting"] and thread["memory"] == "none"
                assert get("meeting/" + intro)["guide"]["next"] == "name"
                get(
                    f"threads/{intro}/messages",
                    {
                        "client_id": "startup-check",
                        "text": "Call me Jo. I study art. I usually work in the evenings. Keep replies short.",
                        "voice_input": False,
                    },
                    method="POST",
                )
                guide = get("meeting/" + intro)["guide"]
                assert guide["next"] is None
                assert get("profile") == first
                result = get(
                    f"meeting/{intro}/finish",
                    {
                        "revision": guide["revision"],
                        "selected": ["name"],
                        "mode": "skip",
                    },
                    method="POST",
                )
                assert result["state"] == "skipped"
                assert get("profile") == {"name": "Jo", "onboarded": True}
                get("threads/" + intro, method="DELETE")
            # The setup marker and approved name must survive deletion and restart.
            assert get("profile") == {"name": "Jo", "onboarded": True}
            assert not get("connections")["connections"]
            assert not get("threads")["threads"]
            assert not get("preparation")["enabled"]
            assert not get("apps/knowledge/items")["rows"]
            (name,) = get("owner")["notes"]
            assert name["kind"] == "name" and name["text"] == "Jo"
            morning = get("day?offset=0&overview=true")["morning"]
            assert morning["live"] and morning["name"] == "Jo"
            assert not any(morning[key] for key in ("items", "ideas", "findings"))
            assert (folder / "data/assistant.db").is_file()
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
