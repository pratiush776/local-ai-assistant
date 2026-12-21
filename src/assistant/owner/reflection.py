"""One explicitly requested review of one introduction.

The ordinary distiller also writes facts, references and People. Introductions
must never enter that pipeline. Instead the local model classifies eligible
passages across turns. Reviewed drafts keep source references into the chat. A person must separately approve each note in Knowledge.
"""

import logging
import threading
from collections.abc import Callable, Iterable
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

from assistant import clock, owner
from assistant.jobs import control
from assistant.today import daily
from assistant.today.live import desktop_name

from . import extract, portrait, reconcile, store

log = logging.getLogger(__name__)
KINDS = {"name", "project", "interest", "preference", "routine", "fact"}
_ATTEMPTS = 3
_BATCH = 10


def _now():
    return clock.local_now().replace(tzinfo=None, microsecond=0)


def _ensure(db):
    db.execute("""CREATE TABLE IF NOT EXISTS intro_review(
        thread_id TEXT PRIMARY KEY, through_id INTEGER NOT NULL,
        mode TEXT NOT NULL, state TEXT NOT NULL, due TEXT NOT NULL,
        attempts INTEGER NOT NULL DEFAULT 0, token TEXT NOT NULL)""")
    # A NULL category marks a passage already decided or explicitly omitted.
    db.execute("""CREATE TABLE IF NOT EXISTS intro_passages(
        id TEXT PRIMARY KEY, thread_id TEXT NOT NULL, entry_id INTEGER NOT NULL,
        start INTEGER NOT NULL, stop INTEGER NOT NULL, kind TEXT,
        UNIQUE(thread_id,entry_id,start,stop))""")


def erase(db, thread_id):
    reconcile.clear(db, thread_id)
    for table in (
        "intro_passages",
        "intro_review",
        "portrait_reviews",
        "portrait_sources",
    ):
        if store.exists(db, table):
            db.execute(f"DELETE FROM {table} WHERE thread_id=?", (thread_id,))


def exclude(db, thread_id, entry_id, start, stop):
    _ensure(db)
    reconcile.clear(db, thread_id, entry_id, start, stop)
    db.execute(
        """DELETE FROM intro_passages WHERE thread_id=? AND entry_id=?
        AND kind IS NOT NULL AND start<? AND stop>?""",
        (thread_id, entry_id, stop, start),
    )
    db.execute(
        """INSERT OR IGNORE INTO intro_passages VALUES (?,?,?,?,?,NULL)""",
        ("review-" + uuid4().hex, thread_id, entry_id, start, stop),
    )


def _job(db, thread_id):
    if not store.exists(db, "intro_review"):
        return None
    return db.execute(
        "SELECT * FROM intro_review WHERE thread_id=?", (thread_id,)
    ).fetchone()


def _notes(db, thread_id=None, ident=None):
    if not store.exists(db, "intro_passages"):
        return []
    result = list(reconcile.notes(db, thread_id, ident))
    for row in db.execute(
        """SELECT p.*,e.turn_id,e.created_at,
        substr(json_extract(e.payload,'$.text'),p.start+1,p.stop-p.start) AS excerpt
        FROM intro_passages p JOIN thread_entries e
        ON e.id=p.entry_id AND e.thread_id=p.thread_id AND e.kind='user'
        JOIN meeting_threads USING(thread_id)
        JOIN conversations USING(thread_id)
        JOIN intro_review j ON j.thread_id=p.thread_id AND j.state='ready'
        WHERE p.kind IS NOT NULL AND (? IS NULL OR p.thread_id=?)
        AND (? IS NULL OR p.id=?) ORDER BY e.id DESC,p.start""",
        (thread_id, thread_id, ident, ident),
    ):
        if not row["excerpt"] or owner._declined(db, row["thread_id"]):
            continue
        if row["kind"] == "name" and desktop_name(db):
            continue
        proposal = extract.Proposal(row["kind"], row["excerpt"], row["excerpt"])
        note = owner._proposal(
            proposal, row["thread_id"], row["turn_id"], row["created_at"]
        )
        result.append({**note, "id": row["id"]})
    return result


def suggestions(path: Path) -> list[dict]:
    if not owner._personal(path):
        return []
    with daily.connect(path) as db:
        return _notes(db)


def status(path: Path, thread_id: str) -> dict:
    if owner._personal(path):
        with daily.connect(path) as db:
            if row := _job(db, thread_id):
                return {
                    "mode": row["mode"],
                    "state": row["state"],
                    "count": len(_notes(db, thread_id)),
                    "deferred": row["mode"] == "now" and row["state"] == "queued",
                }
    return {"mode": None, "state": "none", "count": 0, "deferred": False}


def act(path, ident, body):
    action = body.get("action")
    if action not in {"dismiss", "save", "edit"}:
        raise ValueError("Choose save or dismiss.")
    with (
        daily.connect(path, write=True) if action == "dismiss" else store.write(path)
    ) as db:
        rows = _notes(db, ident=ident)
        if not rows or body["revision"] != rows[0]["revision"]:
            raise LookupError("Note changed.")
        if reconcile.act(db, ident, body):
            return
        if action != "dismiss":
            note = rows[0]
            note["id"] = "owner-" + uuid4().hex
            store.persist(db, note, owner._wording(note, body))
        db.execute("UPDATE intro_passages SET kind=NULL WHERE id=?", (ident,))


def _candidates(db, job):
    # Old per-turn automatic reviews have their own consent history. Never
    # replay them, including proposals already discarded in a prior session.
    thread = job["thread_id"]
    processed = set()
    if store.exists(db, "owner_processed"):
        processed = {
            r[0]
            for r in db.execute(
                "SELECT turn_id FROM owner_processed WHERE thread_id=?", (thread,)
            )
        }
    exclusions = {}
    for row in db.execute(
        """SELECT entry_id,start,stop FROM intro_passages
        WHERE thread_id=? AND kind IS NULL""",
        (thread,),
    ):
        exclusions.setdefault(row["entry_id"], []).append((row["start"], row["stop"]))
    known = {owner._key(note["text"]) for note in store.approved(db)}
    sources, direct = {}, []
    for row in db.execute(
        """SELECT id,turn_id,json_extract(payload,'$.text') AS body
        FROM thread_entries WHERE thread_id=? AND kind='user' AND id<=? ORDER BY id""",
        (thread, job["through_id"]),
    ):
        if not row["turn_id"] or not row["body"]:
            continue
        text = row["body"]
        commands, passages = extract.passages(text)
        commands = [cmd for cmd in commands if not extract.sensitive(cmd.text)]
        for passage in passages + [c.source for c in commands]:
            start = text.index(passage)
            stop = start + len(passage)
            if row["turn_id"] in processed or any(
                a < stop and b > start for a, b in exclusions.get(row["id"], ())
            ):
                # A repeated passage must stay excluded even if the other
                # occurrence happens earlier in the conversation.
                known.add(owner._key(passage))
            elif passage not in sources:
                sources[passage] = (row["id"], start)
        direct.extend(commands)
    sources = {p: s for p, s in sources.items() if owner._key(p) not in known}
    return sources, [c for c in direct if c.source in sources]


class Worker:
    """One desktop owns its workspace. Each attempt claims a fresh token."""

    def __init__(self, path: Path, allowed: Callable[[], bool] = lambda: True):
        self.path = path
        self.allowed = allowed
        self.closed = threading.Event()
        self._lock = threading.Lock()

    def _permitted(self):
        return (
            not self.closed.is_set()
            and owner._personal(self.path)
            and control.jobs_enabled()
            and self.allowed()
        )

    def close(self):
        self.closed.set()

    def recover(self):
        """On application startup, release interrupted claims for the next sweep."""
        if not owner._personal(self.path):
            return
        with daily.connect(self.path, write=True) as db:
            if store.exists(db, "intro_review"):
                db.execute(
                    """UPDATE intro_review SET state=CASE WHEN attempts>=?
                    THEN 'failed' ELSE 'queued' END WHERE state='running'""",
                    (_ATTEMPTS,),
                )

    def choose(
        self, thread_id: str, mode: str, *, excluded_turns: Iterable[str] = ()
    ) -> dict:
        if mode not in {"now", "overnight", "skip"}:
            raise ValueError("Choose now, overnight, or skip.")
        if not owner._personal(self.path) or self.closed.is_set():
            raise LookupError("Introduction unavailable.")
        now = _now()
        due = now
        if mode == "overnight":
            due = now.replace(hour=3, minute=0, second=0)
            if due <= now:
                due += timedelta(days=1)
        with daily.connect(self.path, write=True) as db:
            if (
                not store.exists(db, "meeting_threads")
                or not db.execute(
                    "SELECT 1 FROM meeting_threads JOIN conversations USING(thread_id) WHERE thread_id=?",
                    (thread_id,),
                ).fetchone()
            ):
                raise LookupError("Introduction unavailable.")
            if owner._declined(db, thread_id):
                if mode != "skip":
                    raise LookupError("Introduction unavailable.")
                erase(db, thread_id)
                return {
                    "mode": "skip",
                    "state": "skipped",
                    "count": 0,
                    "deferred": False,
                }
            old = _job(db, thread_id)
            # Finishing freezes consent. A later retry, even after "skip",
            # must never include subsequent conversation.
            through = (
                old["through_id"]
                if old
                else db.execute(
                    """SELECT COALESCE(MAX(id),0) FROM thread_entries
                    WHERE thread_id=? AND kind='user'""",
                    (thread_id,),
                ).fetchone()[0]
            )
            _ensure(db)
            for turn_id in set(excluded_turns):
                passage = store.source(db, thread_id, turn_id)
                if not passage:
                    raise LookupError("Introduction changed.")
                exclude(db, thread_id, passage["id"], 0, len(passage["text"]))
            changed = not old or old["mode"] != mode or old["state"] == "failed"
            if changed:
                reconcile.clear(db, thread_id)
                db.execute(
                    "DELETE FROM intro_passages WHERE thread_id=? AND kind IS NOT NULL",
                    (thread_id,),
                )
                db.execute(
                    """INSERT OR REPLACE INTO intro_review(
                    thread_id,through_id,mode,state,due,token) VALUES(?,?,?,?,?,?)""",
                    (
                        thread_id,
                        through,
                        mode,
                        "skipped" if mode == "skip" else "queued",
                        due.isoformat(),
                        uuid4().hex,
                    ),
                )
        result = status(self.path, thread_id)
        if (
            result["deferred"]
            and (changed or old["due"] <= now.isoformat())
            and self._permitted()
            and not self._lock.locked()
        ):
            threading.Thread(
                target=self.run, args=(thread_id,), name="intro-review", daemon=True
            ).start()
            result["deferred"] = False
        return result

    def run(self, thread_id=None):
        if not self._permitted() or not self._lock.acquire(blocking=False):
            return
        try:
            with daily.connect(self.path) as db:
                if (
                    not store.exists(db, "intro_review")
                    or not db.execute(
                        "SELECT 1 FROM intro_review WHERE state='queued' AND due<=? LIMIT 1",
                        (_now().isoformat(),),
                    ).fetchone()
                ):
                    return
            with daily.connect(self.path, write=True) as db:
                job = db.execute(
                    """UPDATE intro_review SET state='running', token=?,
                    attempts=attempts+1 WHERE thread_id=(SELECT thread_id FROM intro_review
                    WHERE state='queued' AND due<=? AND (? IS NULL OR thread_id=?)
                    ORDER BY due LIMIT 1) RETURNING *""",
                    (uuid4().hex, _now().isoformat(), thread_id, thread_id),
                ).fetchone()
            if job:
                self._process(job)
        finally:
            self._lock.release()

    def _active(self, db, job):
        return (
            not owner._declined(db, job["thread_id"])
            and db.execute(
                """SELECT 1 FROM intro_review
                JOIN meeting_threads USING(thread_id) JOIN conversations USING(thread_id)
                WHERE thread_id=? AND token=? AND state='running'""",
                (job["thread_id"], job["token"]),
            ).fetchone()
        )

    def _process(self, job):
        try:
            with daily.connect(self.path) as db:
                if not self._active(db, job):
                    return
                if reconcile.enabled(db, job["thread_id"]):
                    ctx = portrait.context(
                        db, job["thread_id"], job["through_id"], rebuild=True
                    )
                else:
                    ctx = None
                    sources, selected = _candidates(db, job)
            if ctx:
                reconcile.process(self, job, ctx)
                return
            explicit = {c.source for c in selected}
            texts = [text for text in sources if text not in explicit]
            for i in range(0, len(texts), _BATCH):
                with daily.connect(self.path) as db:
                    if not self._active(db, job):
                        return
                if not self._permitted():
                    raise InterruptedError
                selected.extend(extract.classify(texts[i : i + _BATCH]))
            if not self._permitted():
                raise InterruptedError
            with daily.connect(self.path, write=True) as db:
                if not self._active(db, job):
                    return
                sources, _ = _candidates(db, job)
                known = {owner._key(note["text"]) for note in store.approved(db)}
                for note in selected:
                    if (
                        note.source not in sources
                        or note.text not in note.source
                        or owner._key(note.text) in known
                        or note.kind == "name"
                        and desktop_name(db)
                    ):
                        continue
                    entry_id, start = sources[note.source]
                    start += note.source.index(note.text)
                    db.execute(
                        "INSERT INTO intro_passages VALUES (?,?,?,?,?,?)",
                        (
                            "review-" + uuid4().hex,
                            job["thread_id"],
                            entry_id,
                            start,
                            start + len(note.text),
                            note.kind,
                        ),
                    )
                    known.add(owner._key(note.text))
                db.execute(
                    "UPDATE intro_review SET state='ready' WHERE token=?",
                    (job["token"],),
                )
        except Exception:  # noqa: BLE001 - model failures must not log the passages
            log.warning("Could not complete the requested introductory review.")
            due = _now() + timedelta(minutes=job["attempts"] ** 2)
            with daily.connect(self.path, write=True) as db:
                db.execute(
                    "UPDATE intro_review SET state=?, due=? WHERE token=? AND state='running'",
                    (
                        "failed" if job["attempts"] >= _ATTEMPTS else "queued",
                        due.isoformat(),
                        job["token"],
                    ),
                )
