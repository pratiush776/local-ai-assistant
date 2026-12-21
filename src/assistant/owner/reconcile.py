"""Review the outstanding parts of a guided conversation at the requested time.

One pending proposal per change. Persist source coordinates, not copies of
the transcript. Consent is frozen at finish, checked after model work and
checked once more when a proposal is accepted.
"""

import json
from uuid import uuid4

from assistant import owner
from assistant.today import daily

from . import portrait, store


def enabled(db, thread):
    return (
        store.exists(db, "portrait_reviews")
        and db.execute(
            "SELECT 1 FROM portrait_reviews WHERE thread_id=?", (thread,)
        ).fetchone()
    )


def _ensure(db):
    db.execute("""CREATE TABLE IF NOT EXISTS portrait_pending(
        id TEXT PRIMARY KEY,thread_id TEXT,kind TEXT,wording TEXT,parts TEXT,prior TEXT,revision INTEGER)""")
    db.execute("""CREATE TRIGGER IF NOT EXISTS portrait_clear AFTER DELETE ON owner_notes BEGIN
        DELETE FROM portrait_pending WHERE prior=OLD.id; END""")
    db.execute("""CREATE TRIGGER IF NOT EXISTS portrait_invalidate AFTER UPDATE OF revision ON owner_notes BEGIN
        DELETE FROM portrait_pending WHERE prior=OLD.id; END""")


def clear(db, thread, entry=None, start=None, stop=None):
    if not store.exists(db, "portrait_pending"):
        return
    if entry is None:
        db.execute("DELETE FROM portrait_pending WHERE thread_id=?", (thread,))
        return
    for key, parts in list(
        db.execute("SELECT id,parts FROM portrait_pending WHERE thread_id=?", (thread,))
    ):
        if any(e == entry and a < stop and b > start for e, a, b in json.loads(parts)):
            db.execute("DELETE FROM portrait_pending WHERE id=?", (key,))


def _independent(ideas):
    """Never present two decisions which will invalidate one another."""
    groups = []
    for kind, text, parts, area in ideas:
        overlapping = [item for item in groups if set(item[2]) & set(parts)]
        if overlapping:
            previous = [p for item in overlapping for p in item[2]]
            joined = list(dict.fromkeys(previous + parts))
            combined = " ".join([item[1] for item in overlapping] + [text])
            if len(combined) > 240 or sum(bool(p.saved) for p in joined) > 1:
                continue
            for item in overlapping:
                groups.remove(item)
            kind = kind if all(item[0] == kind for item in overlapping) else "fact"
            groups.append((kind, combined, joined, area))
        else:
            groups.append((kind, text, parts, area))
    return groups


def process(worker, job, ctx):
    if not worker._permitted():
        raise InterruptedError
    ideas = (
        portrait.build(ctx, background=True)[0]
        if any(s.entry for s in ctx.sources)
        else []
    )
    if not worker._permitted():
        raise InterruptedError
    with daily.connect(worker.path, write=True) as db:
        if not worker._active(db, job):
            return
        if ctx != portrait.context(db, ctx.thread, ctx.revision, rebuild=True):
            raise InterruptedError
        _ensure(db)
        known = {owner._key(note[2]) for note in ctx.current}
        revised = set()
        for kind, text, parts, _ in _independent(ideas):
            previous = next((p.saved for p in parts if p.saved), None)
            if owner._key(text) in known or previous in revised:
                continue
            refs = [(s.entry, s.start, s.end) for s in parts if s.entry]
            if not refs:
                continue
            revision = next((n[1] for n in ctx.current if n[0] == previous), None)
            if previous:
                revised.add(previous)
            db.execute(
                "INSERT INTO portrait_pending VALUES(?,?,?,?,?,?,?)",
                (
                    "review-" + uuid4().hex,
                    ctx.thread,
                    kind,
                    text,
                    json.dumps(refs),
                    previous,
                    revision,
                ),
            )
            known.add(owner._key(text))
        db.execute(
            "UPDATE intro_review SET state='ready' WHERE token=?", (job["token"],)
        )


def _rows(db, thread=None, ident=None):
    if not store.exists(db, "portrait_pending"):
        return
    contexts = {}
    for row in db.execute(
        """SELECT p.*,j.through_id FROM portrait_pending p JOIN intro_review j USING(thread_id)
        WHERE j.state='ready' AND (? IS NULL OR p.thread_id=?) AND (? IS NULL OR p.id=?)""",
        (thread, thread, ident, ident),
    ):
        key = row["thread_id"]
        if key not in contexts:
            try:
                contexts[key] = portrait.context(
                    db, key, row["through_id"], rebuild=True
                )
            except LookupError:
                continue
        ctx = contexts[key]
        if row["prior"] and not any(
            n[0] == row["prior"] and n[1] == row["revision"] for n in ctx.current
        ):
            continue
        refs = json.loads(row["parts"])
        parts = [
            s
            for s in ctx.sources
            if (s.saved and s.saved == row["prior"])
            or (s.entry and [s.entry, s.start, s.end] in refs)
        ]
        if len(parts) != len(refs) + bool(row["prior"]):
            continue
        if owner._key(row["wording"]) in {owner._key(n[2]) for n in ctx.current}:
            continue
        yield row, ctx, parts


def notes(db, thread, ident):
    from .extract import Proposal

    for row, ctx, parts in _rows(db, thread, ident):
        ref = next(s for s in parts if s.entry)
        stamp = store.source(db, ctx.thread, ref.turn)["created_at"]
        item = owner._proposal(
            Proposal(row["kind"], row["wording"], ref.text), ctx.thread, ref.turn, stamp
        )
        yield {
            **item,
            "id": row["id"],
            "evidence": [s.text for s in parts],
            "previous": next((s.text for s in parts if s.saved), None),
        }


def act(db, ident, body):
    from . import proposals, reflection

    found = next(_rows(db, ident=ident), None)
    if not found:
        return False
    row, ctx, parts = found
    if body["action"] == "dismiss":
        for part in parts:
            if part.entry:
                reflection.exclude(db, ctx.thread, part.entry, part.start, part.end)
    else:
        plan = proposals.Plan(
            ctx, {ident: (row["kind"], row["wording"], parts, "")}, {}, True, 0
        )
        proposals.Reviews._commit(
            db, plan, {ident: body.get("text", row["wording"])}, {}, 1, 0
        )
    return True
