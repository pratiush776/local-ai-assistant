"""Pictures made in the background: one job per picture, drawn by the picture engine, a
program outside the app's install that the app is told the path of, with the folder of
the model it draws with (`Engine`).

A job is a row of its own table in the app's database (`media_jobs`), never part of the
conversation record: the chat it was asked for reads it beside the record. The table is
the only truth about a job. A turn makes it ``waiting`` (`make`); the one worker of the
app (`Worker`) takes the jobs in the order they were made, one at a time, makes each
``working``, and ends it ``done`` with its picture saved as a file of its chat
(`attachments.save`), or ``failed`` with a sentence for the person. A job is
``cancelled`` by writing so (`cancel`), and a chat's jobs go with the chat (`forget`):
the worker reads its job's row a few times a second while the engine works and stops
the engine when the job is cancelled or gone. Every write that ends a job is made only
while the job is still ``working``, so the first ending stands.

The engine runs as a process group of its own, so stopping it stops whatever it started,
with its output in a file of the job's scratch folder (its last lines are logged when it
fails; the person reads only the sentence). It prints a progress line as each step ends,
which is the job's progress (`step` of `steps`), and the worker keeps the moment each step
ended (`step_ends`): it is not asked for a picture of each step, which costs several
times the drawing itself.

At the app's start, a job an earlier run left ``waiting`` or ``working`` is ``failed``
(`fail_unfinished`): nothing finishes it any more.
"""

import json
import logging
import os
import re
import secrets
import shutil
import signal
import sqlite3
import subprocess
import tempfile
import threading
import time
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass, fields
from datetime import UTC, datetime
from pathlib import Path

from assistant.conversations import attachments

log = logging.getLogger(__name__)

# The picture engine's command line, as the engine on this Mac (mflux) takes it. The
# model is a fine-tune of Qwen-Image 2.1, in a folder of the engine's own 4-bit form;
# the folder also holds the publisher's few-step add-ons (`ADDONS`), each of which
# makes a picture in its own number of steps without a second pass per step
# (`--guidance 1`). A picture is drawn at one of the `QUALITIES`, which is its number of
# steps: ``normal`` unless a quick one was asked for. The add-ons are trained on the
# model's schedule without its last stretch, which the engine does not have: `SCHEDULE`
# names it, in the folder `ENGINE_CODE` of this package. The engine unloads the part
# that reads the description before it draws (`--low-ram`), which halves the memory it
# needs.
BASE_MODEL = "qwen-image-2.1"
QUALITIES = {"quick": 4, "normal": 8}
DEFAULT_QUALITY = "normal"
ADDONS = {4: "turbo-4step.safetensors", 8: "turbo-8step.safetensors"}
SCHEDULE = "plain_shift.PlainShift"
ENGINE_CODE = Path(__file__).parent / "engine"
# Each size's side in pixels (the picture is square).
SIZES = {"small": 512, "medium": 768, "large": 1024}
DEFAULT_SIZE = "small"
# The engine's own environment, added to the app's: it never reaches the network, and
# the only code it is given beside its own is the schedule.
ENGINE_ENV = {"HF_HUB_OFFLINE": "1", "PYTHONPATH": str(ENGINE_CODE)}

KIND = "picture"
STATES = ("waiting", "working", "done", "failed", "cancelled")
UNFINISHED = ("waiting", "working")
PICTURE_TYPE = "image/png"  # what the engine writes
TIME_LIMIT_SECONDS = 600  # a job working longer is stopped and failed
POLL_SECONDS = 0.2  # how often the worker looks at its job while the engine works
STOP_SECONDS = 10.0  # how long the app's shutdown waits for the worker
OUTPUT_LINES = 20  # the last lines of a failed engine's output that are logged
PROGRESS_BYTES = 4096  # how much of the end of the engine's output is read for its step
# A job's `step_ends`, as its column: a JSON list of seconds.
_STEP_ENDS = "step_ends TEXT NOT NULL DEFAULT '[]'"

# The sentence the person reads for each way a job fails.
FAILED = "The picture could not be made."
NO_MEMORY = "There was not enough memory to make the picture."
TOO_LONG = "The picture took too long and was stopped."
RESTARTED = "Splash was restarted before the picture was finished."

# What the engine prints when the Mac had too little memory for it.
_OUT_OF_MEMORY = re.compile(
    r"out of memory|outofmemory|insufficient memory", re.IGNORECASE
)


@dataclass(frozen=True)
class Job:
    """One job, as its row holds it. `n` is its place in the order jobs were made;
    `step_ends` the seconds since it started at which each of its finished steps ended,
    in order; `seconds` how long it really worked, once it is ``done``; `attachment_id`
    its picture, once it is ``done``; `error` the sentence for the person, once it is
    ``failed``."""

    n: int
    id: str
    thread_id: str
    turn_id: str
    kind: str
    description: str
    size: str
    seed: int
    state: str
    step: int
    steps: int
    step_ends: tuple[float, ...]
    made_at: str
    started_at: str | None
    ended_at: str | None
    seconds: float | None
    attachment_id: str | None
    error: str | None


@dataclass(frozen=True)
class Engine:
    """The picture engine: its `command`, a file this process may run, and `model`,
    the folder of the model it draws with (the few-step add-ons `ADDONS` in it)."""

    command: Path
    model: Path


def usable(engine: Engine) -> bool:
    """Whether the engine's command is an existing file this process may run, and its
    model folder holds the add-ons."""
    return (
        engine.command.is_file()
        and os.access(engine.command, os.X_OK)
        and all((engine.model / addon).is_file() for addon in ADDONS.values())
    )


@contextmanager
def _connect(path: Path) -> Iterator[sqlite3.Connection]:
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.row_factory = sqlite3.Row
        # a job's description is the chat's: what is deleted is overwritten with zeros
        db.execute("PRAGMA secure_delete = ON")
        db.execute(f"""
            CREATE TABLE IF NOT EXISTS media_jobs (
                n             INTEGER PRIMARY KEY AUTOINCREMENT,
                id            TEXT NOT NULL UNIQUE,
                thread_id     TEXT NOT NULL,
                turn_id       TEXT NOT NULL,
                kind          TEXT NOT NULL,
                description   TEXT NOT NULL,
                size          TEXT NOT NULL,
                seed          INTEGER NOT NULL,
                state         TEXT NOT NULL CHECK (state IN {STATES}),
                step          INTEGER NOT NULL DEFAULT 0,
                steps         INTEGER NOT NULL,
                {_STEP_ENDS},
                made_at       TEXT NOT NULL,
                started_at    TEXT,
                ended_at      TEXT,
                seconds       REAL,
                attachment_id TEXT,
                error         TEXT
            )
        """)
        db.execute(
            "CREATE INDEX IF NOT EXISTS idx_media_jobs_thread "
            "ON media_jobs(thread_id, n)"
        )
        if not _has_step_ends(db):  # a table made before jobs kept their step ends
            db.execute("BEGIN IMMEDIATE")  # one connection adds the column
            if not _has_step_ends(db):
                db.execute(f"ALTER TABLE media_jobs ADD COLUMN {_STEP_ENDS}")
            db.commit()
        yield db


def _has_step_ends(db: sqlite3.Connection) -> bool:
    found = db.execute(
        "SELECT 1 FROM pragma_table_info('media_jobs') WHERE name = 'step_ends'"
    )
    return found.fetchone() is not None


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _job(row: sqlite3.Row) -> Job:
    values = {field.name: row[field.name] for field in fields(Job)}
    values["step_ends"] = tuple(json.loads(values["step_ends"]))
    return Job(**values)


def make(
    thread_id: str,
    turn_id: str,
    description: str,
    size: str,
    quality: str = DEFAULT_QUALITY,
    *,
    db_path: Path,
) -> tuple[Job, int]:
    """A new ``waiting`` job for a picture of `description` at `size` and `quality`,
    asked for in the turn `turn_id` of the chat `thread_id`, with a random seed; and
    how many unfinished jobs are before it."""
    with _connect(db_path) as db:
        db.execute("BEGIN IMMEDIATE")  # the count and the new row as one step
        ahead = db.execute(
            "SELECT COUNT(*) FROM media_jobs WHERE state IN (?, ?)", UNFINISHED
        ).fetchone()[0]
        job_id = secrets.token_hex(16)
        db.execute(
            "INSERT INTO media_jobs (id, thread_id, turn_id, kind, description, size, "
            "seed, state, steps, made_at) VALUES (?, ?, ?, ?, ?, ?, ?, 'waiting', ?, ?)",
            (
                job_id,
                thread_id,
                turn_id,
                KIND,
                description,
                size,
                secrets.randbelow(2**31),
                QUALITIES[quality],
                _now(),
            ),
        )
        row = db.execute("SELECT * FROM media_jobs WHERE id = ?", (job_id,)).fetchone()
    return _job(row), ahead


def get(job_id: str, *, db_path: Path) -> Job | None:
    """The job `job_id`, or None."""
    with _connect(db_path) as db:
        row = db.execute("SELECT * FROM media_jobs WHERE id = ?", (job_id,)).fetchone()
    return None if row is None else _job(row)


def of_thread(thread_id: str, *, db_path: Path) -> list[Job]:
    """The chat's jobs, in the order they were made."""
    with _connect(db_path) as db:
        rows = db.execute(
            "SELECT * FROM media_jobs WHERE thread_id = ? ORDER BY n", (thread_id,)
        ).fetchall()
    return [_job(row) for row in rows]


def with_ahead(thread_id: str, *, db_path: Path) -> list[tuple[Job, int]]:
    """The chat's jobs, in the order they were made, each with how many unfinished jobs
    (of any chat) are before it while it waits, else 0: one query."""
    with _connect(db_path) as db:
        rows = db.execute(
            "SELECT job.*, CASE WHEN job.state = 'waiting' THEN ("
            " SELECT COUNT(*) FROM media_jobs AS other"
            " WHERE other.state IN (?, ?) AND other.n < job.n"
            ") ELSE 0 END AS ahead "
            "FROM media_jobs AS job WHERE job.thread_id = ? ORDER BY job.n",
            (*UNFINISHED, thread_id),
        ).fetchall()
    return [(_job(row), row["ahead"]) for row in rows]


def cancel(job_id: str, *, db_path: Path) -> Job | None:
    """Cancel the job `job_id` when it is ``waiting`` or ``working`` (the worker stops
    the engine of a working one); an ended job is left as it is. The job as it is
    afterwards, or None when there is none."""
    with _connect(db_path) as db:
        db.execute(
            "UPDATE media_jobs SET state = 'cancelled', ended_at = ? "
            "WHERE id = ? AND state IN (?, ?)",
            (_now(), job_id, *UNFINISHED),
        )
    return get(job_id, db_path=db_path)


def forget(thread_id: str, *, db_path: Path) -> None:
    """Remove every job of the chat `thread_id`, as its chat is deleted: a waiting one
    is never taken, and the worker stops the engine of a working one."""
    with _connect(db_path) as db:
        db.execute("DELETE FROM media_jobs WHERE thread_id = ?", (thread_id,))


def fail_unfinished(*, db_path: Path) -> int:
    """At the app's start: every job an earlier run left ``waiting`` or ``working`` is
    ``failed`` with `RESTARTED`. How many were."""
    with _connect(db_path) as db:
        changed = db.execute(
            "UPDATE media_jobs SET state = 'failed', error = ?, ended_at = ? "
            "WHERE state IN (?, ?)",
            (RESTARTED, _now(), *UNFINISHED),
        )
    return changed.rowcount


def attachment(job: Job) -> dict | None:
    """A done job's picture as a turn's files are read (``{"id", "kind",
    "media_type"}``); None for a job that is not done."""
    if job.state != "done" or job.attachment_id is None:
        return None
    return {"id": job.attachment_id, "kind": "image", "media_type": PICTURE_TYPE}


def page(job: Job, *, db_path: Path) -> dict:
    """The job as the page reads it (web/API.md, Job): how long it has worked
    (`elapsed_s`, from its start to its end or to now; null before it started), how
    many unfinished jobs are before it while it waits (`ahead`), its picture once done
    and its sentence once failed."""
    return {
        "id": job.id,
        "kind": job.kind,
        "state": job.state,
        "step": job.step,
        "steps": job.steps,
        "elapsed_s": _elapsed(job),
        "ahead": _ahead(job, db_path) if job.state == "waiting" else 0,
        "size": job.size,
        "description": job.description,
        "attachment": attachment(job),
        "error": job.error if job.state == "failed" else None,
    }


def quality(job: Job) -> str:
    """The quality the job is drawn at, which is its number of steps (a job of an
    earlier engine, with another number, reads as the default)."""
    return next(
        (name for name, steps in QUALITIES.items() if steps == job.steps),
        DEFAULT_QUALITY,
    )


def _elapsed(job: Job) -> float | None:
    if job.seconds is not None:
        return job.seconds
    if job.started_at is None:
        return None
    started = datetime.fromisoformat(job.started_at)
    ended = (
        datetime.now(UTC)
        if job.ended_at is None
        else datetime.fromisoformat(job.ended_at)
    )
    return round(max(0.0, (ended - started).total_seconds()), 1)


def _ahead(job: Job, db_path: Path) -> int:
    with _connect(db_path) as db:
        return db.execute(
            "SELECT COUNT(*) FROM media_jobs WHERE state IN (?, ?) AND n < ?",
            (*UNFINISHED, job.n),
        ).fetchone()[0]


def _take(db_path: Path) -> Job | None:
    """The oldest waiting job, made ``working``; None when none waits."""
    with _connect(db_path) as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT * FROM media_jobs WHERE state = 'waiting' ORDER BY n LIMIT 1"
        ).fetchone()
        if row is None:
            return None
        db.execute(
            "UPDATE media_jobs SET state = 'working', started_at = ? WHERE n = ?",
            (_now(), row["n"]),
        )
        row = db.execute("SELECT * FROM media_jobs WHERE n = ?", (row["n"],)).fetchone()
    return _job(row)


def _state(job_id: str, db_path: Path) -> str | None:
    """The job's state now; None once it is gone (its chat was deleted)."""
    with _connect(db_path) as db:
        row = db.execute(
            "SELECT state FROM media_jobs WHERE id = ?", (job_id,)
        ).fetchone()
    return None if row is None else row["state"]


def _working(job_id: str, db_path: Path, sql: str, values: tuple) -> bool:
    """Run ``UPDATE media_jobs SET <sql>`` on the job while it is ``working``. Whether
    it was."""
    with _connect(db_path) as db:
        changed = db.execute(
            f"UPDATE media_jobs SET {sql} WHERE id = ? AND state = 'working'",
            (*values, job_id),
        )
    return changed.rowcount == 1


def _fail(job_id: str, error: str, seconds: float, db_path: Path) -> None:
    _working(
        job_id,
        db_path,
        "state = 'failed', error = ?, ended_at = ?, seconds = ?",
        (error, _now(), seconds),
    )


def _stop(process: subprocess.Popen) -> None:
    """Kill the engine's process group, and wait for the engine."""
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass  # the group has ended already (macOS refuses one left only unreaped)
    process.wait()


def _step(output: Path, steps: int) -> int:
    """The newest of `steps` steps the engine has printed as done, in the last
    progress line of its output ("| 3/8 [00:14<00:22, ..."); 0 before the first."""
    try:
        with output.open("rb") as printed:
            printed.seek(0, os.SEEK_END)
            printed.seek(max(0, printed.tell() - PROGRESS_BYTES))
            tail = printed.read()
    except OSError:
        return 0
    found = re.findall(rb"\| *(\d+)/%d \[" % steps, tail)
    return min(int(found[-1]), steps) if found else 0


def _tail(output: Path) -> str:
    """The last lines the engine printed."""
    try:
        lines = output.read_text(errors="replace").splitlines()
    except OSError:
        return ""
    return "\n".join(lines[-OUTPUT_LINES:])


class Worker:
    """The app's one worker: a thread that takes the waiting jobs in the order they
    were made and has the picture engine at `engine` draw each, from `start` to
    `stop`. `add` makes a job and wakes it."""

    def __init__(self, engine: Engine, *, db_path: Path) -> None:
        self.engine = engine
        self.db_path = db_path
        self._wake = threading.Event()
        self._stopping = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(
            target=self._loop, name="media-jobs", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        """Stop the worker: the engine of the job working is stopped, and that job is
        left ``working`` for the next start to fail (`fail_unfinished`)."""
        self._stopping.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(STOP_SECONDS)
            if self._thread.is_alive():
                log.warning("the picture worker did not stop in time")

    def add(
        self,
        thread_id: str,
        turn_id: str,
        description: str,
        size: str,
        quality: str = DEFAULT_QUALITY,
    ) -> tuple[Job, int]:
        """`make` a job, and wake the worker for it."""
        made = make(
            thread_id, turn_id, description, size, quality, db_path=self.db_path
        )
        self._wake.set()
        return made

    def _loop(self) -> None:
        while not self._stopping.is_set():
            job = _take(self.db_path)
            if job is None:
                self._wake.wait()
                self._wake.clear()
                continue
            began = time.monotonic()
            folder = Path(tempfile.mkdtemp(prefix="splash-picture-"))
            try:
                self._draw(job, folder, began)
            except Exception:
                log.exception("the picture job %s failed", job.id)
                _fail(job.id, FAILED, _since(began), self.db_path)
            finally:
                shutil.rmtree(folder, ignore_errors=True)

    def _draw(self, job: Job, folder: Path, began: float) -> None:
        """Have the engine draw the job's picture in `folder`, and end the job by how
        that went."""
        side = str(SIZES[job.size])
        final = folder / "final.png"
        command = [
            str(self.engine.command),
            "--model",
            str(self.engine.model),
            "--base-model",
            BASE_MODEL,
            "--lora",
            str(self.engine.model / ADDONS[job.steps]),
            "1.0",
            "--no-bake-lora",
            "--scheduler",
            SCHEDULE,
            "--guidance",
            "1",
            "--low-ram",
            "--prompt",
            job.description,
            "--steps",
            str(job.steps),
            "--seed",
            str(job.seed),
            "--width",
            side,
            "--height",
            side,
            "--output",
            str(final),
        ]
        output = folder / "output.txt"
        with output.open("wb") as printed:
            process = subprocess.Popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=printed,
                stderr=subprocess.STDOUT,
                env={**os.environ, **ENGINE_ENV},
                start_new_session=True,
            )
            ended = self._watch(job, process, output, began)
        if ended != "exited":
            if ended == "time":
                _fail(job.id, TOO_LONG, _since(began), self.db_path)
            return  # cancelled, gone with its chat, or the app is stopping
        if process.returncode == 0 and final.is_file():
            self._keep(job, final.read_bytes(), _since(began))
            return
        said = _tail(output)
        log.warning(
            "the picture engine failed on job %s (exit %s):\n%s",
            job.id,
            process.returncode,
            said,
        )
        error = NO_MEMORY if _OUT_OF_MEMORY.search(said) else FAILED
        _fail(job.id, error, _since(began), self.db_path)

    def _watch(
        self, job: Job, process: subprocess.Popen, output: Path, began: float
    ) -> str:
        """Follow the engine until it exits ("exited"), the job is no longer working
        ("gone"), it reaches the time limit ("time") or the worker stops ("stopping");
        in all but the first the engine is stopped. The job's `step` follows the
        progress lines the engine prints in `output`, and its `step_ends` gain the
        seconds since `began` at which the step rose, one for each step it rose by: the
        steps finished between two looks end at the same moment."""
        deadline = time.monotonic() + TIME_LIMIT_SECONDS
        ends: list[float] = []
        while True:
            seen = _step(output, job.steps)
            if seen > len(ends):
                ends.extend([_since(began)] * (seen - len(ends)))
                _working(
                    job.id,
                    self.db_path,
                    "step = ?, step_ends = ?",
                    (seen, json.dumps(ends)),
                )
            if process.poll() is not None:
                return "exited"
            if self._stopping.is_set():
                ended = "stopping"
            elif _state(job.id, self.db_path) != "working":
                ended = "gone"
            elif time.monotonic() >= deadline:
                ended = "time"
            else:
                self._stopping.wait(POLL_SECONDS)
                continue
            _stop(process)
            return ended

    def _keep(self, job: Job, data: bytes, seconds: float) -> None:
        """Save the picture as a file of the job's chat and end the job ``done``. A job
        cancelled or gone by then keeps nothing."""
        if _state(job.id, self.db_path) != "working":
            return
        try:
            saved = attachments.save(job.thread_id, data, db_path=self.db_path)
        except ValueError:
            log.warning("the picture engine wrote no picture for job %s", job.id)
            _fail(job.id, FAILED, seconds, self.db_path)
            return
        if saved["media_type"] != PICTURE_TYPE:
            self._unsave(job, saved["id"])
            log.warning("the picture engine wrote no PNG for job %s", job.id)
            _fail(job.id, FAILED, seconds, self.db_path)
            return
        done = _working(
            job.id,
            self.db_path,
            "state = 'done', step = steps, attachment_id = ?, ended_at = ?, "
            "seconds = ?",
            (saved["id"], _now(), seconds),
        )
        if not done:  # cancelled or gone while it was saved
            self._unsave(job, saved["id"])

    def _unsave(self, job: Job, attachment_id: str) -> None:
        """Remove the picture `attachment_id` saved for the job and not kept. When the
        job is gone, its chat was deleted while the picture was saved, and the chat's
        folder, which the save made again, goes too: a deleted chat keeps no file."""
        attachments.discard(job.thread_id, attachment_id, db_path=self.db_path)
        if _state(job.id, self.db_path) is None:
            attachments.remove(job.thread_id, db_path=self.db_path)


def _since(began: float) -> float:
    return round(time.monotonic() - began, 1)
