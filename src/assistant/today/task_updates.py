"""Explicit, reversible owner reports tied to approved local investigations.

Persist only the chosen text, time, scope digest and original evidence indices.
The original records remain read-only. All changes join the morning transaction.
"""

from . import decision_notes, demo_profiles, update_review
from .findings import Correction, fingerprint


def _install(db):
    if decision_notes._exists(db, "project_updates"):
        return
    db.execute("""CREATE TABLE project_updates(
        seq INTEGER PRIMARY KEY AUTOINCREMENT, task TEXT NOT NULL,
        proof TEXT NOT NULL, text TEXT NOT NULL, saved_at TEXT NOT NULL,
        review TEXT NOT NULL)""")
    # A temporary withdrawal expires the underlying review. Retire only that
    # task's undo stack so reapproval cannot bring back a withdrawn update.
    db.execute("""CREATE TRIGGER clear_report_review AFTER DELETE ON week_work
        WHEN OLD.kind='investigation' OR OLD.kind GLOB 'investigation:*'
        BEGIN DELETE FROM project_updates
            WHERE OLD.kind='investigation' OR OLD.kind='investigation:'||task; END""")
    db.execute("""CREATE TRIGGER clear_reports AFTER UPDATE OF context ON morning_demo
        BEGIN DELETE FROM project_updates; END""")
    db.execute("""CREATE TRIGGER clear_dismissed_report AFTER INSERT ON research_declined
        BEGIN DELETE FROM project_updates WHERE task=NEW.finding_id; END""")


def clear(db):
    return decision_notes._exists(db, "project_updates") and bool(
        db.execute("DELETE FROM project_updates").rowcount
    )


def _proof(db, scope):
    # Midnight changes the display version, not the work the person described.
    return fingerprint([demo_profiles.identity(db), scope.goal, scope.notes])


def retire(db, at):
    """A superseded or expired task no longer needs a retained undo history."""
    from .investigation import _scopes

    if not decision_notes._exists(db, "project_updates"):
        return
    live = {s.key: _proof(db, s) for s in _scopes(db, at, retain=True)}
    for key, proof in db.execute(
        "SELECT DISTINCT task,proof FROM project_updates"
    ).fetchall():
        if live.get(key) != proof:
            db.execute(
                "DELETE FROM project_updates WHERE task=? AND proof=?", (key, proof)
            )


def _latest(db, scope):
    if not decision_notes._exists(db, "project_updates"):
        return None
    row = db.execute(
        """SELECT seq,proof,text,saved_at,review FROM project_updates
        WHERE task=? ORDER BY seq DESC LIMIT 1""",
        (scope.key,),
    ).fetchone()
    return row if row and row[1] == _proof(db, scope) else None


def current(db, scope):
    from .investigation import LocalReview

    if not (row := _latest(db, scope)):
        return None
    seq, _, text, at, original = row
    try:
        item = LocalReview.model_validate_json(original).finding(scope)
    except (TypeError, ValueError):
        return None
    if not item:
        return None
    return item.model_copy(
        update={
            "correction": Correction(text=text, at=at),
            "record": "answer",
            "version": fingerprint([item.version, seq, at, text]),
            "summary": scope.goal["title"] + " · “" + text + "”",
        }
    )


def confirmed_pending(db, at, key):
    """Only a kept answer to this exact unresolved question unlocks an idea."""
    from .investigation import _scopes

    for scope in _scopes(db, at):
        if (
            scope.goal.get("linked_idea") != key
            or scope.goal.get("discovery_state") != "unclear"
        ):
            continue
        if not (item := current(db, scope)):
            return False
        question = item.model_copy(update={"record": "question"})
        return update_review.progress_reply(question, item.correction.text) == "pending"
    return False


def paused(db, at, key):
    from .investigation import _scopes

    if not decision_notes._exists(db, "project_updates"):
        return False
    return not confirmed_pending(db, at, key) and any(
        scope.goal.get("linked_idea") == key and current(db, scope)
        for scope in _scopes(db, at)
    )


def change(db, at, item, text):
    """None requests undo. Only called after the exact version has been resolved."""
    from .investigation import _scope

    scope = _scope(db, at, item.id)
    if not scope or not item.record:
        return False
    previous = _latest(db, scope)
    if text is None:
        if not previous or not item.correction:
            return False
        db.execute("DELETE FROM project_updates WHERE seq=?", (previous[0],))
        if not _latest(db, scope):
            # Restore the checked original even if preparation was skipped today.
            scope.save(db, previous[4])
        return True
    if previous:
        original = previous[4]
    else:
        original = scope.cached(db)
        if not original:
            return False
        _install(db)
        db.execute("DELETE FROM project_updates WHERE task=?", (scope.key,))
    db.execute(
        "INSERT INTO project_updates(task,proof,text,saved_at,review) VALUES(?,?,?,?,?)",
        (scope.key, _proof(db, scope), text, at.isoformat(), original),
    )
    db.execute(
        """DELETE FROM project_updates WHERE task=? AND seq NOT IN
        (SELECT seq FROM project_updates WHERE task=? ORDER BY seq DESC LIMIT 10)""",
        (scope.key, scope.key),
    )
    return True
