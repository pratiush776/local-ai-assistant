"""Headless job runner. A job is a message, a first step and a budget, run as one turn
of the turn loop (`agent/engine.py`) in a thread of its own.

The schedule lives in the scheduler (`scheduler.py`); what a job does is here. A run is
a conversation like any other: its thread is in the conversation index with the job's
id (`job_id`), so the Inbox lists it and Chats does not, it is never turned into
long-term memory, and it can be opened and replied to.

A job's reads are made by the job itself, as the turn's first step (`requests`), so an
answer is never written without them; the model may call only the tools `tools` names
(none by default). A write in the first step pauses the turn for the user's approval,
which the Inbox gives (`inbox.decide`).
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from ..agent import engine
from ..conversations import store
from ..events import Event
from ..models import gateway
from ..storage import APP_DB_PATH
from ..trace.recorder import record_turn, write_trace
from .notify import notify

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Job:
    id: str  # stable slug, "morning-brief"
    title: str  # the thread's title, shown in the Inbox
    prompt: str  # the turn's message
    requests: Callable[[], list[dict]] | None = None  # the first step, made at run time
    tools: tuple[str, ...] | None = ()  # what the MODEL may call; () = nothing
    notify: bool = False  # desktop notification when the run ends with an answer
    max_steps: int = 6
    max_seconds: int = 180


def run_job(job: Job, *, db_path: Path = APP_DB_PATH) -> str:
    """Run one job headless, as a turn in a new thread of its own, on the background
    lane; return the thread id.

    The turn is read to its very end: its answer, or its pause on a write waiting for
    approval. Its trace is written. With `job.notify`, a turn that ended
    normally (the loop ends a turn normally only with an answer) fires one desktop
    notification: the job's title and the answer's first line of content
    (`notify.preview`).

    A turn whose model call gave the model to a person's call (it ends with
    ``stopped: "preempted"``) is undone as if it had not started: its thread is
    deleted, no trace is written, nothing is notified, and the gateway's `Preempted`
    is raised. The job runs again at its next time."""
    thread_id = store.create_thread(title=job.title, job_id=job.id, db_path=db_path)
    settings = engine.Settings(
        tools=job.tools,
        lane="background",
        max_steps=job.max_steps,
        turn_seconds=job.max_seconds,
    )
    events: list[Event] = list(
        engine.run_turn(
            thread_id,
            job.prompt,
            surface=f"job:{job.id}",
            settings=settings,
            requests=job.requests() if job.requests else (),
            db_path=db_path,
        )
    )
    done = next((e for e in events if e.kind == "done"), None)
    if done is not None and done.data.get("stopped") == "preempted":
        # a cutoff after the run's last message: the thread goes whatever its age
        later = (datetime.now(UTC) + timedelta(minutes=1)).isoformat()
        if not store.delete_job_thread(thread_id, cutoff=later, db_path=db_path):
            log.warning(
                "the pre-empted run of %s left its thread %s", job.id, thread_id
            )
        raise gateway.Preempted("agent_step")
    write_trace(record_turn(job.prompt, events, thread_id=thread_id))
    if job.notify and done is not None and not done.data.get("stopped"):
        notify(job.title, done.text)
    return thread_id
