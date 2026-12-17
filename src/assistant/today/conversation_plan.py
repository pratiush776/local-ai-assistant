"""Turn permitted chat into reversible proposals in the local fictional week.

The status question is our interpretation. Preserve the speaker's exact words
separately. A model can nominate work, never grant reminders or schedule it.
"""

import json
import re
from datetime import datetime, time, timedelta

from . import decision_notes, demo_profiles, investigate
from .findings import fingerprint


def installed(db):
    return decision_notes._exists(db, "conversation_work")


def install(db):
    db.execute("""CREATE TABLE conversation_work (
        id INTEGER PRIMARY KEY CHECK(id=1), proof TEXT NOT NULL, result TEXT NOT NULL)""")
    db.execute("""CREATE TRIGGER clear_conversation AFTER UPDATE OF context ON morning_demo
        BEGIN DELETE FROM conversation_work; DELETE FROM personal_work; END""")
    for operation in ("DELETE", "UPDATE"):
        db.execute(f"""CREATE TRIGGER clear_conversation_{operation} AFTER {operation} ON week_sources
            WHEN OLD.kind IN ('investigation','personal') BEGIN
            DELETE FROM conversation_work;
            DELETE FROM discovered_links;
            DELETE FROM personal_work;
            DELETE FROM week_work WHERE kind GLOB 'investigation:*';
            END""")


def _messages(db, at):
    grants = db.execute("""SELECT count(*) FROM week_sources WHERE
        kind IN ('personal','investigation') AND allowed=1
        AND json_extract(material,'$.conversation')=1
        AND json_extract(material,'$.discover_links')=1""").fetchone()[0]
    profile = demo_profiles.identity(db)
    if grants != 2 or profile not in demo_profiles.PACKS:
        return None
    # A modified, missing or newly inserted turn could reverse the meaning
    # of the earlier chat. Never extract from a silently truncated thread.
    original = demo_profiles.section(profile, "morning")["messages"]
    current = json.loads(
        db.execute("SELECT context FROM morning_demo WHERE id=1").fetchone()[0]
    ).get("messages")
    if current != original:
        return None
    return sorted(
        (m for m in current if m.get("approved") is True and m["at"] <= at.isoformat()),
        key=lambda m: m["at"],
    )


def _spans(messages, selected):
    """Persist only source offsets and an independently checked action."""
    from . import conversation_intents

    if not isinstance(selected, list) or len(selected) > 2:
        return None
    by_id = {m["id"]: m for m in messages if m["author"] == "owner"}
    spans = []
    for candidate in selected:
        if not isinstance(candidate, dict):
            return None
        key, quote, action = (
            candidate.get(k) for k in ("message_id", "quote", "action")
        )
        if (
            not isinstance(key, str)
            or key not in by_id
            or not investigate._short(quote, 400)
            or not investigate._short(action, 160)
            or conversation_intents._quote(by_id[key]["text"], action) != quote
        ):
            return None
        start = by_id[key]["text"].index(quote)
        spans.append([key, start, start + len(quote), action])
    return spans


def prepare(db, at, model):
    """Do not take a writer lock for inference or publish a stale batch."""
    from . import conversation_intents, investigation

    with db:
        db.execute("BEGIN")
        opening = investigation._open(db)
        messages = _messages(db, at)
        if not opening or opening[1] != at or messages is None:
            return False
        proof = fingerprint(messages)
        if db.execute(
            "SELECT 1 FROM conversation_work WHERE proof=?", (proof,)
        ).fetchone():
            return True
    selected = conversation_intents.discover(messages, model=model)
    if selected is None or (spans := _spans(messages, selected)) is None:
        return False
    with db:
        db.execute("BEGIN IMMEDIATE")
        if investigation._open(db) != opening or _messages(db, at) != messages:
            return False
        db.execute(
            "INSERT OR REPLACE INTO conversation_work VALUES(1,?,?)",
            (proof, json.dumps(spans)),
        )
        db.execute("UPDATE morning_demo SET revision=revision+1 WHERE id=1")
    return True


def _title(action):
    # Keep the complete action in the question even when a card uses a short noun phrase.
    _, _, obj = action.partition(" ")
    obj = re.split(
        r"\s+(?:for|at|on|by|into|onto|to|before|after|with)\s+",
        obj,
        maxsplit=1,
        flags=re.IGNORECASE,
    )[0]
    obj = re.sub(
        r"^(?:the|a|an|my|both|all|one|two|three|four|five|six|seven|eight|nine|ten|\d+)\s+",
        "",
        obj,
        flags=re.IGNORECASE,
    )
    title = obj if len(obj.split()) >= 2 and len(obj) <= 70 else action
    return title[0].upper() + title[1:]


def _occasion(db, action):
    """A single named event gives a useful boundary, never a new calendar entry."""
    words = investigate._terms(action)
    candidates = []
    for name, stamp in db.execute("SELECT title,start FROM events WHERE origin='demo'"):
        shared = words & investigate._terms(name)
        if len(shared) >= 2:
            candidates.append((len(shared), stamp, name))
    candidates.sort(reverse=True)
    if not candidates or (len(candidates) > 1 and candidates[0][0] == candidates[1][0]):
        return None
    _, stamp, name = candidates[0]
    return {"title": name, "start": stamp}


def records(db, at, *, retain=False):
    """Read just the current checkpoint. During clock changes, keep undo
    for unchanged tasks until the newly eligible messages have been read."""
    from . import week

    messages = _messages(db, at)
    row = db.execute("SELECT proof,result FROM conversation_work").fetchone()
    if messages is None or not row or (not retain and row[0] != fingerprint(messages)):
        return None
    sources = {m["id"]: m for m in messages if m["author"] == "owner"}
    projects, goals = {}, {}
    end = datetime.combine(week.LAST + timedelta(days=1), time.min).isoformat()
    for key, start, stop, action in json.loads(row[1]):
        if key not in sources:
            continue
        source = sources[key]
        quote = source["text"][start:stop]
        if not quote or not action:
            continue
        ref = fingerprint([key, quote, action.casefold()])[:20]
        common = {
            "id": ref,
            "author": "owner",
            "available": source["at"],
            "until": end,
            "message_id": key,
            "quote": quote,
        }
        goals[ref] = {**common, "text": "I want to " + action + ".", "invite": False}
        projects[ref] = {
            **common,
            "title": _title(action),
            "text": "Did I " + action + "?",
        }
    return projects, goals


def timing(db, goal):
    """Calculate against the live event time, independent of cached evidence."""
    event = _occasion(db, goal["text"])
    if not event or event["start"] >= goal["until"]:
        return goal
    return dict(goal, occasion=event, until=event["start"])
