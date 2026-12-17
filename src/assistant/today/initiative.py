"""Look for a useful question in explicitly shared fictional conversations and notes.

The same scoped inputs must still exist at publication and at every read. A
checkpoint stores the selected phrases and source ids, never a model answer.
"""

import json
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path

from . import compare_notes, decision, decision_notes, inquiry
from .findings import Finding, Observation, Source, fingerprint

FIXTURE = Path(__file__).with_name("mira_initiative.json")


def enabled(db: sqlite3.Connection) -> bool:
    return (
        db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='initiative_work'"
        ).fetchone()
        is not None
    )


def seed(path: Path, at: datetime) -> None:
    scenario = json.loads(FIXTURE.read_text())
    decision_notes.seed(path, scenario.pop("notes"))
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        if enabled(db):
            return
        db.execute(
            "CREATE TABLE initiative_work (id TEXT PRIMARY KEY, proof TEXT, result TEXT, checked TEXT)"
        )
        db.execute(
            "CREATE TABLE initiative_answers (id TEXT PRIMARY KEY, scope TEXT, method TEXT, score INTEGER, total INTEGER, recorded TEXT)"
        )
        db.execute(
            "INSERT INTO week_sources VALUES('initiative',?,1)", (json.dumps(scenario),)
        )
        # A later restoration of the old wording cannot restore a revoked grant.
        for action in ("UPDATE", "DELETE"):
            db.execute(f"""CREATE TRIGGER withdraw_initiative_{action} AFTER {action} ON week_sources
                WHEN OLD.kind='initiative' BEGIN DELETE FROM initiative_work; DELETE FROM initiative_answers; END""")
            db.execute(f"""CREATE TRIGGER retire_initiative_{action} AFTER {action} ON decision_notes
                WHEN OLD.memory_id IS NOT NULL AND OLD.approved=1 BEGIN
                DELETE FROM initiative_answers WHERE id IN (
                    SELECT w.id FROM initiative_work w, json_each(w.result,'$.ids') r WHERE r.value=OLD.id
                );
                DELETE FROM initiative_work WHERE EXISTS (
                    SELECT 1 FROM json_each(initiative_work.result,'$.ids') WHERE value=OLD.id
                );
                END""")
        decision_notes.sync(db, at)


def _snapshot(db, at):
    row = db.execute(
        "SELECT material FROM week_sources WHERE kind='initiative' AND allowed=1"
    ).fetchone()
    if not row:
        return {}, []
    grant = json.loads(row[0])
    if at >= datetime.fromisoformat(grant["until"]):
        return {}, []
    refused = {r[0] for r in db.execute("SELECT finding_id FROM research_declined")}
    messages = {
        "lead-" + m["id"]: {**m, "until": grant["until"]}
        for m in grant["messages"]
        if m["approved"] is True
        and m["declined"] is False
        and m["available"] <= at.isoformat()
        and "lead-" + m["id"] not in refused
    }
    notes = decision_notes.read(db, at) if messages else []
    return messages, notes


def _question(lead):
    a, b = lead["options"]
    return f"Which helps more with {lead['metric']} after {lead['condition']}, {a.lower()} or {b.lower()}?"


def _check(message, notes, model):
    proposals = inquiry.discover([message], notes, model=model)
    if not proposals:
        return proposals
    lead = proposals[0]
    matches = compare_notes.select(
        _question(lead),
        lead["options"],
        lead["metric"],
        [{"id": n["id"], "text": n["text"]} for n in notes],
        model=model,
    )
    if matches is None:
        return None
    if {m["option"] for m in matches} != set(lead["options"]):
        return []
    return {**lead, "ids": [m["id"] for m in matches]}


def _cached(db, key, message, notes):
    return db.execute(
        "SELECT result,checked FROM initiative_work WHERE id=? AND proof=?",
        (key, fingerprint([message, notes])),
    ).fetchone()


def prepare(path: Path, at: datetime, *, model: str | None = None) -> None:
    with closing(sqlite3.connect(path)) as db:
        with db:
            db.execute("BEGIN")
            if not enabled(db):
                return
            revision = db.execute(
                "SELECT revision FROM morning_demo WHERE id=1"
            ).fetchone()[0]
            messages, notes = _snapshot(db, at)
            pending = [k for k, m in messages.items() if not _cached(db, k, m, notes)]
        for key in pending:
            if _snapshot(db, at) != (messages, notes):
                return
            message = messages[key]
            result = _check(message, notes, model)
            if result is None:
                continue
            with db:
                db.execute("BEGIN IMMEDIATE")
                if (
                    db.execute(
                        "SELECT revision FROM morning_demo WHERE id=1"
                    ).fetchone()[0]
                    != revision
                ):
                    return
                if _snapshot(db, at) != (messages, notes):
                    return
                if _cached(db, key, message, notes):
                    continue
                # Irrelevant additions should not turn an old finding into news.
                previous = db.execute(
                    "SELECT result,checked FROM initiative_work WHERE id=?", (key,)
                ).fetchone()
                encoded = json.dumps(result, sort_keys=True)
                checked = (
                    previous[1]
                    if previous and previous[0] == encoded
                    else at.date().isoformat()
                )
                db.execute(
                    "INSERT OR REPLACE INTO initiative_work VALUES(?,?,?,?)",
                    (key, fingerprint([message, notes]), encoded, checked),
                )


def _scope(key, motivation, options, condition):
    return fingerprint([key, motivation.model_dump(), sorted(options), condition])


def record(db, item: Finding, at: str, score: tuple[int, int] | None):
    """Only a direct reply to the current, single missing measurement."""
    detail = item.comparison
    if not (
        detail
        and detail.motivation
        and item.initiative
        and item.initiative.question
        and item.initiative.surface == "brief"
        and detail.state == "gap"
    ):
        return False
    options = {r.option for r in detail.rows}
    absent = options - {r.option for r in detail.rows if r.comparable}
    if len(absent) != 1:
        return False
    scope = _scope(item.id, detail.motivation, options, detail.condition)
    db.execute(
        "INSERT OR REPLACE INTO initiative_answers VALUES(?,?,?,?,?,?)",
        (item.id, scope, absent.pop(), *(score or (None, None)), at),
    )
    return True


def _finding(db, key, at, message, notes, result, checked):
    options = result["options"]
    condition = result["condition"]
    rows, sources = [], []
    for n in notes:
        if n["id"] not in result["ids"]:
            continue
        data = compare_notes.observation(n["text"], options, result["metric"])
        if not data:
            return None
        rows.append(
            Observation(
                **data,
                comparable=decision._delay(data["condition"])
                == decision._delay(condition),
            )
        )
        sources.append(
            Source(title=n["space"], text=n["text"], published=n["available"][:10])
        )
    if {r.option for r in rows} != set(options):
        return None
    motivation = Source(
        title="From your conversation",
        text=message["text"],
        published=message["available"][:10],
    )
    scope = _scope(key, motivation, options, condition)
    reply = db.execute(
        "SELECT method,score,total,recorded FROM initiative_answers WHERE id=? AND scope=? AND recorded<=?",
        (key, scope, at.isoformat()),
    ).fetchone()
    skipped = False
    if reply:
        option, score, total, recorded = reply
        if score is None:
            skipped = not any(r.option == option and r.comparable for r in rows)
        elif not any(
            r.option == option and r.comparable and (r.score, r.total) == (score, total)
            for r in rows
        ):
            rows.append(
                Observation(
                    option=option,
                    condition=condition,
                    score=score,
                    total=total,
                    comparable=True,
                )
            )
            sources.append(
                Source(
                    title="Your reply",
                    text=f"{option} after {condition} — {score}/{total}.",
                    published=recorded[:10],
                )
            )
    spec = {
        **result,
        "question": _question(result),
        "id": key,
        "until": message["until"],
    }
    version = fingerprint([spec, message, [s.model_dump() for s in sources], skipped])
    return decision.assemble(
        spec,
        at,
        rows,
        sources,
        checked < at.date().isoformat() or skipped,
        version,
        motivation=motivation,
    )


def project(db, at: datetime):
    """Consume only completed, still authorized work. Reads never start a model."""
    messages, notes = _snapshot(db, at)
    found = []
    partial = False
    for key, message in messages.items():
        cached = _cached(db, key, message, notes)
        if not cached:
            partial = True
            continue
        result = json.loads(cached[0])
        if result and (
            item := _finding(db, key, at, message, notes, result, cached[1])
        ):
            found.append(item)
    return found, partial
