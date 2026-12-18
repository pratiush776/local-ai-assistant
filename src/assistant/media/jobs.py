"""Pictures and videos made in the background: one job per picture, drawn by the picture
engine, a program outside the app's install that the machine file names, with the
folder of the model it draws with and the rest of its command line (`machine.Pictures`);
and one job per video, made by the video engine, run with the Python of its own
environment and the model pack the machine file names (`machine.Video`).

A job is a row of its own table in the app's database (`media_jobs`), never part of the
conversation record: the chat it was asked for reads it beside the record. The table is
the only truth about a job. A turn makes it ``waiting`` (`make`); the one worker of the
app (`Worker`) takes the jobs in the order they were made, one at a time (a picture and
a video are never made at once). The job first in line is held (`held`) while the app
says it may not start yet (`Worker.hold`: the turn that asked for it still runs, or
its chat's answer is still being spoken); jobs behind it wait behind it. Taken, a job
is made ``working``, and ended ``done`` with its
picture or video saved as a file of its chat (`attachments.save`), or ``failed`` with a
sentence for the person. A job is ``cancelled`` by writing so (`cancel`), and a chat's
jobs go with the chat (`forget`): the worker reads its job's row a few times a second
while the engine works and stops the engine when the job is cancelled or gone. Every
write that ends a job is made only while the job is still ``working``, so the first
ending stands. A job that ended ``done`` or ``failed`` has a sentence Splash says of it
(`said`, the page shows it under the job's line), handed to the app once the job has
ended and what was put away for it is back (`Worker.on_end`).

The engine runs as a process group of its own, so stopping it stops whatever it started,
with its output in a file of the job's scratch folder (its last lines are logged when it
fails; the person reads only the sentence). It prints a progress line as each step ends,
which is the job's progress (`step` of `steps`), and the worker keeps the moment each step
ended (`step_ends`): it is not asked for a picture of each step, which costs several
times the drawing itself.

An edit or a video made from a picture keeps the ordered source ids and the hashes
of the approved bytes. The worker rechecks the bytes and gives the engine only
private copies. A video anchors just its first piece to the selected picture.
For a picture and animation approved together, both jobs enter the queue at
once. The second names the first job until that job supplies its exact output.

A video is made inside the app's keeper (`keeper.Keeper.making`), which first puts the
chat models and the voice away for the memory; a video job cancelled or deleted before
they are put away ends there. A picture is drawn inside the keeper the same way when
the machine file says so (`machine.Pictures.put_away`); otherwise nothing is put away
for it. A video is made in pieces of `machine.Video.piece_seconds`
(`_film`): the first from the
description, each next one continuing from the last `carry_frames` frames of the one
before, all with the job's description and seed; the pieces are then joined (`join`).
Each piece is drawn in two passes of the engine (8 steps, then 3 that sharpen it), so a
video's `steps` are 11 a piece, counted across its pieces, and its `stage` follows the
engine's own lines (`STAGES`). Between pieces the worker looks at the row again: a
cancelled or deleted job never starts its next piece. A video job's `size` holds its
length in seconds, as text.

Everything a job makes on the way (the engine's output, a video's pieces and the frames
carried between them) is in the job's scratch folder beside the database (`SCRATCH`),
removed when the job ends in any way.

At the app's start, a job an earlier run left ``waiting`` or ``working`` is ``failed``
(`fail_unfinished`): nothing finishes it any more, and what it left in its scratch
folder is removed.
"""

import hashlib
import json
import logging
import os
import random
import re
import secrets
import shutil
import signal
import sqlite3
import subprocess
import threading
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import copy_context
from dataclasses import dataclass, fields, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from assistant import machine, picture_ops, volatile
from assistant.conversations import attachments
from assistant.media import editing

if TYPE_CHECKING:
    from assistant.media.keeper import Keeper

log = logging.getLogger(__name__)
log.addFilter(volatile.public_record)

# The picture engine's command line, as the engine on this Mac (mflux) takes it: the
# engine, its model folder, base model, schedule and fixed flags are the machine
# file's (`machine.Pictures`). A picture is drawn at one of the qualities
# (`machine.QUALITIES`), which is its number of steps, with the few-step add-on made
# for that number (in the model folder): ``normal`` unless a quick one was asked for;
# and at one of the sizes (`machine.SIZES`), its side in pixels (the picture is
# square): ``small`` unless another was asked for. A schedule the engine does not have
# is in the folder `ENGINE_CODE` of this package.
DEFAULT_QUALITY = "normal"
DEFAULT_SIZE = "small"
ENGINE_CODE = Path(__file__).parent / "engine"
# The engine's own environment, added to the app's: it never reaches the network, and
# the only code it is given beside its own is the schedule and the two launchers.
ENGINE_ENV = {"HF_HUB_OFFLINE": "1", "PYTHONPATH": str(ENGINE_CODE)}

KIND = "picture"
VIDEO = "video"  # the kind of a video job
STATES = ("waiting", "working", "done", "failed", "cancelled")
# What a video job is doing, as the page shows it: waiting to be taken; the engine
# reading the description, drawing a piece's frames, sharpening them, making the
# piece's sound and its file; and the pieces being joined.
STAGES = ("waiting", "reading", "drawing", "sharpening", "sound", "joining")
UNFINISHED = ("waiting", "working")
PICTURE_TYPE = "image/png"  # what the engine writes
VIDEO_TYPE = "video/mp4"  # what the video engine writes, and a joined video is
TIME_LIMIT_SECONDS = 600  # a job working longer is stopped and failed
EDIT_LIMIT_SECONDS = (
    1800  # full editing schedule, also bounded by time without progress
)
PIECE_LIMIT_SECONDS = 900  # a video piece taking longer is stopped and its job failed
POLL_SECONDS = 0.2  # how often the worker looks at its job while the engine works
HOLD_SECONDS = 0.5  # how often the worker asks again whether a held job may start
# Why the job first in line may not start yet (`Worker.hold`): the turn that asked for it
# still runs, or its chat's answer is still being spoken.
HOLDS = ("turn", "speech")
STOP_SECONDS = 10.0  # how long the app's shutdown waits for the worker
OUTPUT_LINES = 20  # the last lines of a failed engine's output that are logged
PROGRESS_BYTES = 4096  # how much of the end of the engine's output is read for its step
# Where the jobs make what they make on the way, beside the database: a folder per job.
SCRATCH = "media-scratch"
_RENDER = threading.Lock()

# The video engine's launcher, shipped with the app and run with the engine's Python:
# it reads the description in two steps, which needs far less memory.
VIDEO_CODE = ENGINE_CODE / "video_lowpeak.py"
FFMPEG = "ffmpeg"  # cuts the frames a piece continues from, and joins the pieces
# The engine's passes over a piece: the steps each prints as its total, and the steps
# of the piece before it.
PASSES = {8: 0, 3: 8}
PIECE_STEPS = 11
LATENT_FRAMES = 8  # the frames of the video in one of the engine's own frames
CROSSFADE_SECONDS = 0.1  # the sound of two pieces is blended over this at each join

# The columns added to a table made before them, by name.
_STEP_ENDS = "step_ends TEXT NOT NULL DEFAULT '[]'"  # a JSON list of seconds
_STAGE = "stage TEXT NOT NULL DEFAULT 'waiting'"
_HELD = "held TEXT"  # one of `HOLDS` while the job is held; NULL when it is not
_DONE_LINE = "done_line TEXT"  # one of `SAID_DONE`, once the job is done
_SOURCE_IDS = "source_ids TEXT NOT NULL DEFAULT '[]'"
_SOURCE_HASHES = "source_hashes TEXT NOT NULL DEFAULT '[]'"
_REGION = "region TEXT"
_SOURCE_JOB_ID = "source_job_id TEXT"
_REMOVED_ID = "removed_id TEXT"  # keeps the lineage, never a readable attachment
_ADDED = {
    "step_ends": _STEP_ENDS,
    "stage": _STAGE,
    "held": _HELD,
    "done_line": _DONE_LINE,
    "source_ids": _SOURCE_IDS,
    "source_hashes": _SOURCE_HASHES,
    "region": _REGION,
    "source_job_id": _SOURCE_JOB_ID,
    "removed_id": _REMOVED_ID,
}

# The sentence the person reads for each way a job fails.
FAILED = "The picture could not be made."
NO_MEMORY = "There was not enough memory to make the picture."
TOO_LONG = "The picture took too long and was stopped."
RESTARTED = "Splash was restarted before the picture was finished."
EDIT_FAILED = "The edit failed. Your original is unchanged."
EDIT_NO_MEMORY = "There wasn't enough memory for this edit. Your original is unchanged."
EDIT_TOO_LONG = "The edit took too long and was stopped. Your original is unchanged."
EDIT_RESTARTED = (
    "Splash restarted before the edit finished. Your original is unchanged."
)
VIDEO_FAILED = "The video could not be made."
VIDEO_NO_PICTURE = "The picture couldn't be made, so the video didn't start."
VIDEO_NO_MEMORY = "There was not enough memory to make the video."
VIDEO_RESTARTED = "Splash was restarted before the video was finished."
VIDEO_NO_DISK = "There was not enough free disk space to make the video."
# What Splash says once a job has ended (`said`), by its kind: done, one of a few
# (`pick`, kept with the job as it is done), and failed with the job's own sentence after
# the colon.
SAID_DONE = {
    KIND: (
        "Your picture is ready.",
        "Here's your picture.",
        "Done. Here it is.",
        "Finished drawing. Take a look.",
    ),
    VIDEO: (
        "Your video is ready.",
        "Here's your video.",
        "Done. Here it is.",
        "Finished. Take a look.",
    ),
}
# What Splash says as it asks about a job's prompt, by its kind, when the model wrote no
# words of its own before its request (`engine`): one of a few (`pick`), and the card
# follows it.
SAID_PROMPT = {
    KIND: (
        "I wrote a prompt for your picture. Have a look before I draw it.",
        "Here's the prompt I'd draw from. Take a look first.",
        "I turned that into a prompt. Check it, and I'll start drawing.",
        "The prompt is ready. Have a look, then I'll draw it.",
    ),
    VIDEO: (
        "I wrote a prompt for your video. Have a look before I make it.",
        "Here's the prompt I'd make it from. Take a look first.",
        "I turned that into a prompt. Check it, and I'll start on the video.",
        "The prompt is ready. Have a look, then I'll make it.",
    ),
}
SAID_FAILED = {
    KIND: "I couldn't draw that picture: {error}",
    VIDEO: "I couldn't make that video: {error}",
}
# A video stops before its next piece when the disk has less free space than this: the Mac moves
# memory to the disk while a video is made, and a full disk freezes it (the PM, 9 December).
DISK_FLOOR_BYTES = 10 * 1000**3

# What an engine prints when the Mac had too little memory for it.
_OUT_OF_MEMORY = re.compile(
    r"out of memory|outofmemory|insufficient memory", re.IGNORECASE
)
# The video engine's lines that begin a stage, by how they start.
_PHASES = (
    (b"[Loading text encoder", "reading"),
    (b"[Encoding prompt", "reading"),
    (b"[Loading transformer", "drawing"),
    (b"[Loading decoders", "sound"),
    (b"[Decoding video", "sound"),
)
_PROGRESS = re.compile(rb"\| *(\d+)/(\d+) \[")
# How a cut or a joined video is written: near-lossless pictures, AAC sound.
_ENCODING = ("-c:v", "libx264", "-crf", "12", "-pix_fmt", "yuv420p", "-c:a", "aac")


@dataclass(frozen=True)
class Job:
    """One job, as its row holds it. `n` is its place in the order jobs were made;
    `step_ends` the seconds since it started at which each of its finished steps ended,
    in order; `seconds` how long it really worked, once it is ``done``; `attachment_id`
    its picture or video, once it is ``done``; `error` the sentence for the person,
    once it is ``failed``; `stage` what a video job is doing (one of `STAGES`); `held`
    why it may not start yet (one of `HOLDS`) while it is held, else None; `done_line`
    what Splash says of it once it is ``done`` (one of `SAID_DONE`, `said`)."""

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
    stage: str = "waiting"
    held: str | None = None
    done_line: str | None = None
    source_ids: tuple[str, ...] = ()
    source_hashes: tuple[str, ...] = ()
    region: attachments.Region | None = None
    source_job_id: str | None = None

    @property
    def is_edit(self) -> bool:
        return self.kind == KIND and bool(self.source_ids)


def edit_usable(engine: machine.Pictures | None) -> bool:
    """Whether reference-conditioned edits can run. Precise edits run locally
    without an editing checkpoint."""
    return editing.ready(editing.settings(engine))


def _failed(job: Job) -> str:
    if job.kind == VIDEO:
        return VIDEO_FAILED
    return EDIT_FAILED if job.source_ids else FAILED


def _edit_steps(
    engine: machine.Pictures | None,
    description: str,
    source_ids: Sequence[str],
    region: Sequence[float] | None,
) -> int:
    """One CPU step for an exact operation, otherwise the native model's schedule."""
    if not description.strip() or len(description) > 4000 or "\x00" in description:
        raise ValueError("Describe the edit in up to 4,000 characters.")
    if region is not None and not attachments.valid_region(region):
        raise ValueError("Select an area inside the picture.")
    if len(source_ids) == 1 and picture_ops.precise(description, region):
        return 1
    edit = editing.settings(engine)
    if edit is None or not editing.ready(edit):
        raise ValueError(editing.UNAVAILABLE)
    return edit.steps


def edit_ready(
    engine: machine.Pictures | None,
    description: str,
    source_ids: Sequence[str],
    region: Sequence[float] | None = None,
) -> str | None:
    """Tell the user before showing a card if the change cannot run locally."""
    try:
        _edit_steps(engine, description, source_ids, region)
    except ValueError as exc:
        return str(exc)
    return None


def source_hashes(
    thread_id: str, source_ids: Sequence[str], *, db_path: Path
) -> tuple[str, ...]:
    """Bind an approval to the bytes of these pictures of this chat, in order."""
    return editing.source_hashes(thread_id, source_ids, db_path=db_path)


def usable(engine: machine.Pictures) -> bool:
    """Whether the engine's command is an existing file this process may run, and its
    model folder holds the add-on of every quality."""
    return (
        engine.command.is_file()
        and os.access(engine.command, os.X_OK)
        and all(
            (engine.model / quality.addon).is_file()
            for quality in engine.qualities.values()
        )
    )


def video_usable(video: machine.Video) -> bool:
    """Whether the video engine's Python is an existing file this process may run, its
    model pack folder is there, and ffmpeg is found."""
    return (
        video.python.is_file()
        and os.access(video.python, os.X_OK)
        and video.model.is_dir()
        and shutil.which(FFMPEG) is not None
    )


@contextmanager
def _connect(path: Path) -> Iterator[sqlite3.Connection]:
    with volatile.connection(path) as db, db:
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
                {_STAGE},
                {_HELD},
                {_DONE_LINE},
                {_SOURCE_IDS},
                {_SOURCE_HASHES},
                {_REGION},
                {_SOURCE_JOB_ID},
                {_REMOVED_ID},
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
        for name, column in _ADDED.items():
            if not _has(db, name):  # a table made before jobs had the column
                db.execute("BEGIN IMMEDIATE")  # one connection adds the column
                if not _has(db, name):
                    db.execute(f"ALTER TABLE media_jobs ADD COLUMN {column}")
                db.commit()
        yield db


def _has(db: sqlite3.Connection, column: str) -> bool:
    found = db.execute(
        "SELECT 1 FROM pragma_table_info('media_jobs') WHERE name = ?", (column,)
    )
    return found.fetchone() is not None


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _job(row: sqlite3.Row) -> Job:
    values = {field.name: row[field.name] for field in fields(Job)}
    for name in ("step_ends", "source_ids", "source_hashes"):
        values[name] = tuple(json.loads(values[name]))
    if values["region"] is not None:
        values["region"] = tuple(json.loads(values["region"]))
    return Job(**values)


def _insert(
    db: sqlite3.Connection,
    thread_id: str,
    turn_id: str,
    description: str,
    size: str,
    steps: int,
    *,
    kind: str = KIND,
    source_ids: tuple[str, ...] = (),
    hashes: tuple[str, ...] = (),
    region: attachments.Region | None = None,
    source_job_id: str | None = None,
) -> Job:
    row = db.execute(
        "INSERT INTO media_jobs (id, thread_id, turn_id, kind, description, size, "
        "seed, state, steps, made_at, held, source_ids, source_hashes, region, "
        "source_job_id) VALUES (?, ?, ?, ?, ?, ?, ?, 'waiting', ?, ?, 'turn', "
        "?, ?, ?, ?) RETURNING *",
        (
            secrets.token_hex(16),
            thread_id,
            turn_id,
            kind,
            description,
            size,
            secrets.randbelow(2**31),
            steps,
            _now(),
            json.dumps(source_ids),
            json.dumps(hashes),
            None if region is None else json.dumps(region),
            source_job_id,
        ),
    ).fetchone()
    return _job(row)


def make(
    thread_id: str,
    turn_id: str,
    description: str,
    size: str,
    steps: int,
    *,
    db_path: Path,
    kind: str = KIND,
    source_ids: tuple[str, ...] = (),
    hashes: tuple[str, ...] = (),
    region: attachments.Region | None = None,
) -> tuple[Job, int]:
    """A new ``waiting`` job for a picture of `description` at `size`, drawn in
    `steps` steps (its quality's), asked for in the turn `turn_id` of the chat
    `thread_id`, with a random seed, held by that turn (``"turn"``) until the worker
    asks; and how many unfinished jobs are before it. A job of the `kind` `VIDEO` is a
    video of `description`, `size` its length in seconds."""
    with _connect(db_path) as db:
        db.execute("BEGIN IMMEDIATE")  # the count and the new row as one step
        ahead = db.execute(
            "SELECT COUNT(*) FROM media_jobs WHERE state IN (?, ?)", UNFINISHED
        ).fetchone()[0]
        job = _insert(
            db,
            thread_id,
            turn_id,
            description,
            size,
            steps,
            kind=kind,
            source_ids=source_ids,
            hashes=hashes,
            region=region,
        )
    return job, ahead


def get(job_id: str, *, db_path: Path) -> Job | None:
    """The job `job_id`, or None."""
    with _connect(db_path) as db:
        row = db.execute(
            "SELECT * FROM media_jobs WHERE id = ? AND removed_id IS NULL", (job_id,)
        ).fetchone()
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
            "FROM media_jobs AS job WHERE job.thread_id = ? "
            "AND job.removed_id IS NULL ORDER BY job.n",
            (*UNFINISHED, thread_id),
        ).fetchall()
    return [(_job(row), row["ahead"]) for row in rows]


@dataclass(frozen=True)
class Output:
    sources: list[str]
    version: str
    label: str
    duration_s: int | None


def outputs(
    *, db_path: Path, thread_id: str | None = None
) -> dict[tuple[str, str], Output]:
    """Number successful outputs in creation order, including removed ancestors.

    Only a single chat review needs short descriptions. Never include them in
    the overview or on the independent files a person has chosen to keep.
    """
    caption = "substr(description, 1, 90)" if thread_id is not None else "''"
    sql = (
        "SELECT thread_id, COALESCE(attachment_id,removed_id), source_ids, kind, size, "
        f"{caption} FROM media_jobs WHERE state = 'done'"
    )
    arguments = ()
    if thread_id is not None:
        sql += " AND thread_id = ?"
        arguments = (thread_id,)
    counts: dict[tuple[str, str], int] = {}
    result = {}
    with _connect(db_path) as db:
        for tid, key, refs, kind, size, description in db.execute(
            sql + " ORDER BY n", arguments
        ):
            if not key:
                continue
            sources = json.loads(refs)
            name = "Clip" if kind == VIDEO else "Edit" if sources else "Generated"
            number = counts[(tid, name)] = counts.get((tid, name), 0) + 1
            version = f"{name} {number}" if name == "Edit" or number > 1 else name
            label = " ".join(description.split())
            if len(label) > 60:
                label = label[:60].rsplit(" ", 1)[0] + "…"
            result[(tid, key)] = Output(
                sources,
                version,
                label,
                int(size) if kind == VIDEO and str(size).isdigit() else None,
            )
    return result


def _busy(db: sqlite3.Connection, thread_id: str) -> bool:
    return (
        db.execute(
            "SELECT 1 FROM media_jobs WHERE thread_id = ? AND state IN (?, ?) LIMIT 1",
            (thread_id, *UNFINISHED),
        ).fetchone()
        is not None
    )


def unfinished(thread_id: str, *, db_path: Path) -> bool:
    """True while any output or input of this chat could be in use."""
    with _connect(db_path) as db:
        return _busy(db, thread_id)


def remove_file(thread_id: str, attachment_id: str, *, db_path: Path) -> bool:
    """Detach one result or upload, leaving independent descendants alone.

    Called under the chat's hold. Keep a completed job with a NULL output in
    of_thread so a follow-up edit can never silently fall back to its input.
    The history page and model omit this removed result.
    """
    with _connect(db_path) as db:
        db.execute("BEGIN IMMEDIATE")
        if _busy(db, thread_id):
            return False
        db.execute(
            "UPDATE media_jobs SET removed_id = attachment_id, attachment_id = NULL "
            "WHERE thread_id = ? AND attachment_id = ? AND state = 'done'",
            (thread_id, attachment_id),
        )
        attachments.discard(thread_id, attachment_id, db_path=db_path)
    return True


def cancel(job_id: str, *, db_path: Path) -> Job | None:
    """Cancel the job `job_id` when it is ``waiting`` or ``working`` (the worker stops
    the engine of a working one); an ended job is left as it is. The job as it is
    afterwards, or None when there is none."""
    with _connect(db_path) as db:
        changed = db.execute(
            "UPDATE media_jobs SET state = 'cancelled', ended_at = ? "
            "WHERE id = ? AND state IN (?, ?)",
            (_now(), job_id, *UNFINISHED),
        )
        if changed.rowcount:
            db.execute(
                "UPDATE media_jobs SET state = 'cancelled', ended_at = ? "
                "WHERE source_job_id = ? AND state = 'waiting'",
                (_now(), job_id),
            )
    return get(job_id, db_path=db_path)


def forget(thread_id: str, *, db_path: Path) -> None:
    """Remove every job of the chat `thread_id`, as its chat is deleted: a waiting one
    is never taken, and the worker stops the engine of a working one."""
    with _connect(db_path) as db:
        db.execute("DELETE FROM media_jobs WHERE thread_id = ?", (thread_id,))


def fail_unfinished(*, db_path: Path) -> int:
    """At the app's start: every job an earlier run left ``waiting`` or ``working`` is
    ``failed`` with `RESTARTED` (`VIDEO_RESTARTED` for a video), and what the jobs left
    in their scratch folders is removed. How many were."""
    with _connect(db_path) as db:
        changed = db.execute(
            "UPDATE media_jobs SET state = 'failed', ended_at = ?, "
            "error = CASE WHEN kind = ? THEN ? WHEN source_ids != '[]' THEN ? "
            "ELSE ? END WHERE state IN (?, ?)",
            (_now(), VIDEO, VIDEO_RESTARTED, EDIT_RESTARTED, RESTARTED, *UNFINISHED),
        )
    shutil.rmtree(db_path.parent / SCRATCH, ignore_errors=True)
    return changed.rowcount


def attachment(job: Job) -> dict | None:
    """A done job's picture or video as a turn's files are read (``{"id", "kind",
    "media_type"}``); None for a job that is not done."""
    if job.state != "done" or job.attachment_id is None:
        return None
    if job.kind == VIDEO:
        return {"id": job.attachment_id, "kind": "video", "media_type": VIDEO_TYPE}
    return {"id": job.attachment_id, "kind": "image", "media_type": PICTURE_TYPE}


def page(job: Job, *, db_path: Path) -> dict:
    """The job as the page reads it (web/API.md, Job): how long it has worked
    (`elapsed_s`, from its start to its end or to now; null before it started), how
    many unfinished jobs are before it while it waits (`ahead`), why it may not start
    yet while it waits held (`held`), its picture once done and its sentence once
    failed, and what Splash says of it once it ended (`said`). A video job also carries
    its `stage`, its length in seconds (`length_s`), and the piece being made (`piece`,
    from 1) of its `pieces`."""
    ahead = _ahead(job, db_path) if job.state == "waiting" else 0
    shown = {
        "id": job.id,
        "kind": job.kind,
        "state": job.state,
        "step": job.step,
        "steps": job.steps,
        "elapsed_s": _elapsed(job),
        "ahead": ahead,
        "size": job.size,
        "description": job.description,
        "attachment": attachment(job),
        "error": job.error if job.state == "failed" else None,
        # only the job first in line is held: one behind it waits behind it
        "held": job.held if job.state == "waiting" and ahead == 0 else None,
        "said": said(job),
    }
    if job.source_ids:
        shown["source_ids"] = list(job.source_ids)
    if job.source_job_id is not None:
        shown["source_job_id"] = job.source_job_id
    if job.kind == VIDEO:
        pieces = job.steps // PIECE_STEPS
        shown |= {
            "stage": job.stage,
            "length_s": int(job.size),
            "piece": min(job.step // PIECE_STEPS + 1, pieces),
            "pieces": pieces,
        }
    return shown


def said(job: Job) -> str | None:
    """What Splash says of the job once it ended: its `done_line` when it is ``done``
    (the first of `SAID_DONE` for a job done before jobs kept one), `SAID_FAILED` with
    its sentence when it ``failed``; None for any other (a cancelled job was the
    person's own doing). The sentence goes on after the colon in lower case, except a
    name (Splash) it starts with."""
    if job.state == "done":
        return job.done_line or SAID_DONE[job.kind][0]
    if job.state == "failed":
        error = job.error or (VIDEO_FAILED if job.kind == VIDEO else FAILED)
        if not error.startswith("Splash"):
            error = error[:1].lower() + error[1:]
        if job.is_edit:
            return job.error or EDIT_FAILED
        return SAID_FAILED[job.kind].format(error=error)
    return None


def pick(lines: Sequence[str], last: str | None) -> str:
    """One of `lines` (one kind of what Splash says, `SAID_DONE` or `SAID_PROMPT`) at
    random, other than `last`, the one of them the chat was told last, so the same
    sentence does not come twice in a row."""
    return _choose([line for line in lines if line != last])


def _choose(lines: Sequence[str]) -> str:
    return random.choice(lines)


def _last_done_line(job: Job, db_path: Path) -> str | None:
    """What Splash said of the chat's job of the same kind done last before `job`."""
    with _connect(db_path) as db:
        row = db.execute(
            "SELECT * FROM media_jobs WHERE thread_id = ? AND kind = ? "
            "AND state = 'done' AND n < ? ORDER BY n DESC LIMIT 1",
            (job.thread_id, job.kind, job.n),
        ).fetchone()
    return None if row is None else said(_job(row))


def quality(job: Job, qualities: Mapping[str, machine.Quality]) -> str:
    """The quality among `qualities` the job is drawn at, which is its number of steps
    (a job of an earlier engine, with another number, reads as the default)."""
    return next(
        (name for name, each in qualities.items() if each.steps == job.steps),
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


def _first(db_path: Path) -> Job | None:
    """The oldest waiting job, the first in line; None when none waits."""
    with _connect(db_path) as db:
        row = db.execute(
            "SELECT * FROM media_jobs WHERE state = 'waiting' ORDER BY n LIMIT 1"
        ).fetchone()
    return None if row is None else _job(row)


def _hold(job_id: str, why: str | None, db_path: Path) -> None:
    """Write why the waiting job may not start yet (one of `HOLDS`), or None."""
    with _connect(db_path) as db:
        db.execute(
            "UPDATE media_jobs SET held = ? WHERE id = ? AND state = 'waiting' "
            "AND held IS NOT ?",
            (why, job_id, why),
        )


def _take(job_id: str, db_path: Path) -> Job | None:
    """The job `job_id` made ``working`` and no longer held, when it still waits; else
    None (it was cancelled, or went with its chat)."""
    with _connect(db_path) as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT * FROM media_jobs WHERE id = ? AND state = 'waiting'", (job_id,)
        ).fetchone()
        if row is None:
            return None
        if row["source_job_id"] is not None:
            parent = db.execute(
                "SELECT state, attachment_id FROM media_jobs WHERE id = ? "
                "AND thread_id = ? AND turn_id = ? AND kind = ? AND n < ?",
                (
                    row["source_job_id"],
                    row["thread_id"],
                    row["turn_id"],
                    KIND,
                    row["n"],
                ),
            ).fetchone()
            if parent and parent["state"] in UNFINISHED:
                return None
            if (
                not parent
                or parent["state"] != "done"
                or not parent["attachment_id"]
                or json.loads(row["source_ids"]) != [parent["attachment_id"]]
            ):
                db.execute(
                    "UPDATE media_jobs SET state = 'failed', ended_at = ?, error = ? "
                    "WHERE id = ?",
                    (_now(), editing.MISSING, job_id),
                )
                return None
        db.execute(
            "UPDATE media_jobs SET state = 'working', started_at = ?, held = NULL "
            "WHERE n = ?",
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
    with _connect(db_path) as db:
        changed = db.execute(
            "UPDATE media_jobs SET state = 'failed', error = ?, ended_at = ?, "
            "seconds = ? WHERE id = ? AND state = 'working'",
            (error, _now(), seconds, job_id),
        )
        if changed.rowcount:
            db.execute(
                "UPDATE media_jobs SET state = 'failed', error = ?, ended_at = ? "
                "WHERE source_job_id = ? AND state = 'waiting'",
                (VIDEO_NO_PICTURE, _now(), job_id),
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


def _piece_progress(output: Path) -> tuple[int, str]:
    """How far the video engine is with a piece, from the end of its output: the steps
    of the piece it has printed as done (both passes counted, at most `PIECE_STEPS`) and
    its stage (`STAGES`); ``reading`` before its first line, as it starts by reading
    the description. Its own estimates of the time left are not read."""
    try:
        with output.open("rb") as printed:
            printed.seek(0, os.SEEK_END)
            printed.seek(max(0, printed.tell() - PROGRESS_BYTES))
            tail = printed.read()
    except OSError:
        return 0, "reading"
    step, stage = 0, None
    for line in reversed(re.split(rb"[\r\n]", tail)):
        line = line.strip()
        found = _PROGRESS.search(line) if line.startswith(b"Denoising") else None
        if found and int(found[2]) in PASSES:
            done = PASSES[int(found[2])] + min(int(found[1]), int(found[2]))
            step = max(step, done)
            stage = stage or ("drawing" if int(found[2]) == 8 else "sharpening")
            break
        if stage is None:
            stage = next(
                (named for start, named in _PHASES if line.startswith(start)), None
            )
    if stage == "sound":
        step = PIECE_STEPS
    return step, stage or "reading"


def _first_frames(video: machine.Video) -> int:
    """The frames of a video's first piece: its seconds, and one."""
    return video.piece_seconds * video.fps + 1


def _carried_frames(video: machine.Video) -> int:
    """The frames of each next piece as the engine writes it: those it continues from,
    then its own seconds."""
    return video.carry_frames + video.piece_seconds * video.fps


def pieces(seconds: int, video: machine.Video) -> int:
    """The pieces a video of `seconds` is made of."""
    return -(-seconds // video.piece_seconds)


def _environment(folder: Path, *, renderer: bool = True) -> dict[str, str]:
    """Keep the engines' own temporary files inside the private job too.

    LTX uses tempfile for the soundtrack. A cancelled process can miss its
    own unlink, but the worker still removes this folder after the process exits.
    """
    env = os.environ.copy()
    if renderer:
        env.update(ENGINE_ENV)
    if volatile.current.get() is not None:
        scratch = str(folder.absolute())
        env.update(TMPDIR=scratch, TMP=scratch, TEMP=scratch)
        # ffmpeg honors this even when embedded in another tool.
        env.pop("FFREPORT", None)
    return env


def _ffmpeg(command: list[str], *, folder: Path) -> None:
    """Run ffmpeg; RuntimeError, with its last lines logged, when it fails."""
    done = subprocess.run(
        command,
        stdin=subprocess.DEVNULL,
        env=_environment(folder, renderer=False),
        capture_output=True,
        timeout=PIECE_LIMIT_SECONDS,
        check=False,
    )
    if done.returncode != 0:
        said = done.stderr.decode(errors="replace").splitlines()
        log.warning(
            "ffmpeg failed (exit %s):\n%s",
            done.returncode,
            "\n".join(said[-OUTPUT_LINES:]),
        )
        raise RuntimeError(f"ffmpeg failed (exit {done.returncode})")


def _cut(
    piece: Path, tail: Path, start: int, video: machine.Video, *, ffmpeg: str = FFMPEG
) -> None:
    """Write the frames of `piece` from the frame `start` on, with their sound, to
    `tail`: what the next piece continues from."""
    _ffmpeg(
        [
            ffmpeg,
            "-v",
            "error",
            "-y",
            "-i",
            str(piece),
            "-vf",
            f"select=gte(n\\,{start}),setpts=PTS-STARTPTS",
            "-af",
            f"atrim=start={start / video.fps:.6f},asetpts=PTS-STARTPTS",
            *_ENCODING,
            str(tail),
        ],
        folder=tail.parent,
    )


def join(
    made: Sequence[Path],
    joined: Path,
    seconds: int,
    video: machine.Video,
    *,
    ffmpeg: str = FFMPEG,
) -> None:
    """Join the pieces `made` into the video `joined`, exactly `seconds` long. The
    pictures are cut hard: the first piece whole, then each next piece's own frames
    (after those it continued from). Each next piece's sound starts with the sound of
    the frames it continued from, so its own is taken from `CROSSFADE_SECONDS` before
    the join and blended over that time with the sound before it: the whole is as
    long as the pieces' own pictures (a piece's sound shorter than its pictures is
    padded with silence, so the joins stay where the pictures join). RuntimeError when
    ffmpeg fails."""
    fps = video.fps
    first, after = _first_frames(video), _carried_frames(video)
    carry = video.carry_frames
    graph = [
        f"[0:v]trim=end_frame={first},setpts=PTS-STARTPTS[v0]",
        f"[0:a]apad,atrim=end={first / fps:.6f},asetpts=PTS-STARTPTS[a0]",
    ]
    for n in range(1, len(made)):
        start = carry / fps - CROSSFADE_SECONDS
        graph.append(
            f"[{n}:v]trim=start_frame={carry}:end_frame={after},"
            f"setpts=PTS-STARTPTS[v{n}]"
        )
        graph.append(
            f"[{n}:a]apad,atrim=start={start:.6f}:end={after / fps:.6f},"
            f"asetpts=PTS-STARTPTS[a{n}]"
        )
    pictures = "".join(f"[v{n}]" for n in range(len(made)))
    graph.append(
        f"{pictures}concat=n={len(made)}:v=1:a=0,"
        f"trim=end_frame={seconds * fps},setpts=PTS-STARTPTS[v]"
    )
    sound = "a0"
    for n in range(1, len(made)):
        graph.append(f"[{sound}][a{n}]acrossfade=d={CROSSFADE_SECONDS}[x{n}]")
        sound = f"x{n}"
    graph.append(f"[{sound}]atrim=end={seconds},asetpts=PTS-STARTPTS[a]")
    inputs = [part for piece in made for part in ("-i", str(piece))]
    _ffmpeg(
        [
            ffmpeg,
            "-v",
            "error",
            "-y",
            *inputs,
            "-filter_complex",
            ";".join(graph),
            "-map",
            "[v]",
            "-map",
            "[a]",
            *_ENCODING,
            str(joined),
        ],
        folder=joined.parent,
    )


def _tail(output: Path) -> str:
    """The last lines the engine printed."""
    try:
        lines = output.read_text(errors="replace").splitlines()
    except OSError:
        return ""
    return "\n".join(lines[-OUTPUT_LINES:])


class Worker:
    """The app's one worker: a thread that takes the waiting jobs in the order they
    were made and has the picture engine `engine` draw each picture, and the video
    engine `video` make each video, from `start` to `stop`; either engine may be None
    (not installed). `add` makes a picture job and `add_video` a video job, and each
    wakes it. ffmpeg is run as `ffmpeg`. A video is made inside `keeper`
    (`Keeper.making`), which puts the chat models and the voice away meanwhile, and a
    picture too when its engine says so (`machine.Pictures.put_away`); None: nothing is
    put away.

    The job first in line starts only once `hold` says nothing holds it (None); until
    then it stays ``waiting``, held for what `hold` names (one of `HOLDS`), and the
    worker asks again every `HOLD_SECONDS`. None: nothing holds a job. Once a job
    ended ``done`` or ``failed``, and what was put away for it is back, `on_end` is
    called with it, on the worker's thread."""

    def __init__(
        self,
        engine: machine.Pictures | None,
        video: machine.Video | None = None,
        *,
        db_path: Path,
        keeper: "Keeper | None" = None,
        hold: Callable[[Job], str | None] | None = None,
        on_end: Callable[[Job], None] | None = None,
    ) -> None:
        self.engine = engine
        self.video = video
        self.keeper = keeper
        self.hold = hold
        self.on_end = on_end
        self.ffmpeg = FFMPEG
        self.db_path = db_path
        self._wake = threading.Event()
        self._stopping = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(
            target=copy_context().run,
            args=(self._loop,),
            name="media-jobs",
            daemon=True,
        )
        self._thread.start()

    def wait_stopped(self) -> None:
        """Wait for the last renderer to relinquish private workspace files."""
        if self._thread is not None:
            self._thread.join()

    def stop(self) -> None:
        """Stop the worker: the engine of the job working is stopped, and that job is
        left ``working`` for the next start to fail (`fail_unfinished`)."""
        self._stopping.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(STOP_SECONDS)
            if self._thread.is_alive():
                log.warning("the media worker did not stop in time")

    def add(
        self,
        thread_id: str,
        turn_id: str,
        description: str,
        size: str,
        quality: str = DEFAULT_QUALITY,
    ) -> tuple[Job, int]:
        """`make` a job drawn in the steps of its `quality`, and wake the worker for
        it."""
        steps = self.engine.qualities[quality].steps
        made = make(thread_id, turn_id, description, size, steps, db_path=self.db_path)
        self._wake.set()
        return made

    def add_sequence(
        self,
        thread_id: str,
        turn_id: str,
        description: str,
        size: str,
        quality: str,
        motion: str,
        seconds: int,
    ) -> tuple[Job, Job]:
        """Reserve consecutive places for a new picture and its animation.
        Approval covers both jobs. Only the first job can provide the frame."""
        if (
            self.engine is None
            or size not in self.engine.sizes
            or quality not in self.engine.qualities
        ):
            raise ValueError("That picture setting is unavailable.")
        if self.video is None or seconds not in self.video.lengths:
            raise ValueError(f"no video of {seconds} seconds can be made")
        with _connect(self.db_path) as db:
            picture = _insert(
                db,
                thread_id,
                turn_id,
                description,
                size,
                self.engine.qualities[quality].steps,
            )
            video = _insert(
                db,
                thread_id,
                turn_id,
                motion,
                str(seconds),
                pieces(seconds, self.video) * PIECE_STEPS,
                kind=VIDEO,
                source_job_id=picture.id,
            )
        self._wake.set()
        return picture, video

    def _approved_hashes(
        self, thread_id: str, ids: tuple[str, ...], hashes: Sequence[str] | None
    ) -> tuple[str, ...]:
        expected = source_hashes(thread_id, ids, db_path=self.db_path) if ids else ()
        if hashes is not None and tuple(hashes) != expected:
            raise ValueError(editing.MISSING)
        return expected

    def add_edit(
        self,
        thread_id: str,
        turn_id: str,
        description: str,
        source_ids: Sequence[str],
        *,
        region: Sequence[float] | None = None,
        hashes: Sequence[str] | None = None,
    ) -> tuple[Job, int]:
        """Queue an edit after approval. Reject changed or cross-chat inputs before
        taking a place in line and check their bytes again at execution."""
        ids = tuple(source_ids)
        steps = _edit_steps(self.engine, description, ids, region)
        if not ids:
            raise ValueError(editing.MISSING)
        expected = self._approved_hashes(thread_id, ids, hashes)
        # MFLUX applies the pixel budget to each reference. Keep a set of
        # references within about the same working memory as one larger photo.
        size = "small" if len(ids) > 1 else "medium"
        made = make(
            thread_id,
            turn_id,
            description,
            size,
            steps,
            db_path=self.db_path,
            source_ids=ids,
            hashes=expected,
            region=None if region is None else tuple(region),
        )
        self._wake.set()
        return made

    def add_video(
        self,
        thread_id: str,
        turn_id: str,
        description: str,
        seconds: int,
        *,
        source_ids: Sequence[str] = (),
        hashes: Sequence[str] | None = None,
    ) -> tuple[Job, int]:
        """`make` a video job of `description`, `seconds` long (one of the engine's
        `lengths`), and wake the worker for it. ValueError for a length the engine
        does not offer, with no video engine or if a requested starting image
        cannot be used. A text-only video has no source."""
        if self.video is None or seconds not in self.video.lengths:
            raise ValueError(f"no video of {seconds} seconds can be made")
        ids = tuple(source_ids)
        if len(ids) > 1:
            raise ValueError("Choose one picture as the start of the video.")
        expected = self._approved_hashes(thread_id, ids, hashes)
        steps = pieces(seconds, self.video) * PIECE_STEPS
        made = make(
            thread_id,
            turn_id,
            description,
            str(seconds),
            steps,
            db_path=self.db_path,
            kind=VIDEO,
            source_ids=ids,
            hashes=expected,
        )
        self._wake.set()
        return made

    def _loop(self) -> None:
        while not self._stopping.is_set():
            first = _first(self.db_path)
            if first is None:
                self._wake.wait()
                self._wake.clear()
                continue
            why = None if self.hold is None else self.hold(first)
            _hold(first.id, why, self.db_path)
            if why is not None:
                self._wake.wait(HOLD_SECONDS)
                self._wake.clear()
                continue
            # Session workers have separate queues but share one GPU and keeper.
            if not _RENDER.acquire(timeout=HOLD_SECONDS):
                continue
            try:
                if not self._stopping.is_set():
                    self._process(first)
            finally:
                _RENDER.release()

    def _process(self, first: Job) -> None:
        job = _take(first.id, self.db_path)
        if job is None:
            return  # cancelled or gone meanwhile
        began = time.monotonic()
        folder = self.db_path.parent / SCRATCH / job.id
        try:
            folder.mkdir(mode=0o700, parents=True)
            if job.kind == VIDEO:
                self._kept(job, folder, began, self._film)
            elif job.source_ids:
                if job.steps == 1:
                    self._edit(job, folder, began)
                else:
                    self._kept(job, folder, began, self._edit)
            elif self.engine.put_away:
                self._kept(job, folder, began, self._draw)
            else:
                self._draw(job, folder, began)
        except Exception:
            log.exception("the %s job %s failed", job.kind, job.id)
            _fail(job.id, _failed(job), _since(began), self.db_path)
        finally:
            shutil.rmtree(folder, ignore_errors=True)
        self._ended(job.id)

    def _ended(self, job_id: str) -> None:
        """Hand the job, as it ended, to `on_end` when it ended ``done`` or ``failed``.
        A failure there is logged: the job stays as it ended."""
        job = get(job_id, db_path=self.db_path)
        if self.on_end is None or job is None or said(job) is None:
            return
        try:
            self.on_end(job)
        except Exception:
            log.exception("what Splash says of the job %s was not handed on", job_id)

    def _kept(
        self,
        job: Job,
        folder: Path,
        began: float,
        make: Callable[[Job, Path, float], None],
    ) -> None:
        """Make the job inside the keeper (`Keeper.making`): once everything is put
        away, `make` it; a job cancelled or deleted, or a worker stopping, before that
        makes nothing."""
        if self.keeper is None:
            make(job, folder, began)
            return

        def ended() -> bool:
            return _state(job.id, self.db_path) != "working"

        with self.keeper.making(
            job.id, job.thread_id, kind=job.kind, ended=ended, stopping=self._stopping
        ) as ready:
            if ready:
                make(job, folder, began)

    def _edit(self, job: Job, folder: Path, began: float) -> None:
        """Always use the bytes pinned to the approved job. MFLUX runs offline in
        the same cancellable process group as a new picture."""
        try:
            inputs = [
                editing.checked(job.thread_id, key, digest, self.db_path)
                for key, digest in zip(job.source_ids, job.source_hashes, strict=True)
            ]
        except ValueError:
            _fail(job.id, editing.MISSING, _since(began), self.db_path)
            return
        if job.steps == 1:
            try:
                data = picture_ops.apply(inputs[0], job.description, region=job.region)
            except ValueError as exc:
                _fail(job.id, str(exc), _since(began), self.db_path)
                return
            self._keep(job, data, _since(began))
            return
        edit = editing.settings(self.engine, verify=True)
        if edit is None or not editing.ready(edit):
            _fail(job.id, editing.UNAVAILABLE, _since(began), self.db_path)
            return
        resolution = max(32, round(self.engine.sizes[job.size] / 32) * 32)
        while True:
            if edit.steps != job.steps:
                # Only a rejected or missing adapter may change an approved
                # job's schedule. Keep the same job, seed and total deadline.
                if not (
                    self.engine.edit is None and job.steps == 8 and edit.steps == 40
                ):
                    _fail(job.id, editing.UNAVAILABLE, _since(began), self.db_path)
                    return
                if not _working(
                    job.id,
                    self.db_path,
                    "steps = ?, step = 0, step_ends = '[]'",
                    (edit.steps,),
                ):
                    return
                job = replace(job, steps=edit.steps, step=0, step_ends=())
                log.info("Using native 40-step editing for job %s", job.id)
            try:
                command = editing.prepare(
                    edit,
                    folder,
                    inputs,
                    job.region,
                    job.description,
                    job.seed,
                    resolution,
                )
            except ValueError:
                _fail(job.id, editing.INVALID, _since(began), self.db_path)
                return
            if self._stopping.is_set() or _state(job.id, self.db_path) != "working":
                return
            try:
                data = self._run_picture(
                    job, folder, began, command, turbo=edit.turbo_lora is not None
                )
                break
            except editing.TurboUnavailable:
                edit = editing.native(edit)
        if data is not None:
            result = editing.finish(inputs[0], data, job.region)
            self._keep(job, result, _since(began))

    def _prompt(self, job: Job, folder: Path) -> list[str]:
        """Keep private prompts out of the system's process list and PNG metadata."""
        if not isinstance(self.db_path, volatile.PrivatePath):
            return ["-p" if job.kind == VIDEO else "--prompt", job.description]
        prompt = folder / "prompt.txt"
        prompt.write_text(job.description, encoding="utf-8")
        args = ["--prompt-file", str(prompt)]
        if job.kind != VIDEO:
            args.append("--no-exif")
        return args

    def _draw(self, job: Job, folder: Path, began: float) -> None:
        """Have the engine draw the job's picture in `folder`, and end the job by how
        that went."""
        engine = self.engine
        side = str(engine.sizes[job.size])
        addon = {each.steps: each.addon for each in engine.qualities.values()}
        final = folder / "final.png"
        command = [
            str(engine.command),
            "--model",
            str(engine.model),
            "--base-model",
            engine.base_model,
            "--lora",
            str(engine.model / addon[job.steps]),
            "1.0",
            *engine.addon_flags,
            "--scheduler",
            engine.schedule,
            *engine.flags,
            *self._prompt(job, folder),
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
        data = self._run_picture(job, folder, began, command)
        if data is not None:
            self._keep(job, data, _since(began))

    def _run_picture(
        self,
        job: Job,
        folder: Path,
        began: float,
        command: list[str],
        *,
        turbo: bool = False,
    ) -> bytes | None:
        final = folder / "final.png"
        output = folder / "output.txt"
        with output.open("wb") as printed:
            process = subprocess.Popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=printed,
                stderr=subprocess.STDOUT,
                env=_environment(folder),
                start_new_session=True,
            )
            ended = self._watch(job, process, output, began)
        if ended != "exited":
            if ended == "time":
                _fail(
                    job.id,
                    EDIT_TOO_LONG if job.source_ids else TOO_LONG,
                    _since(began),
                    self.db_path,
                )
            return  # cancelled, gone with its chat, or the app is stopping
        if process.returncode == 0 and final.is_file():
            return final.read_bytes()
        if turbo and process.returncode == editing.TURBO_UNAVAILABLE:
            raise editing.TurboUnavailable
        said = _tail(output)
        log.warning(
            "the picture engine failed on job %s (exit %s):\n%s",
            job.id,
            process.returncode,
            "edit output withheld"
            if job.source_ids or isinstance(self.db_path, volatile.PrivatePath)
            else said,
        )
        if job.source_ids:
            error = EDIT_NO_MEMORY if _OUT_OF_MEMORY.search(said) else EDIT_FAILED
        else:
            error = NO_MEMORY if _OUT_OF_MEMORY.search(said) else FAILED
        _fail(job.id, error, _since(began), self.db_path)

    def _watch(
        self,
        job: Job,
        process: subprocess.Popen,
        output: Path,
        began: float,
        ends: list[float] | None = None,
    ) -> str:
        """Follow the engine until it exits ("exited"), the job is no longer working
        ("gone"), it reaches the time limit ("time") or the worker stops ("stopping");
        in all but the first the engine is stopped. The job's `step` follows the
        progress lines the engine prints in `output`, and its `step_ends` gain the
        seconds since `began` at which the step rose, one for each step it rose by: the
        steps finished between two looks end at the same moment. For a video the
        engine makes one piece, the time limit is the piece's, `ends` holds the steps
        of the pieces before it (and gains this one's), and the job's `stage` follows
        the engine's lines too."""
        filming = job.kind == VIDEO
        limit = PIECE_LIMIT_SECONDS if filming else TIME_LIMIT_SECONDS
        deadline = time.monotonic() + limit
        edit_deadline = began + EDIT_LIMIT_SECONDS
        if job.is_edit:
            deadline = min(edit_deadline, deadline)
        ends = [] if ends is None else ends
        first, shown = len(ends), None
        while True:
            if filming:
                within, stage = _piece_progress(output)
                seen = first + within
            else:
                seen, stage = _step(output, job.steps), None
            changed: dict[str, object] = {}
            if seen > len(ends):
                ends.extend([_since(began)] * (seen - len(ends)))
                changed |= {"step": seen, "step_ends": json.dumps(ends)}
                if job.is_edit:
                    # A native edit can have 40 steps instead of eight. Give it
                    # more time while it progresses, never while stalled.
                    deadline = min(edit_deadline, time.monotonic() + limit)
            if stage is not None and stage != shown:
                shown = changed["stage"] = stage
            if changed:
                _working(
                    job.id,
                    self.db_path,
                    ", ".join(f"{column} = ?" for column in changed),
                    tuple(changed.values()),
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

    def _film(self, job: Job, folder: Path, began: float) -> None:
        """Have the video engine make the job's video in `folder`, piece by piece, join
        the pieces, and end the job by how that went. A job no longer working before a
        piece starts ends there."""
        video = self.video
        if video is None:
            raise RuntimeError("no video engine is installed")
        engine = [str(video.python), str(VIDEO_CODE)]
        common = ["--distilled", "--low-ram", "--model", str(video.model)]
        common += self._prompt(job, folder)
        ends: list[float] = []
        made: list[Path] = []
        for n in range(job.steps // PIECE_STEPS):
            if shutil.disk_usage(folder).free < DISK_FLOOR_BYTES:
                _fail(job.id, VIDEO_NO_DISK, _since(began), self.db_path)
                return
            piece = folder / f"piece-{n + 1}.mp4"
            if n == 0:
                width, height = video.width, video.height
                anchor = []
                if job.source_job_id is not None or job.source_ids or job.source_hashes:
                    frame = folder / "first.png"
                    try:
                        [key], [digest] = job.source_ids, job.source_hashes
                        data = editing.checked(job.thread_id, key, digest, self.db_path)
                        width, height = editing.video_frame(data, frame, width, height)
                        del data
                    except (ValueError, OSError):
                        _fail(job.id, editing.MISSING, _since(began), self.db_path)
                        return
                    # LTX frame zero, full strength, pin the first latent and
                    # skip the optional lossy H.264 round trip on the still.
                    anchor = ["--image", str(frame), "0", "1.0", "replace", "0"]
                command = [
                    *engine,
                    "generate",
                    *common,
                    *anchor,
                    "-H",
                    str(height),
                    "-W",
                    str(width),
                    "-f",
                    str(_first_frames(video)),
                    "--frame-rate",
                    str(video.fps),
                ]
            else:
                tail = folder / f"tail-{n + 1}.mp4"
                written = _first_frames(video) if n == 1 else _carried_frames(video)
                start = written - video.carry_frames
                _cut(made[-1], tail, start, video, ffmpeg=self.ffmpeg)
                new = video.piece_seconds * video.fps // LATENT_FRAMES
                command = [
                    *engine,
                    "extend",
                    *common,
                    "-v",
                    str(tail),
                    "--extend-frames",
                    str(new),
                ]
            command += ["--seed", str(job.seed), "-o", str(piece)]
            if self._stopping.is_set() or _state(job.id, self.db_path) != "working":
                return  # cancelled, gone with its chat, or the app is stopping
            output = folder / f"output-{n + 1}.txt"
            with output.open("wb") as printed:
                process = subprocess.Popen(
                    command,
                    stdin=subprocess.DEVNULL,
                    stdout=printed,
                    stderr=subprocess.STDOUT,
                    env=_environment(folder),
                    start_new_session=True,
                )
                ended = self._watch(job, process, output, began, ends)
            if ended != "exited":
                if ended == "time":
                    _fail(job.id, VIDEO_FAILED, _since(began), self.db_path)
                return  # cancelled, gone with its chat, or the app is stopping
            if process.returncode != 0 or not piece.is_file():
                said = _tail(output)
                log.warning(
                    "the video engine failed on piece %s of job %s (exit %s):\n%s",
                    n + 1,
                    job.id,
                    process.returncode,
                    "image-to-video output withheld"
                    if job.source_ids or isinstance(self.db_path, volatile.PrivatePath)
                    else said,
                )
                error = VIDEO_NO_MEMORY if _OUT_OF_MEMORY.search(said) else VIDEO_FAILED
                _fail(job.id, error, _since(began), self.db_path)
                return
            made.append(piece)
            done = (n + 1) * PIECE_STEPS  # its last lines may have come as it exited
            if len(ends) < done:
                ends.extend([_since(began)] * (done - len(ends)))
                _working(
                    job.id,
                    self.db_path,
                    "step = ?, step_ends = ?",
                    (done, json.dumps(ends)),
                )
        _working(job.id, self.db_path, "stage = ?", ("joining",))
        joined = folder / "video.mp4"
        join(made, joined, int(job.size), video, ffmpeg=self.ffmpeg)
        self._keep(job, joined.read_bytes(), _since(began))

    def _keep(self, job: Job, data: bytes, seconds: float) -> None:
        """Save the picture or the video as a file of the job's chat and end the job
        ``done``. A job cancelled or gone by then keeps nothing."""
        if _state(job.id, self.db_path) != "working":
            return
        filming = job.kind == VIDEO
        failed = _failed(job)
        try:
            saved = attachments.save(job.thread_id, data, db_path=self.db_path)
        except ValueError:
            log.warning(
                "the %s engine wrote no %s for job %s", job.kind, job.kind, job.id
            )
            _fail(job.id, failed, seconds, self.db_path)
            return
        if saved["media_type"] != (VIDEO_TYPE if filming else PICTURE_TYPE):
            self._unsave(job, saved["id"])
            log.warning(
                "the %s engine wrote no %s for job %s",
                job.kind,
                "MP4" if filming else "PNG",
                job.id,
            )
            _fail(job.id, failed, seconds, self.db_path)
            return
        kept = False
        try:
            kept = self._attach(job, saved["id"], data, seconds)
        finally:
            if not kept:  # cancelled, deleted or the transaction rolled back
                self._unsave(job, saved["id"])

    def _attach(
        self, job: Job, attachment_id: str, data: bytes, seconds: float
    ) -> bool:
        line = (
            "Your edit is ready."
            if job.is_edit
            else pick(SAID_DONE[job.kind], _last_done_line(job, self.db_path))
        )
        # Make the picture and its animation input visible together. Never look up
        # the newest picture of a chat: it could belong to a different request.
        with _connect(self.db_path) as db:
            done = db.execute(
                "UPDATE media_jobs SET state = 'done', step = steps, attachment_id = ?, "
                "ended_at = ?, seconds = ?, done_line = ? "
                "WHERE id = ? AND state = 'working'",
                (attachment_id, _now(), seconds, line, job.id),
            )
            if done.rowcount and job.kind == KIND and not job.is_edit:
                db.execute(
                    "UPDATE media_jobs SET source_ids = ?, source_hashes = ? "
                    "WHERE source_job_id = ? AND thread_id = ? AND turn_id = ? "
                    "AND state = 'waiting' AND kind = ?",
                    (
                        json.dumps([attachment_id]),
                        json.dumps([hashlib.sha256(data).hexdigest()]),
                        job.id,
                        job.thread_id,
                        job.turn_id,
                        VIDEO,
                    ),
                )
        return done.rowcount == 1

    def _unsave(self, job: Job, attachment_id: str) -> None:
        """Remove the file `attachment_id` saved for the job and not kept. When the job
        is gone, its chat was deleted while the file was saved, and the chat's folder,
        which the save made again, goes too: a deleted chat keeps no file."""
        attachments.discard(job.thread_id, attachment_id, db_path=self.db_path)
        if _state(job.id, self.db_path) is None:
            attachments.remove(job.thread_id, db_path=self.db_path)


def _since(began: float) -> float:
    return round(time.monotonic() - began, 1)
