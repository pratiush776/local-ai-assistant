"""Compare dated observations from the explicitly opted-in Knowledge trial.

The model only judges relevance. Each read reconstructs scores from the current
approved memories. No source text or inferred preference goes in the checkpoint.
"""

import json
import sqlite3
from contextlib import closing
from datetime import datetime, time, timedelta
from fractions import Fraction
from pathlib import Path

from . import compare_notes, decision_notes
from .findings import Comparison, Finding, Observation, Source, fingerprint

FIXTURE = Path(__file__).with_name("mira_decision.json")


def enabled(db: sqlite3.Connection) -> bool:
    return (
        db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='decision_checks'"
        ).fetchone()
        is not None
    )


def seed(path: Path, at: datetime) -> None:
    spec = json.loads(FIXTURE.read_text())
    decision_notes.seed(path, spec.pop("notes"))
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        if enabled(db):
            return
        db.execute("""CREATE TABLE decision_checks (
            note_id TEXT PRIMARY KEY, proof TEXT NOT NULL, selected INTEGER NOT NULL
        )""")
        db.execute(
            "INSERT INTO week_sources VALUES ('comparison',?,1)", (json.dumps(spec),)
        )
        for action in ("UPDATE", "DELETE"):
            db.execute(f"""CREATE TRIGGER clear_decision_{action} AFTER {action} ON decision_notes
                BEGIN DELETE FROM decision_checks WHERE note_id=OLD.id; END""")
            db.execute(f"""CREATE TRIGGER clear_question_{action} AFTER {action} ON week_sources
                WHEN OLD.kind='comparison' BEGIN DELETE FROM decision_checks; END""")
        decision_notes.sync(db, at)


def _snapshot(db, at: datetime):
    row = db.execute(
        "SELECT material FROM week_sources WHERE kind='comparison' AND allowed=1"
    ).fetchone()
    if not row:
        return None
    spec = json.loads(row[0])
    if (
        at >= datetime.fromisoformat(spec["until"])
        or db.execute(
            "SELECT 1 FROM research_declined WHERE finding_id=?", (spec["id"],)
        ).fetchone()
    ):
        return None
    notes = []
    seen = set()
    for note in decision_notes.read(db, at):
        key = " ".join(note["text"].casefold().split()).rstrip(".!")
        if key not in seen:
            seen.add(key)
            notes.append(note)
    return spec, notes


def _cached(db, spec: dict, note: dict) -> bool | None:
    row = db.execute(
        "SELECT selected FROM decision_checks WHERE note_id=? AND proof=?",
        (note["id"], fingerprint([spec, note])),
    ).fetchone()
    return bool(row[0]) if row else None


def prepare(path: Path, at: datetime, *, model: str | None = None) -> None:
    """Check only changed entries. Never hold the database while waiting on the model."""
    with closing(sqlite3.connect(path)) as db:
        with db:
            db.execute("BEGIN")
            if not enabled(db) or not (snapshot := _snapshot(db, at)):
                return
            spec, notes = snapshot
            pending = [n for n in notes if _cached(db, spec, n) is None]
        for note in pending:
            if _snapshot(db, at) != snapshot:
                return
            selected = compare_notes.select(
                spec["question"],
                spec["options"],
                spec["metric"],
                [{"id": note["id"], "text": note["text"]}],
                model=model,
            )
            if selected is None:
                # Leave this entry pending. Incomplete coverage cannot select a winner.
                return
            with db:
                db.execute("BEGIN IMMEDIATE")
                if _snapshot(db, at) != snapshot:
                    return
                if _cached(db, spec, note) is not None:
                    continue
                db.execute(
                    """INSERT OR REPLACE INTO decision_checks VALUES(?,?,?)""",
                    (note["id"], fingerprint([spec, note]), int(bool(selected))),
                )


def _delay(value: str):
    """Only equate fixed units, never a calendar month with a number of days."""
    amount, unit = value.casefold().split()
    scale = {"second": 1, "minute": 60, "hour": 3600, "day": 86400, "week": 604800}
    unit = unit.removesuffix("s")
    return (
        (int(amount) * scale[unit], "seconds") if unit in scale else (int(amount), unit)
    )


def _rate(row: Observation):
    return Fraction(row.score, row.total)


def _conclusion(spec: dict, rows: list[Observation]) -> tuple[str, str, str]:
    left, right = spec["options"]
    target = spec["condition"]
    pairs = [
        [r for r in rows if r.comparable and r.option == opt] for opt in (left, right)
    ]
    if not all(pairs):
        missing = [
            opt.lower()
            for opt, matches in zip((left, right), pairs, strict=True)
            if not matches
        ]
        summary = f"I’m missing a {spec['metric']} score for {' and '.join(missing)} after {target}."
        delays = {_delay(r.condition) for r in rows}
        if len(delays) > 1 and len({r.option for r in rows}) == 2:
            summary = f"{left} and {right.lower()} were tested after different delays. The scores don’t tell us which works better."
            why = f"I couldn’t verify a result for {' and '.join(missing)} after {target}."
            why += " The time before testing could explain the difference."
        else:
            why = "We need a score for each method at the same delay to compare them."
        return "gap", summary, why
    a, b = pairs
    if min(map(_rate, a)) > max(map(_rate, b)) or min(map(_rate, b)) > max(
        map(_rate, a)
    ):
        top, bottom = (a, b) if min(map(_rate, a)) > max(map(_rate, b)) else (b, a)
        if len(top) == len(bottom) == 1:
            first, second = top[0], bottom[0]
            summary = f"After {target}, {first.option.lower()} scored {first.score}/{first.total} and {second.option.lower()} {second.score}/{second.total}. That’s only one test each."
        else:
            summary = f"{top[0].option} scored higher in these {target} results."
        return (
            "limited",
            summary,
            "The delay matches. The material or difficulty could still explain the gap, so this is too little evidence to choose a method.",
        )
    if len({_rate(row) for row in a + b}) == 1:
        return (
            "tied",
            f"The two methods tied after {target}.",
            "Equal scores so far don’t establish that the methods work equally well.",
        )
    return (
        "mixed",
        f"The {spec['metric']} results after {target} are mixed. Neither method has a consistent lead.",
        "The scores overlap even at the same delay. Differences between attempts could matter as much as the method.",
    )


def _steps(spec: dict) -> list[str]:
    a, b = spec["options"]
    return [
        f"Use {spec['materials']}. Try {a.lower()} for one and {b.lower()} for the other, with {spec['effort']}.",
        f"After {spec['condition']}, {spec['test']}. Record both scores.",
        "Repeat with fresh material and swap the order before drawing a conclusion.",
    ]


def project(db, at: datetime, *, opening: time) -> tuple[Finding | None, bool]:
    if not (snapshot := _snapshot(db, at)):
        return None, False
    spec, notes = snapshot
    rows, sources = [], []
    previous = datetime.combine(at.date() - timedelta(days=1), opening)
    carried = at.date().isoformat() > spec["start"]
    for note in notes:
        approved = _cached(db, spec, note)
        if approved is None:
            return None, True
        if not approved:
            continue
        facts = compare_notes.observation(note["text"], spec["options"], spec["metric"])
        if not facts:
            return None, True
        carried = carried and datetime.fromisoformat(note["available"]) <= previous
        rows.append(
            Observation(
                **facts,
                comparable=_delay(facts["condition"]) == _delay(spec["condition"]),
            )
        )
        sources.append(
            Source(
                title=note["space"], text=note["text"], published=note["available"][:10]
            )
        )
    if not rows:
        return None, False
    return assemble(
        spec,
        at,
        rows,
        sources,
        carried,
        fingerprint([spec, notes, [s.model_dump() for s in sources]]),
    ), False


def assemble(
    spec: dict,
    at: datetime,
    rows: list[Observation],
    sources: list[Source],
    carried: bool,
    version: str,
    *,
    motivation: Source | None = None,
) -> Finding:
    """Render both requested and discovered comparisons from verified measurements."""
    state, summary, explanation = _conclusion(spec, rows)
    detail = Comparison(
        question=spec["question"],
        motivation=motivation,
        as_of=at.date().isoformat(),
        condition=spec["condition"],
        state=state,
        rows=rows,
        explanation=explanation,
        steps=_steps(spec)
        if motivation is None
        else [
            f"Try {spec['options'][0].lower()} and {spec['options'][1].lower()} on two tasks of similar difficulty. Give each the same amount of time.",
            f"After {spec['condition']}, measure {spec['metric']} the same way for both. Keep both scores.",
            "Repeat with fresh material and swap the order before drawing a conclusion.",
        ],
    )
    return Finding(
        id=spec["id"],
        kind="comparison",
        version=version,
        summary=summary,
        expires_at=spec["until"],
        sources=sources,
        comparison=detail,
        carried=carried,
    )
