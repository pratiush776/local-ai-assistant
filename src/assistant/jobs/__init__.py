"""Public API for the assistant's background jobs package (Unit 9)."""

from .control import jobs_enabled, set_jobs_enabled
from .runner import Job, run_job
from .suggest import Proposal, propose_reminder, scan_inbox

__all__ = [
    "Job",
    "Proposal",
    "jobs_enabled",
    "propose_reminder",
    "run_job",
    "scan_inbox",
    "set_jobs_enabled",
]
