"""Application-owned proposals. A preview never changes the profile.

Only a short-lived review token can authorize an apply; check the exact input
revision and the complete selection again in one database transaction.
"""

import sqlite3
import threading
from dataclasses import dataclass
from time import monotonic
from uuid import uuid4

from assistant import owner
from assistant.spaces import store as spaces
from assistant.today import daily

from . import extract, portrait, reflection, store


def ensure(db):
    db.execute("""CREATE TABLE IF NOT EXISTS portrait_sources(
        owner_id TEXT, thread_id TEXT, entry_id INTEGER, start INTEGER, stop INTEGER,
        PRIMARY KEY(owner_id,entry_id,start,stop))""")
    db.execute("""CREATE TABLE IF NOT EXISTS portrait_reviews(
        thread_id TEXT PRIMARY KEY)""")
    db.execute("""CREATE TRIGGER IF NOT EXISTS portrait_forget AFTER DELETE ON owner_notes BEGIN
        DELETE FROM portrait_sources WHERE owner_id=OLD.id; END""")
    db.execute("""CREATE TRIGGER IF NOT EXISTS portrait_correct AFTER UPDATE OF revision ON owner_notes BEGIN
        DELETE FROM portrait_sources WHERE owner_id=OLD.id; END""")


def evidence(db, ident):
    if not store.exists(db, "portrait_sources"):
        return []
    return [
        r[0]
        for r in db.execute(
            """SELECT substr(json_extract(e.payload,'$.text'),p.start+1,p.stop-p.start)
        FROM portrait_sources p JOIN thread_entries e ON p.entry_id=e.id AND p.thread_id=e.thread_id
        JOIN conversations c ON c.thread_id=e.thread_id
        WHERE p.owner_id=? AND e.kind='user' AND c.status!='deleted' ORDER BY e.id,p.start""",
            (ident,),
        )
    ]


def record(db, ident, thread, parts):
    for s in parts:
        if not s.entry:
            continue
        db.execute(
            "INSERT OR IGNORE INTO portrait_sources VALUES(?,?,?,?,?)",
            (ident, thread, s.entry, s.start, s.end),
        )


def _groups(ctx, ideas):
    areas = {name.casefold(): (sid, name, state) for sid, name, state in ctx.areas}
    groups = {}
    for ident, (_, _, parts, area) in sorted(
        ideas.items(), key=lambda pair: pair[1][0] != "project"
    ):
        if not area:
            continue
        if any(
            s.saved and any(s.saved == n[0] and n[3] for n in ctx.current)
            for s in parts
        ):
            continue
        area = " ".join(area.split()).strip(" .")
        if not spaces.name_of(area) or len(area.split()) > 5:
            continue
        # Reuse a same-named or unambiguous equivalent active Space.
        key = area.casefold()
        if key not in areas:
            matches = [
                k
                for k in areas
                if portrait.words(area) and portrait.words(k) == portrait.words(area)
            ]
            if len(matches) == 1:
                key = matches[0]
        existing = areas.get(key)
        if existing:
            _sid, area, state = existing
            if state != "active":
                continue
        if key not in groups and len(groups) >= 1:
            continue
        group = groups.setdefault(
            key,
            {
                "id": f"space-{existing[0]}" if existing else "new-" + uuid4().hex,
                "name": area,
                "description": "",
                "ideas": [],
                "existing": bool(existing),
            },
        )
        group["ideas"].append(ident)
    return {s["id"]: s for s in groups.values()}


@dataclass
class Plan:
    context: portrait.Context
    ideas: dict
    spaces: dict
    rebuild: bool
    expires: float


class Reviews:
    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()
        self.plans = {}

    def preview(self, thread="", revision=0):
        rebuild = not thread
        with daily.connect(self.path) as db:
            ctx = portrait.context(db, thread, revision, rebuild=rebuild)
        proposed, limited = portrait.build(ctx)
        items = {}
        public = []
        updated = set()
        for kind, text, parts, area in proposed:
            prior = [s for s in parts if s.saved]
            if len(prior) > 1 or (prior and prior[0].saved in updated):
                limited = True
                continue
            if prior and owner._key(prior[0].text.rstrip(".!")) == owner._key(
                text.rstrip(".!")
            ):
                # Punctuation-only rewrites should never look like a new fact.
                text = prior[0].text
            ident = uuid4().hex
            idea = {
                "id": ident,
                "kind": kind,
                "text": text,
                "evidence": list(dict.fromkeys(s.text for s in parts)),
            }
            if prior:
                updated.add(prior[0].saved)
                idea["previous"] = prior[0].text
            items[ident] = (kind, text, parts, area)
            public.append(idea)
        groups = _groups(ctx, items)
        if rebuild:
            linkable = {idea for group in groups.values() for idea in group["ideas"]}
            public = [
                idea
                for idea in public
                if idea["id"] in linkable or idea.get("previous") != idea["text"]
            ]
            items = {idea["id"]: items[idea["id"]] for idea in public}
        token = uuid4().hex
        with self.lock:
            # One active preview per task. Retrying invalidates the old form.
            self.plans = {
                k: p
                for k, p in self.plans.items()
                if p.expires > monotonic() and p.rebuild != rebuild
            }
            self.plans[token] = Plan(ctx, items, groups, rebuild, monotonic() + 1800)
        return {
            "token": token,
            "ideas": public,
            "spaces": list(groups.values()),
            "limited": limited,
        }

    def apply(self, body, thread="", revision=0):
        with self.lock:
            plan = self.plans.get(body.token)
            if (
                not plan
                or plan.expires <= monotonic()
                or plan.rebuild != bool(not thread)
                or (
                    thread
                    and (
                        thread != plan.context.thread
                        or revision != plan.context.revision
                    )
                )
            ):
                raise LookupError
            with owner._lock, store.write(self.path) as db:
                if plan.context != portrait.context(
                    db, thread, revision, rebuild=plan.rebuild
                ):
                    raise LookupError
                self._commit(
                    db,
                    plan,
                    {item.id: item.text.strip() for item in body.ideas},
                    {item.id: item.name.strip() for item in body.spaces},
                    len(body.ideas),
                    len(body.spaces),
                )
            self.plans.clear()

    @staticmethod
    def _commit(db, plan, chosen, groups, count, group_count):
        if (
            len(chosen) != count
            or len(groups) != group_count
            or not chosen.keys() <= plan.ideas.keys()
            or not groups.keys() <= plan.spaces.keys()
            or len(set(map(owner._key, chosen.values()))) != len(chosen)
        ):
            raise ValueError
        ensure(db)
        thread = plan.context.thread
        if thread:
            db.execute("INSERT OR IGNORE INTO portrait_reviews VALUES(?)", (thread,))
        saved = {n["id"]: n for n in store.approved(db)}
        known = {owner._key(n["text"]): n["id"] for n in saved.values()}
        destinations = {}
        for key, (kind, _, parts, _) in plan.ideas.items():
            if key not in chosen:
                # The user explicitly left these suggestions out. Do not put
                # them back in the next background pass.
                for part in parts:
                    if part.entry:
                        reflection.exclude(db, thread, part.entry, part.start, part.end)
                continue
            text = owner._wording({"kind": kind}, {"text": chosen[key]})
            if kind != "name" and (extract.sensitive(text) or extract.declines(text)):
                raise ValueError
            prior = next((s.saved for s in parts if s.saved), None)
            ident = prior or known.get(owner._key(text))
            if prior and saved[prior]["text"] != text:
                before = saved[prior]
                refs = list(
                    db.execute(
                        "SELECT * FROM portrait_sources WHERE owner_id=?", (prior,)
                    )
                )
                store.change(db, before, text, undo=False)
                for ref in refs:
                    db.execute(
                        "INSERT OR IGNORE INTO portrait_sources VALUES(?,?,?,?,?)",
                        tuple(ref),
                    )
                if not refs and before["source"] and before["turn_id"]:
                    old = store.source(db, before["thread_id"], before["turn_id"])
                    if old and before["source"] in old["text"]:
                        begin = old["text"].index(before["source"])
                        db.execute(
                            "INSERT OR IGNORE INTO portrait_sources VALUES(?,?,?,?,?)",
                            (
                                prior,
                                before["thread_id"],
                                old["id"],
                                begin,
                                begin + len(before["source"]),
                            ),
                        )
                db.execute(
                    "UPDATE owner_notes SET kind=?,approval='confirmed' WHERE id=?",
                    (kind, prior),
                )
            elif not ident:
                part = parts[0]
                passage = store.source(db, thread, part.turn)
                if not passage:
                    raise LookupError
                ident = store.persist(
                    db,
                    {
                        "id": "owner-" + uuid4().hex,
                        "kind": kind,
                        "text": text,
                        "observed_at": passage["created_at"],
                        "thread_id": thread,
                        "turn_id": part.turn,
                        "source": "",
                        "approval": "confirmed",
                        "confidence": "proposed",
                    },
                    text,
                )
            destinations[key] = ident
            for part in parts:
                if part.entry:
                    reflection.exclude(db, thread, part.entry, part.start, part.end)
            record(db, ident, thread, parts)
        latest = {n["id"]: n for n in store.approved(db)}
        for key, name in groups.items():
            proposal = plan.spaces[key]
            links = [destinations[i] for i in proposal["ideas"] if i in destinations]
            if not links or not spaces.name_of(name) or extract.sensitive(name):
                raise ValueError
            if proposal["existing"]:
                if name != proposal["name"]:
                    raise LookupError
                space_id = key
            else:
                stamp = spaces._now()
                try:
                    sid = db.execute(
                        """INSERT INTO spaces(name,name_key,description,state,made_at,changed_at)
                                VALUES(?,?,?,'active',?,?) RETURNING id""",
                        (name, name.casefold(), proposal["description"], stamp, stamp),
                    ).fetchone()[0]
                except sqlite3.IntegrityError as exc:
                    raise ValueError from exc
                space_id = f"space-{sid}"
            for dest in links:
                store.link(db, latest[dest], space_id)
