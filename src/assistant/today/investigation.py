"""Opt-in investigations on the stepped fictional day.

An active owner goal, a current Knowledge snapshot and a separate, explicit
search grant are distinct. Reading Today only revalidates the saved evidence.
"""

import json
import re
import sqlite3
from contextlib import closing
from dataclasses import asdict, dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Literal

from . import (
    conversation_plan,
    decision_notes,
    demo_profiles,
    discovery_links,
    investigate,
    investigation_decision,
    investigation_evidence,
    investigation_practice,
    public_study,
    task_updates,
)
from .contract import Record
from .findings import Finding, Source, WebNote, fingerprint
from .investigation_topics import TOPICS

FIXTURE = Path(__file__).with_name("mira_investigation.json")
KIND = "investigation"


@dataclass(frozen=True)
class Scope:
    day: date
    goal: dict
    notes: list[dict]

    @property
    def key(self):
        return "project-" + self.goal["id"]

    @property
    def proof(self):
        return fingerprint([self.day.isoformat(), self.goal, self.notes])

    @property
    def storage(self):
        # The original single investigation has a separate public-search grant.
        if "series" in self.goal or "discovery_state" in self.goal:
            return KIND + ":" + self.key
        return KIND

    @property
    def inputs(self):
        # A new day changes the display version. Unchanged scoped evidence can
        # reuse the same local review, which contains only indices or a question.
        if self.storage == KIND:
            return self.proof
        return fingerprint([self.goal, self.notes])

    def cached(self, db):
        row = db.execute(
            """SELECT result FROM week_work
            WHERE kind=? AND day<=? AND input_hash=? ORDER BY day DESC LIMIT 1""",
            (self.storage, self.day.isoformat(), self.inputs),
        ).fetchone()
        return row[0] if row else None

    def save(self, db, payload):
        db.execute(
            "INSERT OR REPLACE INTO week_work VALUES(?,?,?,?)",
            (self.day.isoformat(), self.storage, self.inputs, payload),
        )

    @property
    def texts(self):
        return [n["text"] for n in self.notes]


class Review(Record):
    topic: str
    catalog_hash: str
    note: WebNote
    links: list[Source]
    support: list[int]


class LocalReview(Record):
    """References into the approved snapshot. Never save an inferred completion."""

    record: Literal["answer", "question"]
    support: list[int]
    question: str | None

    def valid(self, scope: Scope) -> bool:
        if len(set(self.support)) != len(self.support) or any(
            not 0 <= i < len(scope.notes) for i in self.support
        ):
            return False
        if self.record == "answer":
            return self.question is None and len(self.support) == 1
        return bool(
            investigate._short(self.question, 300)
            and self.question.endswith("?")
            and self.question.count("?") == 1
        )

    def finding(self, scope: Scope) -> Finding | None:
        if not self.valid(scope):
            return None
        goal = scope.goal
        selected = [scope.notes[i] for i in self.support]
        point = self.question
        if point is None:
            # Do not truncate a qualification, e.g. "except the last two".
            text = selected[0]["text"]
            point = (
                f"“{text}”"
                if len(text) <= 180
                else "See the entry in " + selected[0]["space"]
            )
        return Finding(
            id=scope.key,
            kind=KIND,
            linked_key=goal.get("linked_idea"),
            progress_question=goal.get("discovery_state") == "unclear",
            record=self.record,
            version=fingerprint([scope.proof, self.model_dump()]),
            summary=goal["title"] + " · " + point,
            expires_at=min(
                goal["until"],
                datetime.combine(scope.day + timedelta(days=1), time.min).isoformat(),
            ),
            sources=[
                Source(
                    title="Progress check" if goal.get("quote") else "Your question",
                    text=goal["text"],
                ),
                *[
                    Source(title=n["space"], text=n["text"], published=n["available"])
                    for n in selected
                ],
                *(
                    [
                        Source(
                            title="Your conversation",
                            text=goal["quote"],
                            published=goal["available"],
                        )
                    ]
                    if goal.get("quote")
                    else []
                ),
            ],
        )


def _open(db):
    from . import continuity, week

    if not (
        decision_notes._profile(db)
        and week.enabled(db)
        and continuity.discovery_enabled(db)
    ):
        return None
    row = db.execute("SELECT revision,progress FROM morning_demo WHERE id=1").fetchone()
    if row is None:
        return None
    offset = json.loads(row[1]).get("offset", 0)
    day = week.FIRST + timedelta(days=offset)
    if day == week.MISSED or not week.FIRST <= day <= week.LAST:
        return None
    from .morning import MOMENTS

    now = time.fromisoformat(MOMENTS[json.loads(row[1]).get("moment", 0)])
    return row[0], datetime.combine(day, now)


def seed(db, at):
    """Add this experiment once, without overwriting an edited or withdrawn source."""
    if db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='trigger' AND name='expire_projects_DELETE'"
    ).fetchone():
        return
    profile = demo_profiles.identity(db)
    data = (
        json.loads(FIXTURE.read_text())
        if profile == demo_profiles.DEFAULT
        else demo_profiles.section(profile, "projects")
    )
    notes = data.pop("notes")
    if data.get("discover_links") is True:
        if notes:
            raise ValueError("Discovered projects use the shared Knowledge pool.")
        discovery_links.install(db)
        if data.get("conversation") is True:
            if data["goals"]:
                raise ValueError("A conversation cannot supply prepared questions.")
            conversation_plan.install(db)
    decision_notes.add_fixture_notes(db, notes)
    data["catalog"] = {
        n["id"]: {
            "series": n["series"],
            "available": n["available"],
            "approved": n["approved"],
        }
        for n in notes
    }
    db.execute("INSERT INTO week_sources VALUES (?, ?, 1)", (KIND, json.dumps(data)))
    decision_notes.sync(db, at)
    for op in ("DELETE", "UPDATE OF approved,digest,available,space_id"):
        db.execute(f"""CREATE TRIGGER expire_projects_{op.split()[0]} AFTER {op} ON decision_notes
        WHEN EXISTS(SELECT 1 FROM week_sources, json_each(material,'$.catalog')
           WHERE week_sources.kind='investigation' AND json_each.key=OLD.id)
        BEGIN DELETE FROM week_work WHERE kind='investigation' OR kind IN (
            SELECT 'investigation:project-' || json_extract(g.value,'$.id')
            FROM week_sources w, json_each(w.material,'$.goals') g,
                 json_each(g.value,'$.series') s, json_each(w.material,'$.catalog') n
            WHERE w.kind='investigation' AND n.key=OLD.id
              AND json_extract(n.value,'$.series')=s.value);
            UPDATE morning_demo SET revision=revision+1 WHERE id=1;
        END""")
    # The week cache already handles legacy records whose kind matches their
    # source. Invalidate scoped entries only for the grants that changed.
    db.execute("""CREATE TRIGGER expire_scoped_delete AFTER DELETE ON week_sources
        WHEN OLD.kind='investigation'
        BEGIN DELETE FROM week_work WHERE kind GLOB 'investigation:*'; END""")
    db.execute("""CREATE TRIGGER expire_scoped_update AFTER UPDATE ON week_sources
        WHEN OLD.kind='investigation'
        BEGIN DELETE FROM week_work WHERE kind GLOB 'investigation:*' AND (
            NEW.kind!='investigation' OR NEW.allowed=0 OR kind IN (
                SELECT 'investigation:project-' || json_extract(g.value,'$.id')
                FROM json_each(OLD.material,'$.goals') g
                WHERE g.value NOT IN (SELECT value FROM json_each(NEW.material,'$.goals'))
                   OR EXISTS (
                     SELECT key,value FROM json_each(OLD.material,'$.catalog')
                     WHERE json_extract(value,'$.series') IN
                        (SELECT value FROM json_each(g.value,'$.series'))
                     EXCEPT SELECT key,value FROM json_each(NEW.material,'$.catalog')
                   )
            ));
        END""")
    db.execute("UPDATE morning_demo SET revision=revision+1 WHERE id=1")


def _scopes(db, at, *, retain=False) -> list[Scope]:
    if discovery_links.installed(db):
        return [
            Scope(at.date(), goal, notes)
            for goal, notes in discovery_links.questions(db, at, retain=retain)
        ]
    row = db.execute(
        "SELECT material FROM week_sources WHERE kind=? AND allowed=1", (KIND,)
    ).fetchone()
    if not row:
        return []
    data = json.loads(row[0])
    stamp = at.isoformat()
    goals = [
        g
        for g in data["goals"]
        if g["approved"] is True
        and g["author"] == "owner"
        and g["available"] <= stamp < g["until"]
    ]
    # Never assign an ambiguous shared pool of notes to several projects.
    scoped = any("series" in g for g in data["goals"])
    if (len(goals) > 1 or scoped) and any("series" not in g for g in goals):
        return []
    declined = {r[0] for r in db.execute("SELECT finding_id FROM research_declined")}
    notes = decision_notes.read(db, at)
    scopes = []
    keys = [g["id"] for g in goals]
    links = [g.get("linked_idea") for g in goals]
    for goal in goals:
        if (
            not investigate._short(goal["id"], 90)
            or not investigate._short(goal["title"], 90)
            or keys.count(goal["id"]) != 1
            or (goal.get("linked_idea") and links.count(goal["linked_idea"]) != 1)
            or "project-" + goal["id"] in declined
        ):
            continue
        if scope := _resolve(at, goal, data["catalog"], notes):
            scopes.append(scope)
    return scopes


def _resolve(at, goal, catalog, notes):
    selected = goal.get("series")
    if "series" in goal and (
        not isinstance(selected, list)
        or not selected
        or any(not isinstance(s, str) or not s for s in selected)
        or not set(selected).issubset(n["series"] for n in catalog.values())
    ):
        return None
    # Resolve revision order before permission checks. Never resurrect an
    # older note if a correction is private, edited, moved or deleted.
    newest = {}
    for k, meta in catalog.items():
        when, series = meta["available"], meta["series"]
        if when <= at.isoformat() and (selected is None or series in selected):
            old = newest.get(series)
            if not old or when > old[0]:
                newest[series] = (when, k)
            elif when == old[0]:
                return None
    live = {k for _, k in newest.values() if catalog[k]["approved"] is True}
    current = [n for n in notes if n["id"] in live]
    if len(current) != len(live):
        return None
    return Scope(at.date(), goal, current)


def _scope(db, at, key=None):
    matches = [s for s in _scopes(db, at) if key is None or s.key == key]
    return matches[0] if len(matches) == 1 else None


def _snapshot(db, key=None):
    if opening := _open(db):
        revision, at = opening
        if scope := _scope(db, at, key):
            return revision, scope
    return None


def forget(db):
    cleared = task_updates.clear(db)
    if conversation_plan.installed(db):
        cleared |= bool(db.execute("DELETE FROM conversation_work").rowcount)
        db.execute("DELETE FROM discovered_links")
        db.execute("DELETE FROM personal_work")
    if (
        db.execute(
            "DELETE FROM week_work WHERE kind=? OR kind GLOB 'investigation:*'", (KIND,)
        ).rowcount
        or cleared
    ):
        db.execute("UPDATE morning_demo SET revision=revision+1 WHERE id=1")


def _support(scope, topic, decision):
    # Keep helpful materials alongside the selected note. Unrelated notes
    # still participate in the local check for corrections and counterexamples.
    terms = investigate._terms(scope.goal["text"] + " " + topic.focus)
    return [
        i
        for i, n in enumerate(scope.texts)
        if i in decision.evidence or len(investigate._terms(n) & terms) >= 2
    ]


def _prepare_local(db, at, model):
    """Check each task in isolation. A superseded check cannot publish a stale answer."""
    with db:
        db.execute("BEGIN")
        pending = _scopes(db, at)
    outcomes = set()
    for scope in pending:
        with db:
            db.execute("BEGIN IMMEDIATE")
            opening = _open(db)
            if not opening or opening[1] != at:
                return "changed"
            if _scope(db, at, scope.key) != scope:
                outcomes.add("changed")
                continue
            if _project(db, scope):
                outcomes.add("current")
                continue
            state = scope.goal.get("discovery_state")
            if state:
                # The status was checked during discovery. Missing evidence
                # cannot say whether the owner finished the task.
                ask = state == "unclear"
                question = (
                    re.sub(r"^(Have|Did) I\b", r"\1 you", scope.goal["text"])
                    if ask
                    else None
                )
                review = LocalReview(
                    record="question" if ask else "answer",
                    support=[] if ask else [0],
                    question=question,
                )
                if review.valid(scope):
                    scope.save(db, review.model_dump_json())
                    db.execute("UPDATE morning_demo SET revision=revision+1 WHERE id=1")
                    outcomes.add("ask" if ask else "local")
                continue
        decision = investigation_decision.decide(
            scope.goal["text"],
            scope.texts,
            {k: t.label for k, t in TOPICS.items()},
            model=model,
        )
        with db:
            db.execute("BEGIN IMMEDIATE")
            if _snapshot(db, scope.key) != (opening[0], scope):
                outcomes.add("changed")
                continue
            if decision.action == "research":
                outcomes.add("needs permission")
                continue
            if decision.action not in ("local", "ask"):
                continue
            review = LocalReview(
                record="answer" if decision.action == "local" else "question",
                support=list(decision.evidence),
                question=decision.question,
            )
            if not review.valid(scope):
                continue
            scope.save(db, review.model_dump_json())
            db.execute("UPDATE morning_demo SET revision=revision+1 WHERE id=1")
            outcomes.add(decision.action)
    return next(
        (
            status
            for status in ("changed", "ask", "local", "needs permission", "current")
            if status in outcomes
        ),
        "skip",
    )


def prepare(
    path: Path,
    *,
    model: str | None = None,
    allow_public_search: bool = False,
    publish_local: bool = False,
    forget_only: bool = False,
    report=print,
) -> str:
    """Only explicit local preparation may fan out to independent goals."""
    if publish_local and allow_public_search:
        raise ValueError("Choose either local preparation or public research.")
    with closing(sqlite3.connect(path)) as db:
        db.row_factory = sqlite3.Row
        with db:
            db.execute("BEGIN IMMEDIATE")
            if forget_only:
                if decision_notes._profile(db) and decision_notes._exists(
                    db, "week_work"
                ):
                    forget(db)
                    return "forgotten"
                return "skip"
            opening = _open(db)
            if not opening:
                return "skip"
            seed(db, opening[1])
            if not publish_local:
                scope = _scope(db, opening[1])
                if not scope or scope.storage != KIND:
                    return "skip"
                if task_updates.current(db, scope):
                    return "current"
                # A failed authorized refresh must not leave superseded advice
                # visible. Local assessment never removes a prepared web result.
                if (
                    allow_public_search
                    and db.execute(
                        "DELETE FROM week_work WHERE kind=? AND day=?",
                        (KIND, scope.day.isoformat()),
                    ).rowcount
                ):
                    db.execute("UPDATE morning_demo SET revision=revision+1 WHERE id=1")
                snapshot = _snapshot(db)
        if publish_local:
            if discovery_links.installed(db):
                from . import continuity

                if not discovery_links.prepare(db, opening[1], model):
                    return "changed"
                with db:
                    db.execute("BEGIN IMMEDIATE")
                    if not (current := _open(db)) or current[1] != opening[1]:
                        return "changed"
                    task_updates.retire(db, opening[1])
                continuity.prepare(path, opening[1], model=model)
            return _prepare_local(db, opening[1], model)
        if not snapshot:
            return "skip"
        _, scope = snapshot
        goal = scope.goal["text"]
        decision = investigation_decision.decide(
            goal, scope.texts, {k: t.label for k, t in TOPICS.items()}, model=model
        )

        def allowed():
            return _snapshot(db) == snapshot

        if not allowed():
            return "changed"
        if decision.action != "research":
            if decision.action == "ask" and decision.question:
                report(decision.question)
            if decision.action == "local":
                for i in decision.evidence:
                    report("Local source · " + scope.notes[i]["space"])
            return decision.action
        if not allow_public_search:
            return "needs permission"
        topic = TOPICS.get(decision.topic)
        if not topic:
            return "skip"
        support = _support(scope, topic, decision)
        pages = public_study.read_topic(topic, allowed, report)
        if not allowed():
            return "changed"
        local = [scope.texts[i] for i in support]
        result = investigation_evidence.synthesize(
            topic, goal, local, pages, model=model
        )
        if not result or not investigation_evidence.valid_review(
            topic, goal, local, *result
        ):
            return "insufficient evidence"
        review = Review(
            topic=decision.topic,
            catalog_hash=fingerprint(asdict(topic)),
            note=result[0],
            links=result[1],
            support=support,
        )
        with db:
            db.execute("BEGIN IMMEDIATE")
            if not allowed():
                return "changed"
            scope.save(db, review.model_dump_json())
            db.execute("UPDATE morning_demo SET revision=revision+1 WHERE id=1")
        return "saved"


def projects(db, at: datetime) -> list[Finding]:
    """No model calls, network or writes when reading a prepared result."""
    opening = _open(db)
    if not opening or opening[1].date() != at.date():
        return []
    return [item for scope in _scopes(db, at) if (item := _project(db, scope))]


def project(db, at: datetime) -> Finding | None:
    """Compatibility for callers that expect one unambiguous investigation."""
    results = projects(db, at)
    return results[0] if len(results) == 1 else None


def _project(db, scope):
    if kept := task_updates.current(db, scope):
        return kept
    raw = scope.cached(db)
    if not raw:
        return None
    try:
        if isinstance(payload := json.loads(raw), dict) and "record" in payload:
            return LocalReview.model_validate(payload).finding(scope)
        if scope.storage != KIND:
            return None
        review = Review.model_validate_json(raw)
        age = (date.today() - date.fromisoformat(review.note.checked_on)).days
    except (ValueError, TypeError):
        return None
    topic = TOPICS.get(review.topic)
    if (
        not topic
        or not 0 <= age < 7
        or fingerprint(asdict(topic)) != review.catalog_hash
        or review.support != sorted(set(review.support))
        or any(not 0 <= i < len(scope.notes) for i in review.support)
    ):
        return None
    notes = [scope.notes[i] for i in review.support]
    goal = scope.goal
    texts = [n["text"] for n in notes]
    if not investigation_evidence.valid_review(
        topic, goal["text"], texts, review.note, review.links
    ):
        return None
    trial = investigation_practice.prepare(
        review.topic, goal["text"], texts, review.note, review.links
    )
    # Lead with the specific, reversible first move when it names the
    # material. Keep the source wording and the model's suggestion separate.
    summary = review.note.next_step
    if trial:
        first = trial.start.partition(". ")[0].rstrip(".") + "."
        material = investigate._terms(" ".join(texts))
        if len(first) < len(summary) and len(investigate._terms(first) & material) >= 2:
            summary = first
    return Finding(
        id=scope.key,
        kind=KIND,
        version=fingerprint([scope.proof, raw, trial.model_dump() if trial else None]),
        summary=goal["title"] + " · " + summary,
        web=review.note,
        practice=trial,
        expires_at=min(
            goal["until"],
            datetime.combine(scope.day + timedelta(days=1), time.min).isoformat(),
        ),
        sources=[
            Source(title="Your goal", text=goal["text"]),
            *[Source(title=n["space"], text=n["text"]) for n in notes],
            *review.links,
        ],
    )
