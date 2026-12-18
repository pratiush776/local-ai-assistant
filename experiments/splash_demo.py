"""Start a fresh fictional Maya demo on this Mac. Stop it with Control-C."""

import argparse
import json
import os
import shlex
import shutil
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
DEFAULT_MODEL = "maternion/spark-x2.6:4b"


def demo_url(port):
    return f"http://{HOST}:{port}/today"


def local_json(port, path, payload=None):
    # No environment proxies or redirects.
    conn = HTTPConnection(HOST, port, timeout=3)
    try:
        if payload is None:
            conn.request("GET", path)
        else:
            conn.request(
                "POST", path, json.dumps(payload), {"Content-Type": "application/json"}
            )
        response = conn.getresponse()
        if response.status != 200:
            raise HTTPException(response.status)
        return json.load(response)
    finally:
        conn.close()


def preflight(model, port=PORT):
    if not (ROOT / "web/dist/index.html").is_file():
        raise SystemExit(
            "Build the web app first. Run (cd web && npm ci && npm run build)."
        )
    with socket.socket() as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind((HOST, port))
        except OSError:
            raise SystemExit(
                f"Port {port} is in use. If this is your demo, open {demo_url(port)}. Otherwise use --port to choose another port."
            ) from None
    try:
        models = {
            item["name"]: item for item in local_json(11434, "/api/tags")["models"]
        }
        for name, needs in (
            (model, {"completion", "tools"}),
            ("nomic-embed-text", {"embedding"}),
        ):
            entry = models.get(name) or models.get(f"{name}:latest")
            if not entry:
                raise SystemExit(
                    f"Install the local model with ollama pull {shlex.quote(name)} first."
                )
            shown = local_json(11434, "/api/show", {"model": entry["name"]})
            if any(
                item.get("remote_model") or item.get("remote_host")
                for item in (entry, shown)
            ):
                raise SystemExit("Choose a locally installed model for the demo.")
            if not needs.issubset(shown.get("capabilities", [])):
                raise SystemExit(
                    f"{name} needs these capabilities for the demo: {', '.join(sorted(needs))}."
                )
    except (OSError, HTTPException, ValueError, KeyError, TypeError):
        raise SystemExit(
            "Start local Ollama at 127.0.0.1:11434 and try again."
        ) from None


def profile_environment(scratch, *, serving_product):
    # Share local model weights, never the user's token store or profile.
    env = {"HOME": str(scratch), "PATH": os.defpath, "LANG": "en_US.UTF-8"}
    hf_home = Path(os.environ.get("HF_HOME", Path.home() / ".cache/huggingface"))
    hub = Path(os.environ.get("HF_HUB_CACHE", hf_home / "hub")).expanduser().resolve()
    if hub.is_dir():
        env["HF_HUB_CACHE"] = str(hub)
    env["HF_HUB_DISABLE_TELEMETRY"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    if serving_product:
        # Same installed capabilities as the app. Leave profile settings behind.
        override = os.environ.get("ASSISTANT_MACHINE")
        machine = Path.home() / "Library/Application Support/Splash/machine.toml"
        if override or machine.is_file():
            env["ASSISTANT_MACHINE"] = str(
                Path(override or machine).expanduser().resolve()
            )
        paths = [*os.defpath.split(os.pathsep), "/opt/homebrew/bin", "/usr/local/bin"]
        ffmpeg = shutil.which("ffmpeg")
        if ffmpeg:
            paths.append(str(Path(ffmpeg).absolute().parent))
        env["PATH"] = os.pathsep.join(dict.fromkeys(paths))
    return env


@contextmanager
def child(args, scratch, *, silent=False):
    env = profile_environment(
        scratch, serving_product="--product" in args and "--prepare" not in args
    )
    streams = (
        dict.fromkeys(("stdin", "stdout", "stderr"), subprocess.DEVNULL)
        if silent
        else {}
    )
    process = subprocess.Popen(args, cwd=scratch, env=env, **streams)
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


def wait_ready(server, port=PORT):
    deadline = time.monotonic() + 150
    while server.poll() is None and time.monotonic() < deadline:
        try:
            morning = local_json(port, "/v0/day")["morning"]
            status = local_json(port, "/v0/status")
        except (OSError, HTTPException):
            time.sleep(0.25)
            continue
        if morning.get("name") != "Maya" or server.poll() is not None:
            break
        if (
            not status.get("demo_at")
            or status.get("initiative_chat")
            or status.get("decision_chat")
        ):
            raise SystemExit("This server is not running the full Splash demo.")
        if status.get("model") == "waking":
            time.sleep(0.5)
            continue
        if status.get("model") != "ready":
            raise SystemExit(
                "Splash could not reach the chat model. Check local Ollama."
            )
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
        "--port", type=int, default=PORT, help="Local demo port (default 8091)"
    )
    parser.add_argument(
        "--no-open", action="store_true", help="Print the URL without opening a browser"
    )
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("Choose a port between 1 and 65535.")
    preflight(args.model, args.port)
    url = demo_url(args.port)
    with tempfile.TemporaryDirectory(prefix="splash-ren-") as folder:
        scratch = Path(folder)
        command = [
            sys.executable,
            "-IBu",
            str(ROOT / "experiments/mira_morning.py"),
            str(scratch / "profile"),
            "--persona",
            "maya",
            "--local-project",
            "--product",
            "--model",
            args.model,
        ]
        print(f"Preparing Maya's morning locally with {args.model}…")
        with child([*command, "--prepare"], scratch) as prep:
            if prep.wait():
                raise SystemExit(
                    "Preparation failed. Check the messages above and verify the local model is running."
                )
        with child([*command, "--port", str(args.port)], scratch) as server:
            wait_ready(server, args.port)
            print(
                "Web search and page reading are live. Mail stays in the sample profile."
            )
            print(
                f"Ready at {url}. Keep this window open. Control-C stops the demo and discards this session."
            )
            if not args.no_open:
                subprocess.run(["/usr/bin/open", url], check=False)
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
