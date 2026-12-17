"""Start a fresh fictional Ren demo on this Mac. Stop it with Control-C."""

import argparse
import json
import os
import shlex
import signal
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from http.client import HTTPConnection, HTTPException
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HOST = "127.0.0.1"
PORT = 8091
URL = f"http://{HOST}:{PORT}/today"
DEFAULT_MODEL = "maternion/spark-x2.6:4b"


def local_get(port, path):
    # No environment proxies or redirects.
    conn = HTTPConnection(HOST, port, timeout=3)
    try:
        conn.request("GET", path)
        response = conn.getresponse()
        if response.status != 200:
            raise HTTPException(response.status)
        return json.load(response)
    finally:
        conn.close()


def preflight(model):
    if not (ROOT / "web/dist/index.html").is_file():
        raise SystemExit(
            "Build the web app first. Run (cd web && npm ci && npm run build)."
        )
    with socket.socket() as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind((HOST, PORT))
        except OSError:
            raise SystemExit(
                f"Port {PORT} is in use. If this is your demo, open {URL}. Otherwise free the port first."
            ) from None
    try:
        models = {item["name"] for item in local_get(11434, "/api/tags")["models"]}
    except (OSError, HTTPException, ValueError, KeyError, TypeError):
        raise SystemExit(
            "Start local Ollama at 127.0.0.1:11434 and try again."
        ) from None
    if model not in models and f"{model}:latest" not in models:
        raise SystemExit(
            f"Install the local model with ollama pull {shlex.quote(model)} or choose an installed model with --model."
        )


@contextmanager
def child(args, scratch):
    # Keep personal settings and credentials out of both preparation and serving.
    env = {"HOME": str(scratch), "PATH": os.defpath, "LANG": "en_US.UTF-8"}
    process = subprocess.Popen(args, cwd=scratch, env=env)
    try:
        yield process
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def ready(morning):
    """A completed model call can still leave a partial or empty demo."""
    ideas = morning.get("ideas") or []
    return (
        morning.get("night_status") == "ready"
        and morning.get("minutes_free") == 97
        and not morning.get("nudge")
        and len(ideas) == 2
        and {i.get("minutes") for i in ideas} == {7, 24}
        and any(
            i.get("id")
            and i["id"] == morning.get("suggested_id")
            and i["minutes"] == 24
            for i in ideas
        )
    )


def wait_ready(server):
    deadline = time.monotonic() + 60
    while server.poll() is None and time.monotonic() < deadline:
        try:
            morning = local_get(PORT, "/v0/day")["morning"]
        except (OSError, HTTPException):
            time.sleep(0.25)
            continue
        if morning.get("name") != "Ren" or server.poll() is not None:
            break
        if not ready(morning):
            raise SystemExit(
                "The model did not prepare both demo activities. Check Ollama and retry with the default model."
            )
        return
    raise SystemExit("The local demo failed to start. Check the server messages above.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default=DEFAULT_MODEL, help="Installed Ollama model")
    parser.add_argument(
        "--no-open", action="store_true", help="Print the URL without opening a browser"
    )
    args = parser.parse_args()
    preflight(args.model)
    with tempfile.TemporaryDirectory(prefix="splash-ren-") as folder:
        scratch = Path(folder)
        command = [
            sys.executable,
            "-IBu",
            str(ROOT / "experiments/mira_morning.py"),
            str(scratch / "profile"),
            "--persona",
            "ren",
            "--local-project",
            "--model",
            args.model,
        ]
        print(f"Preparing Ren's fictional morning locally with {args.model}…")
        with child([*command, "--prepare"], scratch) as prep:
            if prep.wait():
                raise SystemExit(
                    "Preparation failed. Check the messages above and verify the local model is running."
                )
        with child([*command, "--port", str(PORT)], scratch) as server:
            wait_ready(server)
            print(
                f"Ready at {URL}. Keep this window open. Control-C stops the demo and discards this session."
            )
            if not args.no_open:
                subprocess.run(["/usr/bin/open", URL], check=False)
            return server.wait()


def stop(*_):
    raise KeyboardInterrupt


if __name__ == "__main__":
    signal.signal(signal.SIGHUP, stop)
    signal.signal(signal.SIGTERM, stop)
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("Demo stopped.")
