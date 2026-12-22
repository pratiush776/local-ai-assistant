"""Hermetic runs: every thread run starts from a declared, frozen seed and cannot touch
live data or the internet.

    seed (frozen once)      <data root>/evals/replay/seed-20261129/
        manifest.json           every file with its SHA-256, checked before each run
        data/rag.db             the knowledge database as it was when frozen
        data/assets/persona/    the persona's inbox, calendar and files

    scratch (one per run)   <run folder>/scratch/<thread>-r<n>/
        data/                   a copy of the seed's data tree
        data/assistant.db       a fresh application database, created by the backend

The assistant runs in a fresh subprocess whose working directory is the scratch tree
(its data paths are relative to the working directory), so no module-level state leaks
from one run to the next and nothing it writes lands outside scratch. The wire tap stays
in the parent. Parent and worker exchange one JSON object per line.

Three more walls, because "it happened not to" is not isolation:
  - the worker gets a short, explicit environment instead of the caller's;
  - inside the worker a network guard refuses any connection that is not to this machine
    and keeps a list of what it refused;
  - the web tools are served from recorded fixtures (webfixtures.py).
"""

import errno
import hashlib
import ipaddress
import json
import os
import queue
import shutil
import socket
import sqlite3
import subprocess
import sys
import threading
import time
from contextlib import closing
from pathlib import Path

from ... import clock
from .driver import DRIVER, ApprovalPolicy, TurnResult

SEED_NAME = "seed-20261129"
# What the seed holds, relative to the data root.
SEED_DATABASE = "rag.db"
SEED_TREES = ("assets/persona",)
SEED_NOTE = (
    "The application database is not part of the seed: every run starts with a fresh "
    "one, which the backend fills from data/assets/persona/calendar.json on first use. "
    "The knowledge index (memory cards) lives in the application database and was "
    "empty when this seed was frozen, so a fresh database reproduces that state."
)

# Variables the worker inherits. Everything else is set here or left out — in
# particular no API key: a hermetic run cannot make a paid call.
_INHERITED = (
    "PATH",
    "HOME",
    "USER",
    "LOGNAME",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "TMPDIR",
    "PYTHONPATH",
    "VIRTUAL_ENV",
    "HF_HOME",
    "XDG_CACHE_HOME",
    "SYSTEMROOT",
)


def replay_root(data_root: Path) -> Path:
    return data_root / "evals" / "replay"


def seed_dir(data_root: Path, name: str = SEED_NAME) -> Path:
    return replay_root(data_root) / name


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _listing(root: Path) -> dict[str, dict]:
    """Every file under `root`, by its path relative to root's parent."""
    return {
        str(path.relative_to(root.parent)): {
            "sha256": sha256(path),
            "bytes": path.stat().st_size,
        }
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def _copy_database(source: Path, target: Path) -> None:
    """Copy a SQLite file without disturbing it. A plain copy is exact when nothing is
    waiting in the write-ahead log; otherwise SQLite's own backup reads it consistently."""
    wal = source.with_name(source.name + "-wal")
    if not wal.exists() or wal.stat().st_size == 0:
        shutil.copyfile(source, target)
        return
    with (
        closing(sqlite3.connect(f"file:{source}?mode=ro", uri=True)) as src,
        closing(sqlite3.connect(target)) as dst,
    ):
        src.backup(dst)


def _table_counts(database: Path) -> dict:
    """Row counts of a SQLite file, read-only, for the manifest's record of live state.
    A note, not a dependency: a file that cannot be read yields an empty record."""
    if not database.exists():
        return {}
    counts: dict = {}
    try:
        with closing(sqlite3.connect(f"file:{database}?mode=ro", uri=True)) as conn:
            names = [
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
                )
            ]
            for name in names:
                try:
                    # the table names come from the file's own catalogue
                    query = f'SELECT count(*) FROM "{name}"'
                    counts[name] = conn.execute(query).fetchone()[0]
                except sqlite3.Error:
                    counts[name] = None  # a table this plain connection cannot read
    except sqlite3.Error:
        return {}
    return counts


def freeze_seed(data_root: Path, name: str = SEED_NAME) -> Path:
    """Copy today's knowledge database and persona assets into a new seed and write its
    manifest. A seed is written once: an existing one is never touched."""
    seed = seed_dir(data_root, name)
    if seed.exists():
        raise FileExistsError(f"{seed} exists; a frozen seed is never rewritten")
    staging = seed.with_name(seed.name + ".partial")
    if staging.exists():
        shutil.rmtree(staging)
    (staging / "data").mkdir(parents=True)
    _copy_database(data_root / SEED_DATABASE, staging / "data" / SEED_DATABASE)
    for tree in SEED_TREES:
        shutil.copytree(
            data_root / tree,
            staging / "data" / tree,
            ignore=shutil.ignore_patterns(".DS_Store"),
        )
    manifest = {
        "name": name,
        "frozen_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "source": str(data_root.resolve()),
        "files": _listing(staging / "data"),
        "application_database_when_frozen": _table_counts(data_root / "assistant.db"),
        "note": SEED_NOTE,
    }
    (staging / "manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    staging.rename(seed)
    return seed


def read_manifest(seed: Path) -> dict:
    return json.loads((seed / "manifest.json").read_text(encoding="utf-8"))


def manifest_digest(seed: Path) -> str:
    """The seed's identity for a run manifest: the hash of its manifest file."""
    return sha256(seed / "manifest.json")


def seed_problems(seed: Path) -> list[str]:
    """Everything that makes this seed not the one its manifest describes."""
    if not (seed / "manifest.json").is_file():
        return [f"no seed at {seed} (create it once with --freeze-seed)"]
    expected = read_manifest(seed)["files"]
    actual = _listing(seed / "data")
    problems = [f"missing: {name}" for name in sorted(set(expected) - set(actual))]
    problems += [
        f"not in the manifest: {name}" for name in sorted(set(actual) - set(expected))
    ]
    problems += [
        f"changed: {name}"
        for name in sorted(set(expected) & set(actual))
        if expected[name]["sha256"] != actual[name]["sha256"]
    ]
    return problems


def build_scratch(seed: Path, scratch: Path) -> Path:
    """A fresh working tree for one run: a copy of the seed's data, nothing else."""
    if scratch.exists():
        raise FileExistsError(f"{scratch} exists; every run gets a new scratch tree")
    shutil.copytree(seed / "data", scratch / "data")
    return scratch


def worker_environment(scratch: Path, *, model_server_url: str, today: str) -> dict:
    """The worker's whole environment. `ASSISTANT_*` settings of the caller are passed
    on (they configure the system under test) and then pinned where a run must not
    depend on them."""
    env = {name: os.environ[name] for name in _INHERITED if name in os.environ}
    env.update({k: v for k, v in os.environ.items() if k.startswith("ASSISTANT_")})
    env.update(
        ASSISTANT_DB_PATH=str(scratch / "data" / "assistant.db"),
        ASSISTANT_DEMO_CALENDAR="1",
        ASSISTANT_TODAY=today,
        ASSISTANT_LOCAL_TIME=clock.MORNING,
        ASSISTANT_MODEL_SERVER_URL=model_server_url,
        RETRIEVAL_BACKEND="sqlite",
        HF_HUB_OFFLINE="1",
        TRANSFORMERS_OFFLINE="1",
        TOKENIZERS_PARALLELISM="false",
        PYTHONUNBUFFERED="1",
    )
    return env


def check_labels_in_scratch(
    seed: Path,
    scratch: Path,
    *,
    model_server_url: str,
    today: str,
    log_path: Path,
    thinking: str = "off",
    timeout_s: float = 900.0,
) -> list[dict]:
    """Have the backend's own tools answer every scripted read turn, inside a scratch
    tree, and return one row per look-up (worker.py --check-labels). No chat model is
    called; the search over files needs the embedding model."""
    build_scratch(seed, scratch)
    command = [sys.executable, "-m", "assistant.evals.replay.worker"]
    command += ["--thinking", thinking, "--check-labels"]
    environment = worker_environment(
        scratch, model_server_url=model_server_url, today=today
    )
    log_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with log_path.open("ab") as log:
            done = subprocess.run(
                command,
                cwd=scratch,
                env=environment,
                stdout=subprocess.PIPE,
                stderr=log,
                text=True,
                encoding="utf-8",
                timeout=timeout_s,
                check=False,
            )
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    lines = [line for line in done.stdout.splitlines() if line.strip()]
    if done.returncode != 0 or not lines:
        raise WorkerError(
            f"the label check failed (code {done.returncode}); see {log_path}"
        )
    return json.loads(lines[-1])["rows"]


# ----------------------------------- network guard -----------------------------------
def _is_local(host) -> bool:
    if host is None:
        return True
    if isinstance(host, bytes):
        host = host.decode("ascii", "replace")
    if host in ("", "localhost"):
        return True
    try:
        return ipaddress.ip_address(host.split("%", 1)[0]).is_loopback
    except ValueError:
        return False


class NetworkGuard:
    """While installed, a connection or a name lookup that is not for this machine fails
    at once, and is written down in `blocked`. Installed in the worker before the first
    turn; `remove()` exists so a test can put the real functions back."""

    def __init__(self) -> None:
        self.blocked: list[str] = []
        self._real: dict | None = None

    def install(self) -> "NetworkGuard":
        if self._real is not None:
            return self
        real = self._real = {
            "connect": socket.socket.connect,
            "connect_ex": socket.socket.connect_ex,
            "getaddrinfo": socket.getaddrinfo,
        }
        guard = self

        def check(address) -> None:
            # Internet addresses are (host, port, ...) tuples; a local socket's is a path.
            if isinstance(address, tuple) and address and not _is_local(address[0]):
                guard.blocked.append(str(address[0]))
                raise OSError(
                    errno.ENETUNREACH,
                    f"replay runs are hermetic: no connection to {address[0]}",
                )

        def connect(sock, address):
            check(address)
            return real["connect"](sock, address)

        def connect_ex(sock, address):
            check(address)
            return real["connect_ex"](sock, address)

        def getaddrinfo(host, *args, **kwargs):
            if not _is_local(host):
                guard.blocked.append(str(host))
                raise socket.gaierror(
                    socket.EAI_NONAME, f"replay runs are hermetic: no lookup of {host}"
                )
            return real["getaddrinfo"](host, *args, **kwargs)

        socket.socket.connect = connect
        socket.socket.connect_ex = connect_ex
        socket.getaddrinfo = getaddrinfo
        return self

    def remove(self) -> None:
        if self._real is None:
            return
        socket.socket.connect = self._real["connect"]
        socket.socket.connect_ex = self._real["connect_ex"]
        socket.getaddrinfo = self._real["getaddrinfo"]
        self._real = None


# --------------------------- the parent's side of a worker ---------------------------
class WorkerError(RuntimeError):
    """The worker process failed, exited or stopped answering."""


class WorkerDriver:
    """A Driver whose assistant lives in a fresh subprocess inside a scratch tree.

    It forwards `open` / `send` / `close` to the driver running in the worker
    (worker.py) and hands back the same `TurnResult`, so the suite does not care that a
    process boundary is in between."""

    name = DRIVER

    def __init__(
        self,
        scratch: Path,
        *,
        model_server_url: str,
        today: str,
        log_path: Path,
        web_fixtures: Path | None = None,
        thinking: str = "off",
        turn_timeout_s: float = 900.0,
        start_timeout_s: float = 180.0,
    ) -> None:
        self.scratch = scratch
        self.environment = worker_environment(
            scratch, model_server_url=model_server_url, today=today
        )
        self.blocked_network: list[str] = []
        self.info: dict = {}
        self._command = [sys.executable, "-m", "assistant.evals.replay.worker"]
        self._command += ["--thinking", thinking]
        if web_fixtures is not None:
            self._command += ["--web-fixtures", str(web_fixtures)]
        self._log_path = log_path
        self._turn_timeout_s = turn_timeout_s
        self._start_timeout_s = start_timeout_s
        self._process: subprocess.Popen | None = None
        self._lines: queue.Queue = queue.Queue()
        self._log = None

    def start(self) -> dict:
        self._log_path.parent.mkdir(parents=True, exist_ok=True)
        self._log = self._log_path.open("ab")
        self._process = subprocess.Popen(  # our own interpreter, our own module
            self._command,
            cwd=self.scratch,
            env=self.environment,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=self._log,
            text=True,
            encoding="utf-8",
        )
        threading.Thread(target=self._pump, daemon=True).start()
        ready = self._read(self._start_timeout_s)
        if not ready.get("ready"):
            raise WorkerError(f"the worker did not start: {ready}")
        self.info = ready
        return ready

    def _pump(self) -> None:
        for line in self._process.stdout:
            self._lines.put(line)
        self._lines.put(None)  # the worker closed its side

    def _read(self, timeout_s: float) -> dict:
        try:
            line = self._lines.get(timeout=timeout_s)
        except queue.Empty:
            self.kill()
            raise WorkerError(
                f"no answer from the worker in {timeout_s:.0f} s"
            ) from None
        if line is None:
            code = self._process.wait()
            raise WorkerError(
                f"the worker exited (code {code}); see {self._log_path}\n{self._log_tail()}"
            )
        return json.loads(line)

    def _log_tail(self, lines: int = 15) -> str:
        try:
            text = self._log_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""
        return "\n".join(text.splitlines()[-lines:])

    def _call(self, command: dict, timeout_s: float) -> dict:
        if self._process is None or self._process.poll() is not None:
            raise WorkerError("the worker is not running")
        self._process.stdin.write(json.dumps(command) + "\n")
        self._process.stdin.flush()
        reply = self._read(timeout_s)
        if not reply.get("ok"):
            raise WorkerError(reply.get("error", "the worker reported a failure"))
        self.blocked_network = reply.get("blocked_network", self.blocked_network)
        return reply

    # ---- the Driver interface ----
    def open(self, thread_id: str, history: list[dict] | None = None) -> None:
        self._call({"op": "open", "thread_id": thread_id, "history": history}, 60.0)

    def send(self, thread_id: str, text: str, approval: ApprovalPolicy) -> TurnResult:
        reply = self._call(
            {"op": "send", "thread_id": thread_id, "text": text, "approval": approval},
            self._turn_timeout_s,
        )
        return TurnResult.from_json(reply["result"])

    def close(self) -> None:
        process, self._process = self._process, None
        if process is not None:
            if process.poll() is None:
                try:
                    process.stdin.write(json.dumps({"op": "close"}) + "\n")
                    process.stdin.flush()
                    process.wait(timeout=20)
                except (OSError, subprocess.TimeoutExpired):
                    process.kill()
                    process.wait()
            for stream in (process.stdin, process.stdout):
                try:
                    stream.close()
                except OSError:
                    pass
        if self._log is not None:
            self._log.close()
            self._log = None

    def kill(self) -> None:
        if self._process is not None and self._process.poll() is None:
            self._process.kill()
            self._process.wait()
