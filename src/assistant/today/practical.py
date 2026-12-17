"""A scoped decision for the stepped day. No scheduler, orders or calendar writes.

The model supplies only a subject reference. Permission, updated notices, a
linked appointment and the person's latest reply are checked again on read.
"""

import json
import re
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path

from . import initiative, logistics_choice, logistics_evidence
from .findings import Finding, Logistics, Source, fingerprint

FIXTURE = Path(__file__).with_name("mira_practical.json")
EQUIPMENT = Path(__file__).with_name("mira_equipment.json")


def enabled(db: sqlite3.Connection) -> bool:
    return (
        db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='practical_work'"
        ).fetchone()
        is not None
    )


def seed(path: Path, *, equipment: bool = False) -> None:
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        if enabled(db):
            return
        if not initiative.enabled(db):
            raise ValueError("Use a fresh, fictional initiative profile.")
        db.execute(
            "CREATE TABLE practical_work (id TEXT PRIMARY KEY, proof TEXT NOT NULL, result TEXT NOT NULL)"
        )
        db.execute(
            "CREATE TABLE practical_response (id TEXT PRIMARY KEY, ready_at TEXT, handled INTEGER NOT NULL, scope TEXT)"
        )
        db.execute(
            "INSERT INTO week_sources VALUES ('practical',?,1)",
            ((EQUIPMENT if equipment else FIXTURE).read_text(),),
        )
        for action in ("UPDATE", "DELETE"):
            db.execute(f"""CREATE TRIGGER clear_practical_{action} AFTER {action} ON week_sources
                WHEN OLD.kind='practical' BEGIN DELETE FROM practical_work; END""")
        db.execute("""CREATE TRIGGER forget_practical AFTER UPDATE ON week_sources
            WHEN OLD.kind='practical' AND (NEW.kind!='practical' OR NEW.allowed=0
                OR json_extract(OLD.material,'$.goal') IS NOT json_extract(NEW.material,'$.goal')) BEGIN
                DELETE FROM practical_response WHERE handled=0;
            END""")
        db.execute("""CREATE TRIGGER remove_practical AFTER DELETE ON week_sources
            WHEN OLD.kind='practical' BEGIN
                DELETE FROM practical_response WHERE handled=0;
            END""")


def _inputs(db, at):
    record = db.execute(
        "SELECT material FROM week_sources WHERE kind='practical' AND allowed=1"
    ).fetchone()
    if not record:
        return None
    data = json.loads(record[0])
    goal = data["goal"]
    key = "need-" + goal["id"]
    if (
        goal["approved"] is not True
        or goal.get("handled")
        or goal.get("declined")
        or goal["published"] > at.isoformat()
        or db.execute(
            "SELECT 1 FROM research_declined WHERE finding_id=?", (key,)
        ).fetchone()
        or db.execute(
            "SELECT 1 FROM practical_response WHERE id=? AND handled=1", (key,)
        ).fetchone()
    ):
        return None
    # Do not expose unrelated calendar items to inference. Availability of
    # the rest of the day is checked locally only, even on cache hits.
    events = [
        dict(zip(("id", "title", "start", "end"), row, strict=True))
        for row in db.execute(
            "SELECT id,title,start,end FROM events WHERE start>? ORDER BY id",
            (at.isoformat(),),
        )
        if re.search(rf"(?<!\w){re.escape(row[1])}(?!\w)", goal["text"], re.IGNORECASE)
    ]
    if len(events) != 1:
        return None
    notices = [
        n
        for n in data["notices"]
        if n["approved"] is True
        and n["official"] is True
        and n["published"] <= at.isoformat()
    ]
    if not notices or len({n.get("id") for n in notices}) != len(notices):
        return None
    return key, goal, events, notices


def _proof(snapshot):
    # A profile checked by the earlier timing-only reader has no trip evidence.
    return fingerprint(["pickup-v2", snapshot])


def _cached(db, snapshot):
    return db.execute(
        "SELECT result FROM practical_work WHERE id=? AND proof=?",
        (snapshot[0], _proof(snapshot)),
    ).fetchone()


def prepare(path: Path, at: datetime, *, model: str | None = None) -> None:
    with closing(sqlite3.connect(path)) as db:
        with db:
            db.execute("BEGIN")
            if (
                not enabled(db)
                or not (snapshot := _inputs(db, at))
                or _cached(db, snapshot)
            ):
                return
            revision = db.execute(
                "SELECT revision FROM morning_demo WHERE id=1"
            ).fetchone()[0]
        key, goal, events, notices = snapshot
        checked = logistics_evidence.extract(goal, events, notices, at, model=model)
        if checked is None:
            return
        with db:
            db.execute("BEGIN IMMEDIATE")
            if (
                revision
                != db.execute(
                    "SELECT revision FROM morning_demo WHERE id=1"
                ).fetchone()[0]
                or snapshot != _inputs(db, at)
                or _cached(db, snapshot)
            ):
                return
            db.execute(
                "INSERT OR REPLACE INTO practical_work VALUES(?,?,?)",
                (key, _proof(snapshot), json.dumps(checked)),
            )


def respond(db, item: Finding, at: datetime, *, ready_at: str | None = None) -> bool:
    """A reply changes only this decision. No other app gets a write."""
    if (
        not item.logistics
        or not (snapshot := _inputs(db, at))
        or snapshot[0] != item.id
    ):
        return False
    if ready_at is not None:
        if item.logistics.state != "question" or not item.logistics.question:
            return False
        stamp = datetime.fromisoformat(ready_at)
        if stamp.tzinfo is not None or stamp.date() != at.date():
            return False
    else:
        db.execute("DELETE FROM practical_work WHERE id=?", (item.id,))
    db.execute(
        "INSERT OR REPLACE INTO practical_response VALUES(?,?,?,?)",
        (
            item.id,
            ready_at,
            int(ready_at is None),
            fingerprint(snapshot[1:3]) if ready_at else None,
        ),
    )
    return True


def project(db, at: datetime, items: list[dict]) -> tuple[Finding | None, bool]:
    snapshot = _inputs(db, at)
    if not snapshot:
        return None, False
    cached = _cached(db, snapshot)
    if not cached:
        return None, True
    evidence = json.loads(cached[0])
    if not evidence:
        return None, False
    key, goal, linked, notices = snapshot
    response = None
    if evidence["ready_at"] is None:
        response = db.execute(
            "SELECT ready_at FROM practical_response WHERE id=? AND handled=0 AND scope=?",
            (key, fingerprint(snapshot[1:3])),
        ).fetchone()
    if response:
        evidence["ready_at"] = response[0]
    leave = {item["start"]: item["leave_at"] for item in items if item.get("leave_at")}
    events = [
        {
            "id": eid,
            "start": start,
            "end": end,
            "title": title,
            "leave_at": leave.get(start),
        }
        for eid, title, start, end in db.execute(
            "SELECT id,title,start,end FROM events ORDER BY start,id"
        )
    ]
    # A due point splits a free interval. Never send reminder text to the
    # model or assume a length for something that has no recorded duration.
    for rid, day, time in db.execute(
        "SELECT id,date,time FROM reminders WHERE done=0 AND time IS NOT NULL AND date>=? AND date<=?",
        (at.date().isoformat(), linked[0]["start"][:10]),
    ):
        due = f"{day}T{time}"
        events.append(
            {"kind": "reminder", "id": f"reminder:{rid}", "start": due, "end": due}
        )
    plan = logistics_choice.decide(evidence, events, at)
    if not plan:
        return None, False
    event = linked[0]
    if event["id"] != evidence["event_id"]:
        return None, True
    by_id = {n["id"]: n for n in notices}
    used = [by_id[k] for k in dict.fromkeys(plan["source_ids"])]
    sources = []
    seen = set()
    for n in sorted(used, key=lambda n: n["published"], reverse=True):
        provider = n["provider"]
        title = provider + " · Previous notice" if provider in seen else provider
        sources.append(
            Source(title=title, text=n["text"], published=n["published"][:10])
        )
        seen.add(provider)
    sources.append(
        Source(
            title="From your conversation",
            text=goal["text"],
            published=goal["published"][:10],
        )
    )
    start = datetime.fromisoformat(event["start"])
    sources.append(
        Source(
            title="Calendar",
            text=f"{event['title']} on {start:%A} at {start.strftime('%I:%M %p').lstrip('0')}.",
            published=start.date().isoformat(),
        )
    )
    if response:
        stamp = datetime.fromisoformat(response[0])
        sources.append(
            Source(
                title="Your reply",
                text=f"Ready {stamp:%A} at {stamp.strftime('%I:%M %p').lstrip('0')}.",
                published=stamp.date().isoformat(),
            )
        )
    detail = Logistics(
        state=plan["state"],
        last_start=plan.get("last_start"),
        reason=plan["reason"],
        next_step=plan["next_step"],
        question=plan["question"],
        event_title=event["title"],
        subject=evidence["subject"],
        primary=evidence["primary"],
        providers=list(dict.fromkeys(n["provider"] for n in used)),
    )
    return Finding(
        id=key,
        kind="logistics",
        summary=plan["summary"],
        sources=sources,
        logistics=detail,
        version=fingerprint([snapshot, plan, evidence["ready_at"]]),
        expires_at=plan["until"],
    ), False
