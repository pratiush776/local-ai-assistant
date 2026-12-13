"""Run jobs in-process on a schedule.

APScheduler's BackgroundScheduler, living inside the app process: one source of truth
for the database and the traces. The scheduler owns the *when*; `run_job` owns the
*what*.
"""

import logging

from apscheduler.schedulers.background import BackgroundScheduler

from ..models import gateway
from .control import jobs_enabled
from .runner import Job, run_job

log = logging.getLogger(__name__)


def build_scheduler() -> BackgroundScheduler:
    """A scheduler that runs jobs on background threads in this process."""
    return BackgroundScheduler()


def schedule_job(
    scheduler: BackgroundScheduler,
    job: Job,
    trigger: str = "cron",
    *,
    schedule_id: str | None = None,
    **trigger_args,
) -> None:
    """Register `job` to fire on `trigger`, under the scheduler id `schedule_id` (the
    job's own id by default). Registering the same id again replaces it, so a one-off
    run passes an id of its own and leaves the job's regular schedule in place.

    schedule_job(s, brief, "cron", hour=6)                       -> every day at 06:00
    schedule_job(s, brief, "date", schedule_id="brief-now", run_date=when) -> once
    """
    scheduler.add_job(
        _run_safely,
        trigger,
        args=[job],
        id=schedule_id or job.id,
        replace_existing=True,
        **trigger_args,
    )


def _run_safely(job: Job) -> None:
    """Run one job, catching failures so a bad job logs instead of killing the
    scheduler thread. The kill switch is checked here, so a paused system's jobs
    stay registered but do nothing. A run that gave the model to a person's call
    (`gateway.Preempted`) is undone (`run_job`) and is no failure: the job runs at its
    next time."""
    if not jobs_enabled():
        log.info("job %s skipped — background jobs are paused (kill switch)", job.id)
        return
    try:
        thread_id = run_job(job)
        log.info("job %s ran in thread %s", job.id, thread_id)
    except gateway.Preempted:
        log.info("job %s gave the model to a person; it runs at its next time", job.id)
    except Exception:
        log.exception("job %s failed", job.id)
