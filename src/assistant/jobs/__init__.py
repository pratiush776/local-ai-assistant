"""Public API for the assistant's background jobs package (Unit 9)."""

from .control import jobs_enabled, set_jobs_enabled
from .deliveries import Delivery, deliver, list_deliveries
from .pending import (
    PendingAction,
    claim_pending,
    get_pending,
    list_orphaned,
    list_pending,
    queue_pending,
    recover_pending_actions,
    resolve_pending,
)
from .runner import Job, run_job
from .suggest import Proposal, propose_reminder, scan_inbox

__all__ = [
    "Delivery",
    "Job",
    "PendingAction",
    "Proposal",
    "claim_pending",
    "deliver",
    "get_pending",
    "jobs_enabled",
    "list_deliveries",
    "list_orphaned",
    "list_pending",
    "propose_reminder",
    "queue_pending",
    "recover_pending_actions",
    "resolve_pending",
    "run_job",
    "scan_inbox",
    "set_jobs_enabled",
]
