"""Follow a permitted lead through independent publications and a local guide.

The stepped trial stores identifiers and fingerprints. A read must reproduce
the evidence before it can expose any of the prepared text.
"""

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from . import corroborate, fieldwork
from .findings import Finding, Research, Source, fingerprint

FIXTURE = Path(__file__).with_name("mira_research.json")


def enabled(db: sqlite3.Connection) -> bool:
    return bool(
        db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='research_declined'"
        ).fetchone()
    )


def seed(db: sqlite3.Connection, profile: str) -> dict:
    data = json.loads(FIXTURE.read_text())
    if data["profile"] != profile:
        raise ValueError("This trial requires its own fictional profile.")
    initialize(db)
    for key, material in data["sources"].items():
        db.execute(
            "INSERT INTO week_sources VALUES(?,?,1)",
            ("research/" + key, json.dumps(material)),
        )
    return data["discovery"]


def initialize(db: sqlite3.Connection) -> None:
    """Shared revocation rules, independent of any particular reading list."""
    db.execute("CREATE TABLE research_declined (finding_id TEXT PRIMARY KEY)")
    for event in ("UPDATE", "DELETE"):
        db.execute(f"""CREATE TRIGGER retire_research_{event} AFTER {event} ON week_sources
              WHEN OLD.kind='discovery' OR OLD.kind LIKE 'research/%'
              BEGIN DELETE FROM week_work WHERE kind='research'; END""")
        db.execute(f"""CREATE TRIGGER retire_offers_{event} AFTER {event} ON week_sources
              WHEN OLD.kind='discovery'
              BEGIN DELETE FROM week_work WHERE kind='supported'; END""")


@dataclass(frozen=True)
class _Review:
    notice: dict
    verdict: corroborate.Verdict
    passages: list[dict]
    identity: str
    key: str
    guide_key: str


def _guide_available(p: object, at: datetime) -> bool:
    if not isinstance(p, dict) or not all(
        isinstance(p.get(k), str) and p[k].strip()
        for k in ("id", "title", "text", "published")
    ):
        return False
    try:
        return datetime.fromisoformat(p["published"]) <= at
    except (ValueError, TypeError):
        return False


def _review(db, data: dict, chosen: str, at: datetime) -> _Review | None:
    candidates = [n for n in data["notices"] if n["id"] == chosen]
    if len(candidates) != 1:
        return None
    n = candidates[0]
    # A stable opportunity reference survives revisions, reordering and a
    # changed bulletin ID. The refusal does not extend to a person's interests.
    identity = "lead-" + fingerprint(n.get("ref"))
    if db.execute(
        "SELECT 1 FROM research_declined WHERE finding_id=?", (identity,)
    ).fetchone():
        return None
    records, passages = [], []
    for row in db.execute("""SELECT material FROM week_sources
        WHERE kind LIKE 'research/%' AND allowed=1 ORDER BY kind"""):
        material = json.loads(row[0])
        if not material.get("permission"):
            continue
        records.extend(material.get("records", []))
        passages.extend(
            p for p in material.get("passages", []) if _guide_available(p, at)
        )

    verdict = corroborate.check(n, records, as_of=at, budget_cents=data["budget_cents"])
    if verdict.state == "missing":
        return None
    if conflicts(db, n["start"], n["end"]):
        return None
    if verdict.state != "confirmed":
        passages = []
    guide_key = fingerprint([data["interests"], n["title"], n["text"], passages])
    key = fingerprint(
        [
            data["permission"],
            data["budget_cents"],
            data["published"],
            n,
            verdict.state,
            verdict.records,
            guide_key,
        ]
    )
    return _Review(n, verdict, passages, identity, key, guide_key)


def conflicts(db, start: str, end: str) -> bool:
    return bool(
        db.execute(
            """SELECT 1 FROM events WHERE datetime(start) < datetime(?) AND datetime(end) > datetime(?)
        UNION ALL SELECT 1 FROM reminders WHERE done=0 AND datetime(date||'T'||time) >= datetime(?)
        AND datetime(date||'T'||time) < datetime(?) LIMIT 1""",
            (end, start, start, end),
        ).fetchone()
    )


def _current(db, revision: int) -> bool:
    return db.execute("SELECT revision FROM morning_demo").fetchone()[0] == revision


def prepare(
    db, at: datetime, data: dict, chosen: str, revision: int, model: str | None
) -> None:
    """Recheck time, price and availability before spending tokens on a usable step."""
    day = at.date().isoformat()
    with db:
        db.execute("BEGIN")
        if not _current(db, revision) or not (job := _review(db, data, chosen, at)):
            return
        cache = db.execute(
            """SELECT result FROM week_work WHERE kind='research'
            AND day<=? ORDER BY day DESC""",
            (day,),
        ).fetchall()
    step = ""
    if job.passages:
        # Changes to opening hours need a new check, not a second model call
        # to select from identical workshop material.
        for row in cache:
            old = json.loads(row[0])
            if old["guide_key"] == job.guide_key and old["step"] is not None:
                step = old["step"]
                break
        else:
            guides = [{k: p[k] for k in ("id", "title", "text")} for p in job.passages]
            step = fieldwork.select(
                data["interests"],
                job.notice["title"] + ". " + job.notice["text"],
                guides,
                model=model,
            )
    result = json.dumps(
        {
            "guide_key": job.guide_key,
            "step": step,
            "state": job.verdict.state,
            "id": job.identity,
        }
    )
    with db:
        db.execute("BEGIN IMMEDIATE")
        if not _current(db, revision) or _review(db, data, chosen, at) != job:
            return
        db.execute(
            """INSERT INTO week_work VALUES(?, 'research', ?, ?)
          ON CONFLICT(day,kind) DO UPDATE SET input_hash=excluded.input_hash,
          result=excluded.result""",
            (day, job.key, result),
        )
        if job.verdict.state == "confirmed":
            # Keep only the bulletin reference hash. A replaced venue report
            # can retire every old citation without losing the fact that we
            # owe the person a correction. Withdrawing the bulletin clears it.
            db.execute(
                "INSERT OR IGNORE INTO week_work VALUES(?, 'supported', ?, '1')",
                (day, job.identity),
            )


def _clock(value: str) -> str:
    return datetime.fromisoformat(value).strftime("%I:%M %p").lstrip("0")


def _facts(item: dict) -> str:
    day = datetime.fromisoformat(item["start"]).strftime("%A, %b %d")
    value = item["cost_cents"]
    cost = f"${value / 100:.2f}" if value else "Free"
    return f"{day}, {_clock(item['start'])} to {_clock(item['end'])}. {cost}."


def _render(
    job: _Review,
    data: dict,
    step_id: str | None,
    checked: str,
    carried: bool,
    resolved: bool,
) -> Finding:
    n = job.notice
    reports = job.verdict.records
    step = next((p for p in job.passages if step_id and p["id"] == step_id), None)
    sources = [
        Source(
            title=n["publisher"],
            text=f"{n['title']}. {_facts(n)} {n['text']}",
            published=data["published"][:10],
        )
    ]
    for report in reports:
        status = (
            report["status"].capitalize() + ". " if report["status"] != "open" else ""
        )
        sources.append(
            Source(
                title=report["title"],
                published=report["published"][:10],
                text=f"{_facts(report)} {status}{report['detail']}",
            )
        )
    if step:
        sources.append(
            Source(
                title=step["title"], text=step["text"], published=step["published"][:10]
            )
        )
    why = "This connects your interests in " + " and ".join(data["interests"]) + "."
    state = job.verdict.state
    if state == "confirmed":
        summary = f"{n['title']} · {datetime.fromisoformat(n['start']):%A} at {_clock(n['start'])}. {n['text']}"
        if resolved:
            summary = (
                f"{n['title']} · The times now agree on {datetime.fromisoformat(n['start']):%A} at {_clock(n['start'])}. "
                + max(reports, key=lambda r: r["published"])["detail"]
            )
        check = f"{job.verdict.reason} {_facts(n)} " + " ".join(
            r["detail"] for r in reports
        )
    else:
        summary = f"{n['title']} · {job.verdict.reason} I’d hold off."
        updates = [r for r in reports if r["status"] != "open"]
        if updates:
            check = " ".join(
                f"{r['publisher']} reports the session is {r['status']}. {r['detail']}"
                for r in updates
            )
        else:
            groups = {}
            for row in [n, *reports]:
                groups.setdefault(_facts(row), []).append(row["publisher"])
            check = " ".join(
                f"{' and '.join(names)} — {facts}" for facts, names in groups.items()
            )
    return Finding(
        id=job.identity,
        kind="discovery",
        version=fingerprint([job.key, step_id]),
        summary=summary,
        sources=sources,
        carried=carried,
        expires_at=min([n["start"], *(r["valid_until"] for r in reports)]),
        research=Research(
            starts_at=n["start"],
            decision=state,
            why=why,
            check=check,
            next_step=step["text"] if step else None,
            checked_on=checked,
        ),
    )


def project(db, data: dict, chosen: str, at: datetime) -> tuple[Finding | None, bool]:
    """Only previously supported leads deserve a warning if evidence goes bad."""
    job = _review(db, data, chosen, at)
    if not job:
        return None, False
    rows = db.execute(
        """SELECT day,input_hash,result FROM week_work
        WHERE kind='research' AND day<=? ORDER BY day DESC""",
        (at.date().isoformat(),),
    ).fetchall()
    if not rows or rows[0]["input_hash"] != job.key:
        return None, True
    checked, _, payload = rows[0]
    saved = json.loads(payload)
    if (
        job.verdict.state != "confirmed"
        and not db.execute(
            "SELECT 1 FROM week_work WHERE kind='supported' AND input_hash=? AND day<=?",
            (job.identity, checked),
        ).fetchone()
    ):
        return None, False
    previous = json.loads(rows[1]["result"]) if len(rows) > 1 else {}
    same = checked < at.date().isoformat() or (
        bool(previous)
        and rows[1]["input_hash"] == job.key
        and previous["step"] == saved["step"]
    )
    resolved = previous.get("id") == job.identity and previous["state"] != "confirmed"
    step = saved["step"]
    return _render(job, data, step, checked, same, resolved), step is None
