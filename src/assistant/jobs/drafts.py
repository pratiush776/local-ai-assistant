"""The old-drafts sweep: a daily background job that asks the user, once, whether a
draft they have left untouched can be deleted.

A draft the user never comes back to should not pile up forever. Two weeks after its
last change, this job offers to delete it — once. The user's yes deletes it; a no keeps
it for good; either way it is never asked about again. Nothing is deleted without the
user's decision.

No model call: the job reads the drafts itself and proposes a delete for each old one,
all in ONE Inbox thread, paused on the first. Each decision moves it to the next
(`engine.resolve_approval` resumes to the next proposed delete).

"Asked about once" is durable: a draft is marked `asked` on its own row when this sweep
proposes its deletion, so the user's "keep" holds for good even after the Inbox thread
is cleaned up. Editing a draft clears the mark (`update_draft`), so a draft the user
reworks and then abandons for another two weeks can be asked about afresh.
"""

import logging
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

from .. import clock
from ..agent import engine
from ..conversations import store
from ..storage import APP_DB_PATH

log = logging.getLogger(__name__)

OLD_DRAFTS_JOB_ID = "old-drafts"
AGE_DAYS = 14

# Fixed text: no stranger's words reach the model. The drafts are the user's own,
# read inside the turn's own `list_drafts` and `delete_draft` steps.
OLD_DRAFTS_TEXT = (
    "Some email drafts have gone two weeks without a change. They are listed right "
    "after this message, and deleting each is proposed for the user's decision. After "
    "the decisions, say in one short sentence what happened."
)


def old_drafts(path: Path, *, now: datetime | None = None) -> list[sqlite3.Row]:
    """The drafts older than AGE_DAYS by their last change and never asked about
    (`asked = 0`), oldest first."""
    cutoff = (now or clock.now()) - timedelta(days=AGE_DAYS)
    with closing(sqlite3.connect(path)) as db:
        db.row_factory = sqlite3.Row
        try:
            rows = db.execute(
                "SELECT id,recipient,subject,changed FROM drafts "
                "WHERE asked = 0 AND send_attempt IS NULL ORDER BY changed ASC, id ASC"
            ).fetchall()
        except sqlite3.OperationalError:
            return []  # no drafts table yet (fresh DB)
    old = []
    for r in rows:
        try:
            changed = datetime.fromisoformat(str(r["changed"]))
        except (TypeError, ValueError):
            continue  # an unreadable timestamp is left alone, not deleted
        if changed < cutoff:
            old.append(r)
    return old


def run_old_drafts(
    *, path: Path = APP_DB_PATH, now: datetime | None = None
) -> str | None:
    """Open one Inbox thread offering to delete every old, un-asked draft, oldest
    first, paused on the first. Returns the thread id, or None when there are none.

    No model call: `list_drafts` then one `delete_draft` per old draft are the turn's
    preset first step. The turn pauses on the first delete; `resolve_approval` resumes
    to the next after each decision."""
    old = old_drafts(path, now=now)
    if not old:
        log.info("old-drafts sweep: nothing old to ask about")
        return None
    # Mark each draft asked on its own row, so the "keep" the user may give holds for
    # good even once this thread is cleaned up, and the sweep never proposes it twice.
    with closing(sqlite3.connect(path)) as db, db:
        db.executemany(
            "UPDATE drafts SET asked = 1 WHERE id = ? AND send_attempt IS NULL",
            [(r["id"],) for r in old],
        )
    thread_id = store.create_thread(
        title=f"Old drafts: {len(old)}", job_id=OLD_DRAFTS_JOB_ID, db_path=path
    )
    requests = [{"name": "list_drafts", "arguments": {}}]
    requests += [
        {"name": "delete_draft", "arguments": {"draft_id": r["id"]}} for r in old
    ]
    for _ in engine.run_turn(
        thread_id,
        OLD_DRAFTS_TEXT,
        surface=f"job:{OLD_DRAFTS_JOB_ID}",
        # The job's tools are its own list and delete: naming them as the turn's scope
        # keeps them on the menu when `resolve_approval` resumes to the next delete (the
        # turn's scope is read from the record, not from the resuming caller).
        settings=engine.Settings(
            tools=("list_drafts", "delete_draft"), lane="background"
        ),
        requests=requests,
        db_path=path,
    ):
        pass
    log.info(
        "old-drafts sweep: asked about %d draft(s) in thread %s", len(old), thread_id
    )
    return thread_id
