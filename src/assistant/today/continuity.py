"""Follow independent personal projects in the stepped, fictional week.

A goal outlives a particular pair of notes. A correction retires its predecessor
even when the replacement is private. A new pair never resets a person's choices.
"""

import json
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path

from . import (
    conversation_plan,
    decision_notes,
    demo_profiles,
    discovery_links,
    personal_match,
    personal_timing,
    placement,
    research,
    task_updates,
)
from .findings import Finding, Initiative, Personal, Source, fingerprint

FIXTURE = Path(__file__).with_name("mira_continuity.json")


def enabled(db):
    return decision_notes._exists(db, "personal_work")


def discovery_enabled(db):
    return enabled(db) and bool(
        db.execute(
            "SELECT 1 FROM week_sources WHERE kind='personal' AND json_extract(material,'$.discovery')=1"
        ).fetchone()
    )


def seed(path: Path, at: datetime, *, discovery: bool = False, product: bool = False):
    with closing(sqlite3.connect(path)) as db:
        if enabled(db):
            return
        if not research.enabled(db):
            raise ValueError("Use a fresh fictional research week.")
        profile = demo_profiles.identity(db)
    if profile == demo_profiles.DEFAULT:
        fixture = json.loads(FIXTURE.read_text())
        if discovery:
            fixture.update(
                json.loads(FIXTURE.with_name("mira_discovery.json").read_text())
            )
    else:
        fixture = demo_profiles.section(profile, "personal")
    fixture["discovery"] = discovery
    if fixture.get("conversation") and fixture["goals"]:
        raise ValueError("A conversation cannot supply prepared intentions.")
    notes = fixture.pop("notes")
    decision_notes.seed(path, notes, product=product)
    # Text lives exclusively in the Knowledge store. Keep only reviewed scope,
    # revision lineage and the duration estimate attached to the technique.
    fixture["catalog"] = {
        n["id"]: {k: n[k] for k in ("role", "series", "minutes", "available") if k in n}
        for n in notes
    }
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        if enabled(db):
            return
        db.executemany(
            """INSERT INTO events(id,title,start,end,location,participants,description,organizer,origin)
            VALUES(:id,:title,:start,:end,:location,'','','','demo')""",
            fixture.pop("events"),
        )
        db.execute(
            "INSERT INTO week_sources VALUES ('personal',?,1)", (json.dumps(fixture),)
        )
        db.execute("""CREATE TABLE personal_work (
            goal TEXT, proof TEXT, result TEXT, chosen TEXT, first_day TEXT,
            PRIMARY KEY(goal,proof))""")
        db.execute(
            "CREATE TABLE personal_invites (goal TEXT PRIMARY KEY, offered_at TEXT)"
        )
        if fixture.get("discover_links") is True:
            db.execute("""CREATE TRIGGER personal_source_UPDATE AFTER UPDATE ON week_sources
                WHEN OLD.kind='personal' BEGIN
                DELETE FROM personal_work WHERE NEW.kind!='personal' OR NEW.allowed=0
                    OR json_extract(NEW.material,'$.discover_links') IS NOT 1
                    OR goal IN (
                        SELECT 'personal-'||json_extract(value,'$.id')
                        FROM json_each(OLD.material,'$.goals')
                        WHERE value NOT IN (SELECT value FROM json_each(NEW.material,'$.goals')));
                END""")
        for action in (
            ("DELETE",) if fixture.get("discover_links") else ("UPDATE", "DELETE")
        ):
            db.execute(f"""CREATE TRIGGER personal_source_{action} AFTER {action} ON week_sources
                WHEN OLD.kind='personal' BEGIN DELETE FROM personal_work; END""")
        db.execute("""CREATE TRIGGER personal_withdraw AFTER UPDATE OF approved ON decision_notes
            WHEN OLD.approved AND NOT NEW.approved BEGIN
                DELETE FROM personal_work WHERE json_extract(result,'$.material')=OLD.id
                    OR json_extract(result,'$.technique')=OLD.id;
                UPDATE morning_demo SET revision=revision+1 WHERE id=1;
            END""")
        decision_notes.sync(db, at)


def quiet_day(db, at: datetime) -> bool:
    return bool(
        db.execute(
            """SELECT 1 FROM week_sources,json_each(material,'$.quiet_dates')
        WHERE week_sources.kind='personal' AND allowed=1 AND value=?""",
            (at.date().isoformat(),),
        ).fetchone()
    )


def _scope(db, at):
    """Single-project callers cannot silently pick one of several projects."""
    available = _scopes(db, at)
    return available[0] if len(available) == 1 else None


def _scopes(db, at):
    row = db.execute(
        "SELECT material FROM week_sources WHERE kind='personal' AND allowed=1"
    ).fetchone()
    if not row:
        return []
    data = json.loads(row[0])
    if data.get("discover_links") is True:
        if not discovery_links.installed(db):
            return []
        return discovery_links.activities(db, at, _hidden(db))
    stamp = at.isoformat()
    goals = [
        g
        for g in data["goals"]
        if g["approved"] is True
        and g["author"] == "owner"
        and g["available"] <= stamp < g["until"]
    ]
    if not goals or len({g["id"] for g in goals}) != len(goals):
        return []
    # Legacy fixtures use a shared pool for one current goal. Never expose
    # that pool to several concurrent goals without explicit source scopes.
    scoped = len(goals) > 1 or any("series" in g for g in data["goals"])
    if scoped and any(
        not isinstance(g.get("series"), list)
        or not g["series"]
        or not all(isinstance(s, str) and s for s in g["series"])
        for g in goals
    ):
        return []
    hidden = _hidden(db)
    # Determine supersession from metadata before consulting the grants. Never
    # fall back to an old version after its successor is withdrawn.
    current = {}
    catalog = data["catalog"]
    # A missing or withdrawn successor still retires its predecessor.
    dates = dict(db.execute("SELECT id,available FROM decision_notes"))
    for id_, meta in catalog.items():
        when, series = meta.get("available", dates.get(id_)), meta["series"]
        if not when:
            continue
        if series in current and current[series][0] > when:
            continue
        if when <= stamp:
            current[series] = (
                when,
                None if series in current and current[series][0] == when else id_,
            )
    live = {id_ for _, id_ in current.values() if id_}
    notes = [
        {**n, **catalog[n["id"]]}
        for n in decision_notes.read(db, at)
        if n["id"] in live
    ]
    snapshots = []
    for goal in goals:
        key = "personal-" + goal["id"]
        if key in hidden:
            continue
        relevant = [n for n in notes if not scoped or n["series"] in goal["series"]]
        snapshots.append((key, goal, personal_match.candidates(goal["text"], relevant)))
    return snapshots


def _hidden(db):
    return {
        row[0]
        for row in db.execute(
            """SELECT finding_id FROM research_declined
        UNION ALL SELECT value FROM morning_demo,json_each(progress,'$.completed')"""
        )
    }


def _proof(goal, notes):
    # A prior match or abstention was never checked for prerequisite support.
    return fingerprint(["discovery-v2", goal, notes])


def _checked(db, key, goal, notes):
    return db.execute(
        "SELECT result,first_day FROM personal_work WHERE goal=? AND proof=?",
        (key, _proof(goal, notes)),
    ).fetchone()


def prepare(path: Path, at: datetime, *, model: str | None = None):
    """On a clock step only. A stale or failed selection never replaces evidence."""
    with closing(sqlite3.connect(path)) as db:
        with db:
            db.execute("BEGIN")
            if not enabled(db):
                return
            snapshots = _scopes(db, at)
        for snapshot in snapshots:
            _prepare_one(db, at, snapshot, model)


def _prepare_one(db, at, snapshot, model):
    key, goal, notes = snapshot
    if (
        task_updates.paused(db, at, key)
        or _checked(db, key, goal, notes)
        or snapshot not in _scopes(db, at)
    ):
        return
    result = personal_match.discover(goal["text"], notes, model=model) if notes else {}
    if result is None or (
        result and not personal_match.valid(goal["text"], notes, result)
    ):
        return
    with db:
        db.execute("BEGIN IMMEDIATE")
        if snapshot not in _scopes(db, at) or task_updates.paused(db, at, key):
            return
        # Unrelated new memories can change the candidate set. Only
        # different selected evidence counts as something new to show.
        chosen = fingerprint([goal["id"], result])
        first = db.execute(
            "SELECT MIN(first_day) FROM personal_work WHERE goal=? AND chosen=?",
            (key, chosen),
        ).fetchone()[0]
        db.execute(
            "INSERT OR IGNORE INTO personal_work VALUES(?,?,?,?,?)",
            (
                key,
                _proof(goal, notes),
                json.dumps(result),
                chosen,
                first or at.date().isoformat(),
            ),
        )


def projects(db, at, facts, **options):
    """Keep every viable option available. Rank only those that fit right now."""
    results = []
    if facts["night_status"] == "ready" and (
        discovery_links.resolved(db, at)[2]
        if discovery_links.installed(db)
        else db.execute("""SELECT 1 FROM week_sources WHERE kind='personal'
                AND allowed=1 AND json_extract(material,'$.conversation')=1""").fetchone()
    ):
        facts["night_status"] = "partial"
    for snapshot in _scopes(db, at):
        finding, surface = _project_one(db, at, facts, snapshot, **options)
        if finding:
            results.append((finding, surface))
    # An incomplete check must not turn into an invitation just because
    # another goal happened to be processed first.
    if facts["night_status"] != "ready":
        results = [(finding, "shelf") for finding, _ in results]
    return sorted(
        results, key=lambda pair: (pair[1] == "shelf", pair[0].expires_at, pair[0].id)
    )


def project(db, at, facts, **options):
    results = projects(db, at, facts, **options)
    return results[0] if results else (None, "hide")


def _project_one(
    db,
    at: datetime,
    facts: dict,
    snapshot,
    *,
    opening: bool,
    quiet: bool,
    deferred: str | None,
    competing: bool,
):
    """Reconstruct one activity and its evidence from today's live permissions."""
    key, goal, notes = snapshot
    booked = next((item for item in facts["items"] if item.get("idea_id") == key), None)
    if goal.get("discovery_state") == "unclear" and not task_updates.confirmed_pending(
        db, at, key
    ):
        return None, "hide"
    if not booked and task_updates.paused(db, at, key):
        return None, "hide"
    cached = _checked(db, key, goal, notes)
    if not cached:
        if facts["night_status"] != "missed":
            facts["night_status"] = "partial"
        return None, "hide"
    pair = json.loads(cached[0])
    if not pair or not personal_match.valid(goal["text"], notes, pair):
        return None, "hide"
    by_id = {n["id"]: n for n in notes}
    material, method = by_id[pair["material"]], by_id[pair["technique"]]
    minutes = placement.minutes_for(booked) if booked else method["minutes"]
    fresh = cached[1] == at.date().isoformat()
    invited = db.execute(
        "SELECT offered_at FROM personal_invites WHERE goal=?", (key,)
    ).fetchone()
    instructions, _, why = method["text"].partition(" Why it helps: ")
    anchored = personal_match.can_highlight(
        goal["text"], material["text"], instructions
    )
    if "quote" in goal:
        goal = conversation_plan.timing(db, goal)
    until = datetime.fromisoformat(goal["until"])
    # The deadline becoming today can justify a passive suggestion again,
    # but never a fresh interruption for an unchanged activity.
    scoped = "series" in goal or "discovery_state" in goal
    due_today = scoped and until.date() == at.date()
    surface = personal_timing.choose(
        at=at,
        until=until,
        minutes=minutes,
        free=facts["minutes_free"],
        items=facts["items"],
        fresh=(fresh or due_today) and anchored,
        allowed=fresh
        and not db.execute(
            "SELECT 1 FROM personal_invites WHERE goal<>? AND offered_at=?",
            (key, at.isoformat()),
        ).fetchone()
        and goal["invite"] is True
        and not personal_match.declines_reminders(goal["text"]),
        quiet=quiet,
        handled=False,
        scheduled=booked is not None,
        deferred=deferred == key,
        nudged=bool(invited and invited[0] != at.isoformat()),
        opening=opening,
        ready=facts["night_status"] == "ready",
        competing=competing,
    )
    if surface == "hide":
        return None, surface

    heading, example, steps = personal_match.parts(material["text"], instructions)
    if booked:
        heading = booked["title"]
    timing = personal_timing.explain(
        key=key,
        at=at,
        until=datetime.fromisoformat(goal["until"]),
        minutes=minutes,
        free=facts["minutes_free"],
        items=facts["items"],
    )
    occasion = ""
    if "occasion" in goal and not booked:
        # Only an unambiguous live match is an occasion. Other expiry times
        # can simply be the boundary of the evidence we have permission to use.
        title = goal["occasion"]["title"]
        clock = until.strftime("%I:%M %p").lstrip("0")
        days = (until.date() - at.date()).days
        when = "today" if days == 0 else "tomorrow" if days == 1 else f"on {until:%A}"
        occasion = f"{title} starts {when} at {clock}."
        timing += f" {title} starts {until:%A} at {clock}."
    elif scoped and not booked and "quote" not in goal:
        timing += (
            " This option is available until "
            + until.strftime("%A at %I:%M %p").replace(" 0", " ")
            + "."
        )
    plan = Personal(
        occasion=occasion,
        title=heading,
        minutes=minutes,
        material=example,
        steps=steps,
        timing=timing,
        rationale=why,
    )
    original = goal.get("quote", goal["text"])
    reason = f"You said, “{original}” {example}"
    if why:
        reason += " " + why
    reason += " " + timing
    finding = Finding(
        id=key,
        kind="personal",
        idea_id=key,
        version=fingerprint([goal, material, method, timing, heading, minutes]),
        summary=f"{heading} · {minutes} min. {example}",
        expires_at=goal["until"],
        carried=not fresh,
        sources=[
            Source(
                title="Your conversation",
                text=original,
                published=goal["available"],
            ),
            *(
                Source(title=n["space"], text=n["text"], published=n["available"])
                for n in (material, method, goal.get("status"))
                if n
            ),
        ],
        initiative=Initiative(surface="context", reason=reason),
        personal=plan,
    )
    return finding, surface
