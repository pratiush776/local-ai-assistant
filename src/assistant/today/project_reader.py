"""Read a bounded snapshot of ordinary chat and active Knowledge.

No scheduling, model calls or writes while the caller holds the database.
Only first-person commitments from the chat can nominate work. Knowledge
can support a suggestion, but never create one or authorize an action.
"""

import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path

from assistant import volatile

from . import conversation_intents, fieldwork, investigate
from .findings import fingerprint

# Bound the amount copied on every evidence recheck. Keep a short, contiguous
# tail of owner turns so a later cancellation cannot disappear between slices.
_MAX_TEXT = 600
_MAX_NOTES = 64
_MAX_FILES = 12


def _messages(db, tables):
    if not {"conversations", "thread_entries"} <= tables:
        return []
    # Erasure marks deliberately contain no original words. Exclude the whole
    # source chat, rather than reconstructing an erased fact from that chat.
    erased = (
        "AND NOT EXISTS (SELECT 1 FROM erased_memories x WHERE x.thread_id=e.thread_id)"
        if "erased_memories" in tables
        else ""
    )
    if "meeting_threads" in tables:
        erased += " AND e.thread_id NOT IN (SELECT thread_id FROM meeting_threads)"
    rows = db.execute(
        f"""SELECT e.id,e.thread_id,c.title,e.created_at,e.payload
        FROM thread_entries e JOIN conversations c ON c.thread_id=e.thread_id
        WHERE e.kind='user' AND c.job_id IS NULL
        AND c.status IN ('active','retired','extracting') {erased}
        ORDER BY e.id DESC LIMIT ?""",
        (conversation_intents.RECENT_MESSAGES,),
    )
    messages = []
    for key, thread, title, at, raw in rows:
        payload = json.loads(raw)
        if (
            payload.get("surface") == "private"
            or payload.get("edit")
            or payload.get("animate")
        ):
            continue
        text = payload["text"].strip()
        if not text:
            continue
        if not investigate._short(
            " ".join(text.splitlines()), conversation_intents.RECENT_CHARS
        ):
            # Never shorten a message into a promise the owner retracted at
            # the end. Older work cannot be verified across this gap either.
            break
        messages.append(
            {
                "id": f"chat-{key}",
                "thread": thread,
                "title": title if investigate._short(title, 120) else "Conversation",
                "at": at,
                "author": "owner",
                "approved": True,
                "text": text,
            }
        )
    return messages[::-1]


def _visible(tables, kind, ref):
    """Visible if unfiled or still in at least one active Space."""
    if not {"spaces", "space_links"} <= tables:
        return ""
    return f"""AND (
        NOT EXISTS (SELECT 1 FROM space_links l
                    WHERE l.kind='{kind}' AND l.thing=CAST({ref} AS TEXT))
        OR EXISTS (SELECT 1 FROM space_links l JOIN spaces s ON s.id=l.space_id
                   WHERE l.kind='{kind}' AND l.thing=CAST({ref} AS TEXT) AND s.state='active')
    )"""


def _indexed(db, uploads):
    """Read existing local passages without opening the indexer's write connection.

    The index is keyed by document, not version. Only a completed ingestion
    of this exact version can vouch for its passages during a replacement.
    """
    main = next(
        (
            name
            for _, alias, name in db.execute("PRAGMA database_list")
            if alias == "main"
        ),
        "",
    )
    if not main or not uploads:
        return {}
    path = Path(main).with_name("rag.db")
    if path.is_symlink() or not path.is_file():
        return {}
    ready = {}
    for key, blob in uploads.items():
        latest = db.execute(
            "SELECT status,blob_path FROM ingestion_tasks WHERE doc_id=? ORDER BY id DESC LIMIT 1",
            (key,),
        ).fetchone()
        if (
            latest
            and latest[0] == "done"
            and Path(latest[1]).name.partition(".")[0] == blob
        ):
            ready[key] = ""
    if not ready:
        return {}
    # Never search a default index or create one. Unavailable passages may
    # be picked up by the next preparation.
    try:
        with closing(
            sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0.2)
        ) as index:
            marks = ",".join("?" for _ in ready)
            for key, text in index.execute(
                f"SELECT source,substr(text,1,3600) FROM chunks WHERE source IN ({marks}) ORDER BY rowid",
                tuple(ready),
            ):
                if len(ready[key]) < 3600:
                    ready[key] = (ready[key] + "\n\n" + text).lstrip()[:3600]
    except sqlite3.Error:
        return {}
    return ready


def _notes(db, tables):
    if "memories" in tables:
        # Scope-managed notes have a separate, version-specific grant.
        scoped = (
            "AND NOT EXISTS (SELECT 1 FROM decision_notes n WHERE n.memory_id=m.id)"
            if "decision_notes" in tables
            else ""
        )
        for key, text in db.execute(
            f"""SELECT m.id,m.essence FROM memories m
            WHERE m.points_to IS NULL AND m.source_trace_id NOT LIKE 'decision:%'
            {scoped} {_visible(tables, "memory", "m.id")}
            ORDER BY m.updated_at DESC, m.id DESC LIMIT ?""",
            (_MAX_NOTES,),
        ):
            yield {"id": f"memory-{key}", "title": "Saved memory", "text": text}
    if "documents" in tables:
        # Only current, published versions of owner-imported documents.
        # Never resurrect discarded chats via their generated summaries.
        # The UI's document_texts cache is populated only on first open.
        cached = (
            "(SELECT substr(t.text,1,3600) FROM document_texts t "
            "WHERE t.doc_id=d.doc_id AND t.blob_key=d.blob_key)"
            if "document_texts" in tables
            else "NULL"
        )
        rows = db.execute(
            f"""SELECT d.doc_id,d.display_name,d.blob_key,{cached}
            FROM documents d
            WHERE d.status='active' AND d.origin='upload' {_visible(tables, "file", "d.doc_id")}
            ORDER BY d.updated_at DESC,d.doc_id LIMIT ?""",
            (_MAX_FILES,),
        ).fetchall()
        missing = {key: blob for key, _, blob, text in rows if not text}
        passages = _indexed(db, missing) if "ingestion_tasks" in tables else {}
        for key, title, _, cached_text in rows:
            if text := cached_text or passages.get(key):
                yield {"id": f"file-{key}", "title": title, "text": text}


def snapshot(db: sqlite3.Connection, *, knowledge: bool) -> dict:
    """Caller supplies a regular profile transaction and current permissions."""
    if volatile.current.get() is not None:
        return {"messages": [], "notes": []}
    tables = {
        r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    return {
        "messages": _messages(db, tables),
        "notes": list(_notes(db, tables)) if knowledge else [],
    }


_MINUTES = re.compile(r"(?<![\d.:-])(\d{1,3})[ -](?:min(?:ute)?s?)\b", re.IGNORECASE)


def _guide_minutes(note: dict, text: str) -> int | None:
    """Use an explicit estimate for a matching method, never infer from prose."""
    minutes = note.get("minutes")
    if minutes is None:
        matches = _MINUTES.findall(text)
        if len(matches) != 1 or not any(
            fieldwork._STEP.match(sentence) for sentence in re.split(r"[.!?:]\s+", text)
        ):
            return None
        minutes = int(matches[0])
    return minutes if type(minutes) is int and 1 <= minutes <= 120 else None


def _related(action: str, notes: list[dict]) -> list[dict]:
    """Require direct textual support. Weak topic matches stay in Knowledge."""
    topic = investigate._terms(action) - {
        "make",
        "finish",
        "need",
        "work",
        "start",
        "practice",
        "tomorrow",
        "first",
        "prepare",
        "learn",
        "next",
        *conversation_intents._NUMBERS,
    }
    if not topic:
        return []
    matches = []
    for note in notes:
        if note.get("approved", True) is not True:
            continue
        title = note.get("title") or note.get("space") or "Knowledge"
        if not investigate._short(title, 120) or fieldwork._DIRECTIVE.search(title):
            continue
        # Return a single bounded passage rather than exposing an entire
        # document alongside a suggestion.
        for excerpt in re.split(r"\n\s*\n", note["text"]):
            text = " ".join(excerpt.split())
            if len(text) > _MAX_TEXT:
                cut = text.rfind(". ", 0, _MAX_TEXT)
                text = text[: cut + 1] if cut > 0 else ""
            if (
                not investigate._short(text, _MAX_TEXT)
                or fieldwork._DIRECTIVE.search(text)
                or fieldwork._EXCLUDE.search(text)
                or investigate._NEGATIVE.search(text)
            ):
                continue
            shared = topic & investigate._terms(text)
            if len(shared) < 2 and not (
                len(topic) == 1 and shared and len(next(iter(shared))) >= 5
            ):
                continue
            # A distinct project may share the same tools or technique.
            # Guide duration and steps apply only for a close match.
            score = len(shared) / len(topic)
            minutes = _guide_minutes(note, text) if score >= 0.75 else None
            guide = minutes is not None
            matches.append(
                (
                    score,
                    guide,
                    {
                        "title": title,
                        "text": text,
                        "minutes": minutes,
                    },
                )
            )
    matches.sort(key=lambda item: (item[1], item[0]), reverse=True)
    return [match for _, _, match in matches[:2]]


def _proposal(candidate: dict, source: dict, notes: list[dict]) -> dict:
    action, quote = candidate["action"], candidate["quote"]
    title = source.get("title") or "Conversation"
    if title == source["text"][: len(title)]:
        title = "Conversation"
    related = _related(action, notes)
    sources = [{"title": title, "text": quote}]
    sources.extend({"title": n["title"], "text": n["text"]} for n in related)
    minutes = 5
    steps = [
        action[:1].upper() + action[1:] + ".",
        "Choose one part to start. Stop after five minutes and check what remains.",
    ]
    reason = "You mentioned this in chat. Five minutes is a starting point."
    if related:
        note = related[0]
        reason = f"Your conversation and {note['title']} cover this next step."
        if note["minutes"]:
            minutes = note["minutes"]
            method, _, why = note["text"].partition(" Why it helps: ")
            steps = re.split(r"(?<=[.!?])\s+", method)[:5]
            if why:
                reason = why
    return {
        "key": fingerprint([source["thread"], source["id"], quote, action.casefold()])[
            :24
        ],
        **candidate,
        "thread": source["thread"],
        "at": source["at"],
        "title": title,
        "minutes": minutes,
        "steps": steps,
        "reason": reason,
        "sources": sources,
    }


def propose(snapshot: dict, *, model: str | None = None) -> list[dict] | None:
    """Outside the transaction. None means interrupted, [] means no open work."""
    messages = [
        m
        for m in snapshot["messages"]
        if m.get("approved") is True and m["author"] == "owner"
    ][-conversation_intents.RECENT_MESSAGES :]
    discovered = conversation_intents.discover(messages, model=model, recent=True)
    if discovered is None:
        return None
    sources = {m["id"]: m for m in messages}
    result = []
    for candidate in discovered:
        source = sources.get(candidate["message_id"])
        if not source:
            continue
        # Never let a generated action replace what the owner actually said.
        quote = conversation_intents._quote(source["text"], candidate["action"])
        if quote != candidate["quote"] or not conversation_intents._personal_goal(
            quote
        ):
            continue
        result.append(_proposal(candidate, source, snapshot["notes"]))
    return result


_CLOSED = re.compile(
    r"\b(?:completed|finished|done|cancel(?:l?ed)?|abandoned|delegated|handed (?:off|over)|"
    r"took over|taking over|(?<!\bi )(?<!\bwe )will (?:handle|take care of)|no longer (?:need|have|plan|want)|"
    r"(?:don['’]t|won['’]t|do not) (?:need|want)|never\s?mind|on hold|called off|"
    r"off (?:my|the) list|changed (?:my mind|the deadline)|rescheduled|moved to|"
    r"made (?:it|that)|make that|instead|correction)\b",
    re.IGNORECASE,
)
_UNCLEAR = re.compile(
    r"\b(?:might|if|maybe|possibly|not sure|almost|nearly|halfway|"
    r"not (?:yet )?(?:done|finished|completed|cancel(?:l?ed)?)|"
    r"(?:haven['’]t|didn['’]t|don['’]t|do not|have not|did not) (?:yet )?"
    r"(?:finish\w*|complete\w*|cancel\w*|drop\w*)|"
    r"still (?:have|need) to|want to cancel|should I|not going to cancel)\b",
    re.IGNORECASE,
)
_DIRECT = re.compile(
    r"^(?:(?:actually|okay|ok|update)[,:]?\s*)?(?:never\s?mind|scratch that|"
    r"forget (?:it|that)|cancel (?:it|that)|(?:all )?done|it['’]s done|"
    r"I (?:already )?finished (?:it|that)|make that .+|[\w -]+ took (?:it )?over)[.!]*$",
    re.IGNORECASE,
)
_UNSPECIFIC = set(conversation_intents._NUMBERS) | set(
    re.findall(
        r"\w+",
        "today tomorrow yesterday monday tuesday wednesday thursday friday saturday sunday "
        "morning evening night next week last project task work",
    )
)


def still_open(project: dict, messages: list[dict]) -> bool:
    """Suppress stale suggestions between checks without recording a completion.

    The worker already considered every turn through its checkpoint. A bare
    retraction can refer to the previous turn in that chat. Other chats need
    an explicit reference to this work. Ambiguous reports wait for preparation.
    """
    owners = [
        m for m in messages if m.get("approved") is True and m["author"] == "owner"
    ]
    positions = {m["id"]: i for i, m in enumerate(owners)}
    source = positions.get(project.get("message_id"))
    # Removing an unrelated checkpoint chat calls for a fresh review
    # of all later messages. The originating turn must still be present.
    through = positions.get(project.get("through"), source)
    if source is None or through is None or source > through:
        return False
    original = owners[source]
    if (
        original["thread"] != project["thread"]
        or project["quote"] not in original["text"]
    ):
        return False
    if through == len(owners) - 1:
        return True
    verb, _, obj = project["action"].partition(" ")
    # Sharing a recipient, weekday, action verb or venue by itself cannot
    # cancel another task. Keep the final noun of the direct object useful
    # even if the owner omits all its modifiers in a later correction.
    obj = re.split(
        r"\s+(?:for|by|before|after|at|onto|during|on|with)\s+",
        obj,
        maxsplit=1,
        flags=re.IGNORECASE,
    )[0]
    anchors = investigate._terms(obj) - _UNSPECIFIC
    head = investigate._terms(obj.rsplit(" ", 1)[-1]) & anchors
    immediate = not any(
        m["thread"] == project["thread"] for m in owners[source + 1 : through + 1]
    )
    for m in owners[through + 1 :]:
        text = conversation_intents._QUOTED.sub("", m["text"]).strip()
        if m["thread"] == project["thread"]:
            if immediate and _DIRECT.fullmatch(text):
                return False
            immediate = False
        for claim in re.split(r"(?<=[.!?])\s+|\n+", text):
            if "?" in claim or _UNCLEAR.search(claim):
                continue
            shared = investigate._terms(claim) & anchors
            if not shared or (
                len(shared) < 2 and shared != anchors and not shared & head
            ):
                continue
            if (
                _CLOSED.search(claim)
                or conversation_intents._DROPPED.search(claim)
                or conversation_intents._REVISED.search(claim)
            ):
                return False
            # Explicit past-tense report of the same verb and object.
            past = re.search(
                r"\b(?:i|we)(?:['’]ve| have)?(?: already| just| finally)* (\w+ed)\b",
                claim,
                re.IGNORECASE,
            )
            if past and verb.casefold() in conversation_intents._anchors(past[1]):
                return False
    return True
