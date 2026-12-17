"""The one local day shared by Today and conversations.

The SQLite write lock spans reading commitments, checking the preview and
publishing a revision. A repeated request can read the current result, never
apply the same transition again. Only the latest accepted plan guides chat.
"""

import hashlib
import sqlite3
import time
from contextlib import closing
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

from pydantic import ValidationError

from assistant import clock
from assistant.tools import store

from . import demo_profiles, goals, placement, preparation
from .contract import Change, Day, Problem, Proposal, Record

if TYPE_CHECKING:
    from .morning import ChangeMorning


class Conflict(Problem):
    """The client needs a fresh view before it can proceed."""


class Unavailable(Problem):
    """The saved state could not be checked."""


class _State(Record):
    revision: int = 0
    accepted: Proposal | None = None
    proposal: Proposal | None = None
    # Never save old plan text in an audit log. A clear leaves a version
    # marker to protect against a write from a tab that predates the clear.
    last_id: str = ""
    last_digest: str = ""
    linked: bool = False
    hide_seed: bool = False


def _ensure(db: sqlite3.Connection) -> None:
    db.execute(
        "CREATE TABLE IF NOT EXISTS today_plans(day TEXT PRIMARY KEY, state TEXT NOT NULL)"
    )
    goals.ensure(db)


def _state(db: sqlite3.Connection, day: date) -> _State | None:
    if not db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='today_plans'"
    ).fetchone():
        return None
    return _load(db, day)


def _load(db: sqlite3.Connection, day: date) -> _State:
    row = db.execute(
        "SELECT state FROM today_plans WHERE day=?", (day.isoformat(),)
    ).fetchone()
    return _State.model_validate_json(row[0]) if row else _State()


def _save(db: sqlite3.Connection, day: date, state: _State) -> None:
    db.execute(
        "INSERT INTO today_plans(day,state) VALUES(?,?) ON CONFLICT(day) DO UPDATE SET state=excluded.state",
        (day.isoformat(), state.model_dump_json()),
    )


def _bind(key: str) -> str:
    # Calendar clocks are local. Recheck a preview after a zone change.
    return hashlib.sha256(repr((time.tzname, time.timezone, key)).encode()).hexdigest()


def _view(
    db: sqlite3.Connection, day: date, now: datetime, state: _State | None
) -> Day:
    current = now.strftime("%H:%M")
    if state is None:
        return Day(
            date=day.isoformat(), today=now.date().isoformat(), now=current, revision=0
        )
    saved, preview = state.accepted, state.proposal

    def stale(plan: Proposal | None) -> bool:
        if plan is None:
            return False
        try:
            return plan.source_key != _bind(preparation.source_key(db, day, plan))
        except Problem:
            # Still let the person see or discard a plan when a source is down.
            return True

    late = bool(
        preview
        and day == now.date()
        and any(b.kind == "work" and b.start < current for b in preview.blocks)
    )
    return Day(
        date=day.isoformat(),
        today=now.date().isoformat(),
        now=current,
        revision=state.revision,
        accepted=saved,
        proposal=preview,
        accepted_stale=stale(saved),
        proposal_stale=late or stale(preview),
        review=goals.read(db, day) if saved else None,
        seed=goals.seed(db, day) if not (saved or preview or state.hide_seed) else None,
    )


def plan_for(db: sqlite3.Connection, now: datetime) -> Day:
    """Use the caller's clock and calendar snapshot, even before the first plan."""
    return _view(db, now.date(), now, _state(db, now.date()))


def _refresh_seed(db: sqlite3.Connection, day: date) -> None:
    """A corrected report invalidates a dependent preview, never an accepted day."""
    target = day + timedelta(days=1)
    state = _load(db, target)
    if state.accepted or (state.proposal and not state.linked):
        return
    _save(db, target, _State(revision=state.revision + 1))


def _change(
    db: sqlite3.Connection, day: date, now: datetime, state: _State, command: Change
) -> _State:
    digest = hashlib.sha256(command.model_dump_json().encode()).hexdigest()
    if command.action_id == state.last_id:
        if state.last_digest == digest:
            return state
        raise Conflict(
            "This action was already used. Refresh the day before trying again."
        )
    if command.revision != state.revision:
        raise Conflict(
            "This day has changed. Review the latest version before trying again."
        )
    current = _view(db, day, now, state)
    action = command.action
    today = day == now.date()
    saved, preview = state.accepted, state.proposal
    linked = state.linked
    hide_seed = state.hide_seed
    if action in ("prepare", "recover"):
        intent = command.intent
        if action == "recover":
            if not saved or not today:
                raise Problem("Choose an accepted plan for today first.")
            if current.review and current.review.status in ("done", "partial"):
                raise Problem(
                    "You’ve already reported progress. Edit the plan to choose what remains."
                )
            intent = saved.intent
        assert intent is not None
        raw = preparation.compose(
            db, day, intent, now=(now.hour * 60 + now.minute if today else 0)
        )
        # Track the person's choice, including through edits to the wording.
        # A fresh plan may happen to have exactly the same goal.
        if command.from_seed and not current.seed:
            raise Conflict(
                "That suggestion changed. Check the latest day before using it."
            )
        linked = command.from_seed or (linked and preview is not None)
        preview = raw.model_copy(update={"source_key": _bind(raw.source_key)})
    elif action == "accept":
        if not preview or current.proposal_stale:
            raise Conflict(
                "The time or your commitments changed. Preview the plan again before accepting."
            )
        saved, preview, linked = preview, None, False
        if current.review:
            goals.clear(db, day)
            _refresh_seed(db, day)
    elif action == "dismiss":
        if not preview:
            raise Conflict("This preview is no longer available.")
        preview, linked, hide_seed = None, False, True
    elif action == "clear":
        if current.review:
            goals.clear(db, day)
            _refresh_seed(db, day)
        saved, preview, linked, hide_seed = None, None, False, True
    else:
        if not today or not saved:
            raise Problem("Check in on an accepted plan for today.")
        if preview:
            raise Problem("Accept or dismiss the preview before checking in.")
        assert command.review is not None
        goals.save(db, day, saved.intent, command.review)
        if current.review != command.review:
            _refresh_seed(db, day)
    return _State(
        revision=state.revision + 1,
        last_id=command.action_id,
        last_digest=digest,
        accepted=saved,
        proposal=preview,
        linked=linked,
        hide_seed=hide_seed,
    )


def access(
    path: Path,
    *,
    offset: int = 0,
    change: Change | None = None,
    existing_only: bool = False,
    suggest: bool = False,
    overview: bool = False,
    edit: "ChangeMorning | None" = None,
    sample_clock: bool = False,
) -> Day | None:
    """Read one consistent snapshot or compare and change it atomically.

    Existing-only reads let chats without saved plans use ordinary routing.
    """
    if offset not in (0, 1):
        raise Problem("Choose today or tomorrow.")
    if existing_only and not path.is_file():
        return None
    try:
        if (
            change
            and change.action in ("prepare", "recover")
            and path.resolve() == Path(store.DB_PATH).resolve()
        ):
            store.ensure_ready()
        with closing(sqlite3.connect(path, timeout=5)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA secure_delete=ON")
            db.execute("BEGIN IMMEDIATE" if change or edit else "BEGIN")
            # Standalone plan questions pass only the bound profile path.
            # Use the stepped clock solely for a verified fictional profile.
            if sample_clock or (
                existing_only
                and db.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='morning_demo'"
                ).fetchone()
                and demo_profiles.identity(db)
            ):
                from .morning import sample_now

                now = sample_now(db)
            else:
                now = clock.local_now()
            day = now.date() + timedelta(days=offset)
            if change:
                if change.date not in (
                    now.date().isoformat(),
                    (now.date() + timedelta(days=1)).isoformat(),
                ):
                    raise Conflict("The day changed. Open today or tomorrow again.")
                day = date.fromisoformat(change.date)
                _ensure(db)
                state = _load(db, day)
                updated = _change(db, day, now, state, change)
                if updated is not state:
                    _save(db, day, updated)
                state = updated
            else:
                state = _state(db, day)
                if existing_only and state is None:
                    return None
            view = _view(db, day, now, state)
            if edit:
                from .live import change_schedule

                change_schedule(db, view, edit)
                # Calendar changes may have made a plan stale.
                view = _view(db, day, now, state)
            if overview and day == now.date():
                from .live import overview_for

                return overview_for(db, view)
            if (
                suggest
                and not offset
                and view.accepted
                and (not view.review or view.review.status not in ("partial", "done"))
            ):
                # Read-only what-if. Never replace a pending or accepted plan.
                suggestion = preparation.compose(
                    db, day, view.accepted.intent, now=now.hour * 60 + now.minute
                )
                return view.model_copy(update={"suggestion": suggestion})
            return view
    except placement.Conflict as exc:
        raise Conflict(str(exc)) from exc
    except (sqlite3.Error, OSError, ValidationError) as exc:
        raise Unavailable(
            "I couldn’t verify your saved day. Please try again."
        ) from exc
