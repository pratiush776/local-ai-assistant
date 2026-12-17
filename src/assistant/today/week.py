"""Small resumable investigations for the isolated, stepped week.

Inputs are reviewed fictional grants. A cached result contains selected spans
or a notice ID. All visible content is rebuilt from its current sources.
"""

import json
import sqlite3
from contextlib import closing
from datetime import date, datetime, time, timedelta
from pathlib import Path

from . import (
    continuity,
    decision,
    demo_calendar,
    demo_profiles,
    initiative,
    investigate,
    investigation,
    judgment,
    mira,
    practical,
    public_study,
    research,
)
from .findings import Finding, ScheduleChange, Source, fingerprint

FIRST = date(2026, 12, 16)
OPENING = time(8, 48)
LAST = FIRST + timedelta(days=6)
MISSED = date(2026, 12, 19)
FIXTURE = Path(__file__).with_name("mira_week.json")


def enabled(db: sqlite3.Connection) -> bool:
    return bool(
        db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='week_sources'"
        ).fetchone()
    )


def seed(path: Path, *, deeper: bool = False) -> None:
    """Opt in explicitly. Never promote a normal account or change existing grants."""
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        profile = demo_profiles.identity(db)
        if not profile:
            raise ValueError("A fresh fictional profile is required.")
        data = (
            json.loads(FIXTURE.read_text())
            if profile == demo_profiles.DEFAULT
            else demo_profiles.section(profile, "week")
        )
        if profile != data["profile"]:
            raise ValueError("Use a matching fictional week.")
        if enabled(db):
            if deeper != research.enabled(db):
                raise ValueError("Use a separate profile for the research trial.")
            return
        db.executemany(
            """INSERT INTO events(id,title,start,end,location,participants,description,organizer,origin)
               VALUES(:id,:title,:start,:end,:location,'','','','demo')""",
            data["calendar"],
        )
        db.execute("""CREATE TABLE week_sources(
            kind TEXT PRIMARY KEY, material TEXT NOT NULL,
            allowed INTEGER NOT NULL CHECK(allowed IN (0,1)))""")
        db.execute("""CREATE TABLE week_work(
            day TEXT, kind TEXT, input_hash TEXT, result TEXT NOT NULL,
            PRIMARY KEY(day,kind))""")
        if deeper and profile == demo_profiles.DEFAULT:
            data["discovery"] = research.seed(db, data["profile"])
        elif deeper:
            research.initialize(db)
        for kind in ("study", "discovery"):
            if kind not in data:
                continue
            db.execute(
                "INSERT INTO week_sources VALUES(?,?,1)", (kind, json.dumps(data[kind]))
            )
        for action in ("UPDATE", "DELETE"):
            db.execute(f"""CREATE TRIGGER refresh_week_{action} AFTER {action} ON week_sources
                BEGIN
                    DELETE FROM week_work WHERE kind=OLD.kind;
                    UPDATE morning_demo SET revision=revision+1 WHERE id=1;
                END""")
        db.execute("""CREATE TRIGGER withdraw_study AFTER UPDATE OF granted ON morning_demo
            BEGIN DELETE FROM week_work WHERE kind='study'; END""")
        db.execute("""CREATE TRIGGER retire_week AFTER UPDATE OF context ON morning_demo
            BEGIN DELETE FROM week_work; END""")


def _inputs(db, target: date) -> dict:
    row = db.execute("SELECT * FROM morning_demo WHERE id=1").fetchone()
    context = json.loads(row["context"])
    if not demo_profiles.identity(db):
        return {}
    targets = {}
    at = datetime.combine(target, OPENING)
    for source in db.execute(
        "SELECT kind,material FROM week_sources WHERE allowed=1 AND kind IN ('study','discovery') ORDER BY kind DESC"
    ):
        info = json.loads(source["material"])
        if not info.get("permission"):
            continue
        if source["kind"] == "study":
            notes = mira.authorized_notes(db, row, at)
            if notes:
                targets["study"] = {
                    "until": next(
                        k["until"]
                        for k in context["knowledge"]
                        if k["id"] == "prepare-exam"
                    ),
                    "guide": info["guide"],
                    "passages": [n["text"] for n in notes]
                    + [
                        h["text"]
                        for h in info["handouts"]
                        if datetime.fromisoformat(h["available"]) <= at
                    ],
                    "permission": info["permission"],
                }
        elif source["kind"] == "discovery":
            # Keep the original one-listing trial stable. In the research
            # trial expired leads cannot crowd out later opportunities.
            if research.enabled(db):
                info["notices"] = [
                    n for n in info["notices"] if n["start"] > at.isoformat()
                ]
            if info.get("published", "") <= at.isoformat() and any(
                datetime.fromisoformat(n["start"]) > at for n in info["notices"]
            ):
                targets["discovery"] = info
    return targets


def _investigate(kind: str, data: dict, model: str | None):
    if kind == "study":
        return investigate.compare(data["guide"], data["passages"], model=model)
    notices = [{k: n[k] for k in ("id", "title", "text")} for n in data["notices"]]
    return investigate.discover(data["interests"], notices, model=model)


def prepare(path: Path, target: date, *, model: str | None = None) -> None:
    """One durable checkpoint per task. Never hold SQLite while awaiting inference."""
    if not FIRST <= target <= LAST or target == MISSED:
        return
    with closing(sqlite3.connect(path)) as db:
        db.row_factory = sqlite3.Row
        with db:
            db.execute("BEGIN")
            if not enabled(db):
                return
            jobs = _inputs(db, target)
            revision = db.execute("SELECT revision FROM morning_demo").fetchone()[0]
        for kind, data in jobs.items():
            if (
                revision
                != db.execute("SELECT revision FROM morning_demo").fetchone()[0]
            ):
                return
            key = fingerprint(data)
            cached = db.execute(
                """SELECT result FROM week_work WHERE kind=? AND input_hash=? AND day<=?
                    ORDER BY day DESC LIMIT 1""",
                (kind, key, target.isoformat()),
            ).fetchone()
            if cached:
                payload = cached[0]
            else:
                result = _investigate(kind, data, model)
                if result is None:
                    continue
                payload = json.dumps(result)
            with db:
                db.execute("BEGIN IMMEDIATE")
                if (
                    revision
                    != db.execute("SELECT revision FROM morning_demo").fetchone()[0]
                ):
                    return
                if _inputs(db, target).get(kind) != data:
                    continue
                db.execute(
                    "INSERT OR IGNORE INTO week_work VALUES(?,?,?,?)",
                    (target.isoformat(), kind, key, payload),
                )
                if kind == "discovery":
                    payload = db.execute(
                        "SELECT result FROM week_work WHERE day=? AND kind=? AND input_hash=?",
                        (target.isoformat(), kind, key),
                    ).fetchone()[0]
            if (
                kind == "discovery"
                and research.enabled(db)
                and (chosen := json.loads(payload))
            ):
                research.prepare(
                    db, datetime.combine(target, OPENING), data, chosen, revision, model
                )


def _finding(
    kind: str,
    key: str,
    summary: str,
    expiry: str,
    evidence: list[tuple[str, str]],
    *,
    idea: str | None = None,
    revision: str = "",
    schedule_change: ScheduleChange | None = None,
) -> Finding:
    inputs: list[object] = [revision, summary, expiry, evidence]
    if schedule_change:
        inputs.append(schedule_change.model_dump())
    return Finding(
        kind=kind,
        id=key,
        version=fingerprint(inputs),
        schedule_change=schedule_change,
        summary=summary,
        expires_at=expiry,
        idea_id=idea,
        sources=[Source(title=title, text=text) for title, text in evidence],
    )


def _study(data: dict, methods: list[str], expiry: str, ready: bool) -> Finding:
    evidence = [("Exam guide", data["guide"])]
    evidence.extend(
        ("Bridge notes" if i < 2 else "Class handout", passage)
        for i, passage in enumerate(data["passages"])
        if not methods or any(m in passage for m in methods)
    )
    if len(methods) == 2:
        summary = "I found both examples for Friday’s exam across your notes and the new handout."
    elif methods:
        summary = "Friday’s guide asks for two ways to steady a frame. I found one in your notes."
    else:
        summary = "I couldn’t verify the two examples in Friday’s exam guide from these notes."
    return _finding(
        "study",
        "exam-guide",
        summary,
        expiry,
        evidence,
        idea="bridge" if ready else None,
        revision=fingerprint(data),
    )


def _opportunity(db, data: dict, chosen: str, at: datetime) -> Finding | None:
    matches = [n for n in data["notices"] if n["id"] == chosen]
    if len(matches) != 1:
        return None
    n = matches[0]
    start, end = n["start"], n["end"]
    if at.isoformat() >= start or end <= start:
        return None
    if research.conflicts(db, start, end):
        return None
    when = datetime.fromisoformat(start).strftime("%A at %I:%M %p").replace(" 0", " ")
    until = datetime.fromisoformat(end).strftime("%I:%M %p").lstrip("0")
    return _finding(
        "discovery",
        "notice-" + chosen,
        f"{n['title']} · {when}. {n['text'].split('. ')[0].rstrip('.')}.",
        start,
        [
            (n["title"], f"{when} to {until}. {n['text']}"),
            ("Your interests", " and ".join(data["interests"])),
        ],
        revision=fingerprint(data),
    )


def project(db, at: datetime, facts: dict, ready: bool, *, quiet: bool = False) -> dict:
    """Revoke stale results even when a client retained an old day revision."""
    day = at.date()
    if not enabled(db):
        return {}
    findings = [
        _finding(
            "update",
            "rescheduled-" + key,
            summary,
            change.end,
            evidence,
            schedule_change=change,
        )
        for key, summary, change, evidence in demo_calendar.notices(db, at)
    ]
    for event in facts["items"]:
        if (change := event.get("update")) and event["end"] > at.isoformat():
            findings.append(
                _finding(
                    "update",
                    "room",
                    f"{event['title']} moved to {change['location']}. Your calendar still says {event['location']}.",
                    event["end"],
                    [
                        (change["subject"], change["body"]),
                        ("Calendar", event["location"]),
                    ],
                )
            )
    status = "missed" if day == MISSED else "ready"
    if decision.enabled(db):
        comparison, pending = decision.project(db, at, opening=OPENING)
        if comparison:
            findings.append(comparison)
        if pending and day != MISSED:
            status = "partial"
    for kind, data in _inputs(db, day).items():
        work = db.execute(
            """SELECT result,day FROM week_work WHERE kind=? AND input_hash=?
            AND day<=? ORDER BY day ASC LIMIT 1""",
            (kind, fingerprint(data), day.isoformat()),
        ).fetchone()
        if not work and kind == "discovery" and research.enabled(db) and day == MISSED:
            # Some other listings may have expired. Recheck the last lead
            # against today's permitted snapshot and current clock below.
            work = db.execute(
                "SELECT result,day FROM week_work WHERE kind='discovery' AND day<? ORDER BY day DESC LIMIT 1",
                (day.isoformat(),),
            ).fetchone()
        if not work:
            if day != MISSED:
                status = "partial"
            continue
        result = json.loads(work[0])
        # Identical input reuses its first checkpoint. Unchanged findings
        # remain available without occupying the top of every day's brief.
        finding = None
        if kind == "study" and at.isoformat() < data["until"]:
            finding = _study(data, result, data["until"], ready)
            finding = public_study.attach(db, day, data, result, finding)
        elif kind == "discovery" and result:
            if research.enabled(db):
                finding, partial = research.project(db, data, result, at)
                if partial and day != MISSED:
                    status = "partial"
                if finding:
                    findings.append(finding)
                continue
            finding = _opportunity(db, data, result, at)
        if finding:
            findings.append(
                finding.model_copy(update={"carried": work[1] < day.isoformat()})
            )
    findings.extend(investigation.projects(db, at))
    practical_trial = practical.enabled(db)
    personal_trial = continuity.enabled(db)
    if initiative.enabled(db) or personal_trial:
        candidates, pending = (
            ([], False) if personal_trial else initiative.project(db, at)
        )
        if practical_trial:
            item, unfinished = practical.project(db, at, facts["items"])
            if item:
                candidates.append(item)
            pending = pending or unfinished
        if pending and day != MISSED:
            status = "partial"
        commitments = [
            dict(zip(("title", "start", "end"), row, strict=True))
            for row in db.execute(
                "SELECT title,start,end FROM events WHERE start>? ORDER BY start",
                (at.isoformat(),),
            )
        ]
        answer = (
            None
            if personal_trial
            else db.execute(
                "SELECT id FROM initiative_answers WHERE score IS NOT NULL AND substr(recorded,1,10)=? ORDER BY recorded DESC LIMIT 1",
                (day.isoformat(),),
            ).fetchone()
        )
        findings = judgment.choose(
            [*candidates, *findings],
            at,
            commitments,
            quiet=quiet,
            answered=answer[0] if answer else None,
        )
        findings = [
            f.model_copy(
                update={"version": fingerprint([f.version, f.initiative.model_dump()])}
            )
            if f.initiative
            else f
            for f in findings
        ]
    return {
        "practical": practical_trial or personal_trial,
        "continuity": personal_trial,
        "findings": findings,
        "night_status": status,
        "next_date": (day + timedelta(days=1)).isoformat() if day < LAST else None,
    }
