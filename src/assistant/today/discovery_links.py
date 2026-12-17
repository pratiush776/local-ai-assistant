"""Connect independent, approved intentions and status questions to current Knowledge.

This is an opt-in preparation path. Readers can only resolve existing references.
No generated prose, grants, calendar changes or user decisions are stored here.
"""

import json
import re
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta

from . import (
    conversation_plan,
    decision_notes,
    demo_profiles,
    personal_match,
    personal_timing,
)
from .findings import fingerprint


def installed(db):
    return decision_notes._exists(db, "discovered_links")


def install(db):
    db.execute("""CREATE TABLE discovered_links (
        project TEXT PRIMARY KEY, goal TEXT, status TEXT, state TEXT NOT NULL,
        proof TEXT NOT NULL, selection TEXT NOT NULL)""")
    for op in ("DELETE", "UPDATE OF approved,digest,available,space_id"):
        db.execute(f"""CREATE TRIGGER unlink_evidence_{op.split()[0]} AFTER {op} ON decision_notes
            BEGIN
            DELETE FROM week_work WHERE kind IN
                (SELECT 'investigation:project-'||project FROM discovered_links WHERE status=OLD.id);
            DELETE FROM discovered_links WHERE status=OLD.id;
            UPDATE morning_demo SET revision=revision+1 WHERE id=1;
            END""")
    db.execute("""CREATE TRIGGER unlink_grants_delete AFTER DELETE ON week_sources
        WHEN OLD.kind IN ('personal','investigation')
        BEGIN DELETE FROM discovered_links; DELETE FROM week_work WHERE kind GLOB 'investigation:*'; END""")
    # Removing one grant must not forget an unrelated confirmed update.
    db.execute("""CREATE TRIGGER unlink_grants_update AFTER UPDATE ON week_sources
        WHEN OLD.kind IN ('personal','investigation')
        BEGIN
        DELETE FROM discovered_links WHERE NEW.kind!=OLD.kind OR NEW.allowed=0
            OR json_extract(NEW.material,'$.discover_links') IS NOT 1
            OR (CASE WHEN OLD.kind='personal' THEN goal ELSE project END) IN (
                SELECT json_extract(value,'$.id') FROM json_each(OLD.material,'$.goals')
                WHERE value NOT IN (SELECT value FROM json_each(NEW.material,'$.goals')));
        DELETE FROM week_work WHERE kind GLOB 'investigation:*'
            AND kind NOT IN (SELECT 'investigation:project-'||project FROM discovered_links);
        END""")
    db.execute("""CREATE TRIGGER unlink_messages AFTER UPDATE OF context ON morning_demo
        BEGIN DELETE FROM discovered_links; DELETE FROM week_work WHERE kind GLOB 'investigation:*'; END""")


def _eligible(data, stamp):
    out = {}
    for g in data["goals"]:
        if (
            g.get("approved") is True
            and g.get("author") == "owner"
            and g["available"] <= stamp < g["until"]
        ):
            if g["id"] in out or "series" in g or "linked_idea" in g:
                return {}
            out[g["id"]] = g
    return out


def _notes(db, at, catalog):
    # Series describe only the revision lineage of one note. Resolve them
    # before applying permissions so a private successor still retires a draft.
    latest = {}
    for key, meta in catalog.items():
        stamp = meta["available"]
        if stamp > at.isoformat():
            continue
        name = meta["series"]
        old = latest.get(name)
        if old is None or stamp > old[0]:
            latest[name] = stamp, key
        elif stamp == old[0]:
            latest[name] = stamp, None
    live = {key for _, key in latest.values() if key}
    records = {}
    for note in decision_notes.read(db, at):
        key = note["id"]
        if key in live:
            if "minutes" in catalog[key]:
                note["minutes"] = catalog[key]["minutes"]
            records[key] = note
    return records


@dataclass
class Pool:
    projects: dict
    goals: dict
    notes: dict

    @property
    def stamps(self):
        return {
            fingerprint([kind, item])
            for kind, rows in (
                ("projects", self.projects),
                ("goals", self.goals),
                ("notes", self.notes),
            )
            for item in rows.values()
        }

    def evidence(self, project, result):
        key, status, state = result["goal"], result["status"], result["state"]
        if state == "unrelated" and key is None and status is None:
            return fingerprint([project, state])
        if key not in self.goals:
            return None
        if state == "unclear" and status is None:
            note = None
        elif (
            state in ("pending", "done")
            and status in self.notes
            and "minutes" not in self.notes[status]
        ):
            note = self.notes[status]
        else:
            return None
        return fingerprint([project, self.goals[key], state, note])


def read(db, at, *, retain=False):
    data = {
        k: json.loads(raw)
        for k, raw in db.execute(
            """SELECT kind,material FROM week_sources WHERE allowed=1
        AND kind IN ('personal','investigation') AND json_extract(material,'$.discover_links')=1"""
        )
    }
    if len(data) != 2:
        return Pool({}, {}, {})
    declined = {r[0] for r in db.execute("SELECT finding_id FROM research_declined")}
    if conversation_plan.installed(db):
        derived = conversation_plan.records(db, at, retain=retain)
        if derived is None:
            return Pool({}, {}, {})
        projects, goals = derived
        return Pool(
            {k: p for k, p in projects.items() if "project-" + k not in declined},
            goals,
            _notes(db, at, data["personal"]["catalog"]),
        )
    stamp = at.isoformat()
    context = json.loads(
        db.execute("SELECT context FROM morning_demo WHERE id=1").fetchone()[0]
    )
    profile = demo_profiles.identity(db)
    if profile not in demo_profiles.PACKS:
        return Pool({}, {}, {})
    original = demo_profiles.section(profile, "morning")["messages"]
    messages = {
        m["id"]: m
        for m in context["messages"]
        if m in original and m["author"] == "owner" and m["at"] <= stamp
    }
    goals = {
        k: g
        for k, g in _eligible(data["personal"], stamp).items()
        if (msg := messages.get(g.get("message_id"))) and g["text"] in msg["text"]
    }
    projects = {
        k: p
        for k, p in _eligible(data["investigation"], stamp).items()
        if "project-" + k not in declined
    }
    return Pool(projects, goals, _notes(db, at, data["personal"]["catalog"]))


def resolved(db, at, *, retain=False):
    """Rebuild current display from checked IDs. Retention checks only the
    selected evidence during a clock transition, before rechecking competitors."""
    pool = read(db, at, retain=retain)
    if (
        not pool.projects
        and conversation_plan.installed(db)
        and conversation_plan.records(db, at, retain=retain) is None
    ):
        return pool, [], True
    current = pool.stamps
    rows = {
        p: (g, n, s, digest, selected)
        for p, g, n, s, digest, selected in db.execute(
            "SELECT project,goal,status,state,proof,selection FROM discovered_links"
        )
    }
    links = []
    missing = False
    for key, project in pool.projects.items():
        if key not in rows:
            missing = True
            continue
        goal, status, state, digest, selected = rows[key]
        result = {"goal": goal, "status": status, "state": state}
        # A new competitor requires fresh judgement. Withdrawing an unrelated
        # source cannot invalidate a still-authorized positive match.
        if (not retain and not current.issubset(json.loads(digest))) or pool.evidence(
            project, result
        ) != selected:
            missing = True
            continue
        if goal and state != "unrelated":
            links.append((project, pool.goals[goal], pool.notes.get(status), state))
    return pool, links, missing


def prepare(db, at, model):
    """Recheck the whole candidate pool before publishing a batch atomically."""
    from . import connections, investigation

    chat = conversation_plan.installed(db)
    if chat and not conversation_plan.prepare(db, at, model):
        return False
    match = connections.progress if chat else connections.discover
    with db:
        db.execute("BEGIN")
        opening = investigation._open(db)
        if not opening or opening[1] != at:
            return False
        pool, _, missing = resolved(db, at)
        if not missing:
            return True
    chosen = {}
    # Never expose project metadata, revision chains or source keys as hints.
    goals = [{"id": k, "text": g["text"]} for k, g in pool.goals.items()]
    notes = [
        {k: v for k, v in n.items() if k != "available"} for n in pool.notes.values()
    ]
    for key, project in pool.projects.items():
        question = {k: project[k] for k in ("id", "title", "text")}
        result = (
            match(question, goals, notes, model=model)
            if goals
            else {"goal": None, "status": None, "state": "unrelated"}
        )
        if not result or not pool.evidence(project, result):
            return False
        chosen[key] = result
        with db:
            db.execute("BEGIN")
            if investigation._open(db) != opening or read(db, at) != pool:
                return False
    # Two incompatible assignments cannot silently share an intention or
    # credit the same progress report twice.
    repeats = {
        k: Counter(x[k] for x in chosen.values() if x[k]) for k in ("goal", "status")
    }
    with db:
        db.execute("BEGIN IMMEDIATE")
        if investigation._open(db) != opening or read(db, at) != pool:
            return False
        db.execute("DELETE FROM discovered_links")
        proof = json.dumps(sorted(pool.stamps))
        for key, r in chosen.items():
            if repeats["goal"][r["goal"]] > 1:
                r = {"goal": None, "status": None, "state": "unrelated"}
            elif repeats["status"][r["status"]] > 1:
                r = {"goal": r["goal"], "status": None, "state": "unclear"}
            db.execute(
                "INSERT INTO discovered_links VALUES(?,?,?,?,?,?)",
                (
                    key,
                    r["goal"],
                    r["status"],
                    r["state"],
                    proof,
                    pool.evidence(pool.projects[key], r),
                ),
            )
        db.execute("UPDATE morning_demo SET revision=revision+1 WHERE id=1")
    return True


def questions(db, at, *, retain=False):
    from . import continuity

    pool, links, _ = resolved(db, at, retain=retain)
    out = []
    asked = False
    hidden = continuity._hidden(db)
    for project, goal, note, state in sorted(links, key=lambda x: x[1]["until"]):
        window = conversation_plan.timing(db, goal) if "quote" in goal else goal
        if not retain and at.isoformat() >= window["until"]:
            continue
        if state == "unclear":
            # Ask only if a real next step is waiting on the answer.
            if asked or "personal-" + goal["id"] in hidden:
                continue
            options = _activity(pool, project, goal, note, state, links)
            cached = continuity._checked(db, *options)
            pair = json.loads(cached[0]) if cached else {}
            if not pair or not personal_match.valid(goal["text"], options[2], pair):
                continue
            deadline = datetime.fromisoformat(min(options[1]["until"], window["until"]))
            minutes = pool.notes[pair["technique"]]["minutes"]
            if at + timedelta(minutes=minutes + personal_timing.BUFFER) > deadline:
                continue
            asked = True
        target = dict(
            project,
            linked_idea="personal-" + goal["id"],
            discovery_state=state,
            intention=fingerprint(goal),
        )
        out.append((target, [note] if note else []))
    return out


_INVENTORY = re.compile(
    r"\b(?:I (?:have|own|brought|packed|found|bought|saved|kept|got)|I['’]ve (?:got|saved|kept|bought)|"
    r"on hand|in my|available|supplies|inventory|on my)\b",
    re.IGNORECASE,
)


def _candidates(pool, goal, links):
    status = {n["id"] for _, _, n, _ in links if n}
    ungrouped = []
    for note in pool.notes.values():
        if note["id"] in status:
            continue
        if "minutes" in note:
            if type(note["minutes"]) is not int or not 0 < note["minutes"] <= 1440:
                continue
            role = "technique"
        elif _INVENTORY.search(note["text"]):
            role = "material"
        else:
            continue
        ungrouped.append(dict(note, role=role))
    return personal_match.candidates(goal["text"], ungrouped)


def _activity(pool, project, goal, note, state, links):
    task = dict(
        goal,
        discovery_state=state,
        status=note,
        until=min(goal["until"], project["until"]),
    )
    return "personal-" + goal["id"], task, _candidates(pool, task, links)


def activities(db, at, hidden):
    pool, links, _ = resolved(db, at)
    snapshots = []
    for project, goal, note, state in links:
        key = "personal-" + goal["id"]
        if state not in ("pending", "unclear") or key in hidden:
            continue
        option = _activity(pool, project, goal, note, state, links)
        if option[2]:
            snapshots.append(option)
    return snapshots
