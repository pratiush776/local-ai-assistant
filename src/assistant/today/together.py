"""One dated, untimed suggestion from a reviewed request.

Only the user's current turn can supply the action, date and timing. A short
previous reply may explain a reference, but the user must review and save it.
No profile facts, preparation grants, reminder or calendar writes are involved.
"""

import re
import sqlite3
import threading
from datetime import date, datetime, timedelta
from pathlib import Path
from uuid import uuid4

from assistant import clock

from . import daily, decision_notes
from .findings import Finding, Pickup, Source, fingerprint

# Intentionally narrow. Ambiguous dates, refusals, tentative plans, scheduling
# requests, and unrelated trailing disclosures are not invitations to save.
_REQUEST = re.compile(
    r"(?:(?:let's|can we|could we|please|can you|could you) (?:please )?)?"
    r"(?P<task>(?:try|start|continue|revisit|resume|review|work on|rough cut|"
    r"edit|write|draft|sketch|practice|practise|finish|pick up|bring back|"
    r"come back to|return to|bring|pick|show me|help me with) [\w '’,-]{1,100}?)"
    r" (?:on )?(?P<day>tomorrow|\d{4}-\d\d-\d\d|[a-z]+ \d{1,2}(?:,? \d{4})?)"
    r"(?:[.,!]? (?:i(?:'ve got| have|'ll have| can spare) |for )?"
    r"(?P<duration>[a-z-]+|\d{1,3}) ?min(?:ute)?s?)?"
    r"(?:[.,!]? (?:in the )?(?P<window>morning|afternoon|evening|"
    r"(?:after|before) (?:lunch|dinner|breakfast|work|school|class)))?[.!?]?",
    re.IGNORECASE,
)
_AMBIGUOUS = re.compile(
    r"\b(?:not|never|maybe|might|perhaps|possibly|if|or|unless|instead|except|"
    r"don't|can't|won't|tomorrow|today|later|next|every|daily|weekly|reminder|"
    r"schedule|cancel|forget|delete|calendar)\b",
    re.IGNORECASE,
)
_MINUTES = {
    "five": 5,
    "ten": 10,
    "fifteen": 15,
    "twenty": 20,
    "thirty": 30,
    "forty": 40,
    "forty-five": 45,
    "sixty": 60,
}


def _date(value: str, today: date) -> date | None:
    if value.lower() == "tomorrow":
        return today + timedelta(days=1)
    for fmt in ("%Y-%m-%d", "%B %d %Y", "%b %d %Y"):
        try:
            stamp = value.replace(",", "")
            if " " in stamp and stamp.count(" ") == 1:
                stamp += f" {today.year}"
            target = datetime.strptime(stamp, fmt).date()
        except ValueError:
            continue
        return target if today < target else None
    return None


def _action(
    task: str, previous: str, previous_user: str = ""
) -> tuple[str, str] | None:
    from assistant.owner.extract import sensitive

    task = re.sub(
        r"^(bring|pick) (.*?) (?:back|(?:back )?up)$",
        r"Revisit \2",
        task,
        flags=re.IGNORECASE,
    )
    if (
        _AMBIGUOUS.search(task)
        or re.match(r"^(?:bring|pick) ", task, re.IGNORECASE)
        and not task.lower().startswith(("bring back ", "pick up "))
    ):
        return None
    if not re.search(r"\b(?:this|that|it|them|those|these)\b", task, re.IGNORECASE):
        return task[0].upper() + task[1:], ""
    # A single preceding idea can be reviewed as one unit. Do not import
    # arbitrary transcript history, questions or multiple alternatives.
    detail = (previous or "").strip()
    detail = re.sub(r"(?<=[.!])\s+[^.!?]+\?$", "", detail)
    if (
        not 8 <= len(detail) <= 520
        or sensitive(detail)
        or re.search(
            r"\?|\b(?:or|alternatively|options|choose between)\b", detail, re.IGNORECASE
        )
    ):
        return None
    if re.search(r"\b(?:opening|opener|intro|hook)\b", task, re.IGNORECASE):
        if re.search(
            r"\b(?:cuts?|shots?|clips?|footage|scene|film|frames?|montage|edit|editing|video)\b",
            detail,
            re.IGNORECASE,
        ):
            return "Rough cut the opening", detail
        # An opener might be for a story, presentation or song too. Use the
        # person's own wording unless the idea supplies the medium.
        if re.search(
            r"\b(?:open(?:er|ing)?|intro(?:duction)?|hook|lead|start(?:ing)?|begin(?:ning)?|first (?:moment|line|beat|image|few seconds))\b",
            detail,
            re.IGNORECASE,
        ):
            return "Try the " + task.split()[-1].lower(), detail
        # An idea can be the user's own. When the preceding answer reflects
        # that single concrete detail, allow a named opener to reach Review
        # even if Splash never used that noun. Don't copy other user turns.
        if (
            previous_user
            and not sensitive(previous_user)
            and not _AMBIGUOUS.search(previous_user)
        ):

            def specifics(sentence: str):
                return set(re.findall(r"\b\w{3,}\b", sentence.casefold())) - {
                    "the",
                    "with",
                    "that",
                    "this",
                    "was",
                    "something",
                    "one",
                    "and",
                    "what",
                    "have",
                    "there",
                    "for",
                    "you",
                    "they",
                    "are",
                    "from",
                    "would",
                    "should",
                    "could",
                    "your",
                }

            if len(specifics(detail) & specifics(previous_user)) >= 2:
                return "Try the " + task.split()[-1].lower(), detail
    if re.search(
        r"\b(?:this|that|it|them|those|these)(?: (?:idea|plan|approach))?$",
        task,
        re.IGNORECASE,
    ):
        for sentence in re.split(r"[.!]\s+|\n", detail):
            first = re.sub(
                r"^.*?\b(?:(?:you|we) (?:could|can|might|should)|let['’]s|i['’]d|i would|how about we) ",
                "",
                sentence,
                flags=re.IGNORECASE,
            ).strip(" .!*")
            if re.match(
                r"(?:try|start|begin|lead|write|draft|sketch|cut|open|use|make|practice|pick|read|record|draw|edit|put|build|focus|frame|keep|hold|test|work|outline|play|show|set) ",
                first,
                re.IGNORECASE,
            ):
                title = re.split(r"[,;]", first)[0].strip()
                if 6 <= len(title) <= 110:
                    return title[0].upper() + title[1:], detail
        return None
    # A named reference should agree with the idea being quoted.
    target = re.split(r"\b(?:this|that|those|these)\b", task.casefold())[-1]
    if not set(target.split()).intersection(re.findall(r"\w+", detail.casefold())):
        return None
    task = re.sub(r"\b(?:this|that|those|these)\b", "the", task, flags=re.IGNORECASE)
    return task[0].upper() + task[1:], detail


def _request(text: str) -> re.Match | None:
    from assistant.owner.extract import sensitive

    if len(text) > 320 or sensitive(text):
        return None
    return _REQUEST.fullmatch(" ".join(text.replace("’", "'").split()))


_DAY_QUESTION = "Which day would you prefer?"
_OPTIONS = re.compile(
    r"(.+ tomorrow) or (today|tomorrow|(?:next )?(?:mon|tues|wednes|thurs|fri|satur|sun)day|"
    r"\d{4}-\d\d-\d\d|[a-z]+ \d{1,2}(?:,? \d{4})?)[.?!]?",
    re.IGNORECASE,
)


def _propose(
    text: str, previous: str, at: datetime, *, previous_user: str = ""
) -> dict | None:
    match = _request(text)
    if match:
        day = _date(match["day"], at.date())
    elif previous == _DAY_QUESTION and previous_user and len(text) <= 45:
        # A date alone never creates a task. Resolve only a concrete action
        # from the user's immediately preceding two-date request.
        choices = _OPTIONS.fullmatch(previous_user.strip())
        if not choices or not (match := _request(choices[1])):
            return None
        answer = re.sub(r"(?:,? please)?[.!]?$", "", text.strip(), flags=re.IGNORECASE)
        day = _date(answer, at.date())
        weekdays = (
            "monday",
            "tuesday",
            "wednesday",
            "thursday",
            "friday",
            "saturday",
            "sunday",
        )
        if answer.casefold() == choices[2].casefold() and answer.casefold() in weekdays:
            offset = (weekdays.index(answer.casefold()) - at.weekday()) % 7
            day = at.date() + timedelta(days=offset or 7)
        text = previous_user.strip() + "\n" + text.strip()
        previous = ""
    else:
        return None
    action = _action(match["task"], previous, previous_user)
    if not day or not action:
        return None
    title, detail = action
    parts = [title]
    if value := match["duration"]:
        minutes = int(value) if value.isdecimal() else _MINUTES.get(value.lower())
        if not minutes or minutes > 240:
            return None
        parts.append(f"{minutes} min")
    if window := match["window"]:
        parts.append(window.lower())
    local = at if at.tzinfo else at.astimezone()
    return {
        "day": day.isoformat(),
        "text": " · ".join(parts),
        "detail": detail,
        "source": text.strip(),
        "requested_at": local.isoformat(timespec="seconds"),
        "zone": local.tzname() or local.strftime("%z"),
    }


def response(
    text: str, previous: str, at: datetime, *, previous_user: str = ""
) -> str | None:
    """Guide the user to review. This is not an acknowledgement of persistence."""
    if proposal := _propose(text, previous, at, previous_user=previous_user):
        day = date.fromisoformat(proposal["day"])
        when = (
            "tomorrow"
            if day == at.date() + timedelta(days=1)
            else f"{day:%B} {day.day}"
        )
        note = _review(proposal, "pending", at.date())
        if note["window"]:
            when += " " + note["window"]
        idea = f"this {note['minutes']}-minute idea" if note["minutes"] else "this idea"
        return f"Open Review to save {idea} for {when}."
    choices = _OPTIONS.fullmatch(text.strip())
    match = _request(choices[1] if choices else text)
    if match and not _AMBIGUOUS.search(match["task"]):
        if choices or not _date(match["day"], at.date()):
            return _DAY_QUESTION
        if not _action(match["task"], previous, previous_user):
            when = (
                "tomorrow"
                if match["day"].lower() == "tomorrow"
                else f"on {match['day']}"
            )
            return f"What would you like to come back to {when}?"
    return None


_lock = threading.RLock()
_drafts: dict[Path, dict[str, dict]] = {}


def _ensure(db: sqlite3.Connection) -> None:
    db.execute("""CREATE TABLE IF NOT EXISTS today_requests(
        id TEXT PRIMARY KEY, thread_id TEXT NOT NULL, turn_id TEXT NOT NULL,
        revision INTEGER NOT NULL, day TEXT NOT NULL, text TEXT NOT NULL,
        source TEXT NOT NULL, detail TEXT NOT NULL, requested_at TEXT NOT NULL,
        zone TEXT NOT NULL, UNIQUE(thread_id,turn_id))""")
    if decision_notes._exists(db, "thread_entries"):
        db.execute("""CREATE TRIGGER IF NOT EXISTS remove_today_request
            AFTER DELETE ON thread_entries WHEN OLD.kind='user'
            BEGIN DELETE FROM today_requests WHERE thread_id=OLD.thread_id;
            END""")


def _stored(db, today: str, *, due_only=False):
    if not decision_notes._exists(db, "today_requests"):
        return []
    relation = "=" if due_only else ">="
    return [
        dict(row)
        for row in db.execute(
            f"SELECT * FROM today_requests WHERE day {relation} ? ORDER BY day, requested_at",
            (today,),
        )
    ]


def _review(row: dict, state: str, today: date) -> dict:
    day = date.fromisoformat(row["day"])
    day_label = {0: "Today", 1: "Tomorrow"}.get(
        (day - today).days, f"{day:%B} {day.day}"
    )
    public = {k: v for k, v in row.items() if k != "thread_id"}
    parts = row["text"].split(" · ")
    length = next(
        (int(p[:-4]) for p in parts[1:] if re.fullmatch(r"\d{1,3} min", p)), None
    )
    window = next((p for p in parts[1:] if not p.endswith(" min")), "")
    return dict(
        **public,
        kind="tomorrow",
        state=state,
        day_label=day_label,
        minutes=length,
        window=window,
        undoable=state == "saved",
    )


def collect(
    path: Path,
    thread_id: str,
    turn_id: str,
    text: str,
    previous: str,
    at: datetime,
    *,
    previous_user: str = "",
) -> None:
    from assistant.owner import store

    proposal = _propose(text, previous, at, previous_user=previous_user)
    if not proposal or not Path(path).is_file():
        return
    with _lock:
        drafts = _drafts.setdefault(Path(path), {})
        if any(
            row["thread_id"] == thread_id and row["turn_id"] == turn_id
            for row in drafts.values()
        ):
            return
        with daily.connect(path) as db:
            source = store.source(db, thread_id, turn_id)
            if not source or source["text"] != text:
                return
            if proposal["source"] != text.strip():
                rows = db.execute(
                    """SELECT turn_id, kind, json_extract(payload,'$.text') AS text,
                        json_extract(payload,'$.interrupted_after') AS interrupted
                       FROM thread_entries WHERE thread_id=? AND id<?
                       AND kind IN ('user','assistant') ORDER BY id DESC LIMIT 2""",
                    (thread_id, source["id"]),
                ).fetchall()
                if (
                    len(rows) != 2
                    or rows[0]["turn_id"] != rows[1]["turn_id"]
                    or rows[0]["kind"] != "assistant"
                    or rows[0]["text"] != _DAY_QUESTION
                    or rows[0]["interrupted"] is not None
                    or rows[1]["kind"] != "user"
                    or rows[1]["text"] != previous_user
                ):
                    return
            if (
                decision_notes._exists(db, "today_requests")
                and db.execute(
                    "SELECT 1 FROM today_requests WHERE thread_id=? AND turn_id=?",
                    (thread_id, turn_id),
                ).fetchone()
            ):
                return
        key = "tomorrow-" + uuid4().hex
        drafts[key] = dict(
            proposal, id=key, thread_id=thread_id, turn_id=turn_id, revision=1
        )


def review(path: Path, thread_id: str | None = None) -> list[dict]:
    local_day = clock.local_now().date()
    today = local_day.isoformat()
    with _lock:
        results = []
        if Path(path).is_file():
            with daily.connect(path) as db:
                results = [
                    _review(row, "saved", local_day)
                    for row in _stored(db, today)
                    if thread_id is None or row["thread_id"] == thread_id
                ]
        return results + [
            _review(row, "pending", local_day)
            for row in _drafts.get(Path(path), {}).values()
            if row["thread_id"] == thread_id and row["day"] >= today
        ]


def act(path: Path, id: str, body: dict) -> None:
    from assistant.owner import store
    from assistant.owner.extract import sensitive

    today = clock.local_now().date().isoformat()
    with _lock:
        drafts = _drafts.setdefault(Path(path), {})
        with daily.connect(path, write=True) as db:
            pending = id in drafts
            row = (
                drafts.get(id)
                if pending
                else next((r for r in _stored(db, today) if r["id"] == id), None)
            )
            if not row or row["day"] < today:
                raise LookupError("This suggestion has expired or was removed.")
            if (
                pending
                and body.get("action") == "save"
                and not store.source(db, row["thread_id"], row["turn_id"])
            ):
                raise LookupError("The original request was removed.")
            if row["revision"] != body.get("revision"):
                raise LookupError("This suggestion has changed. Open it again.")
            action = body.get("action")
            if action not in (
                ("save", "edit", "dismiss")
                if pending
                else ("edit", "forget", "dismiss", "undo")
            ):
                raise ValueError("Choose an available action for this suggestion.")
            row = dict(row, revision=row["revision"] + 1)
            if action == "edit" or action == "save" and body.get("text") is not None:
                text = " ".join((body.get("text") or "").split())
                if not 1 <= len(text) <= 180 or sensitive(text):
                    raise ValueError(
                        "Use a short action without sensitive information."
                    )
                if text != row["text"]:
                    row.update(text=text, detail="", source=text)
            if not pending:
                db.execute("DELETE FROM today_requests WHERE id=?", (id,))
            if action == "save" or not pending and action == "edit":
                _ensure(db)
                db.execute(
                    """INSERT INTO today_requests VALUES(
                    :id,:thread_id,:turn_id,:revision,:day,:text,:source,:detail,:requested_at,:zone
                )""",
                    row,
                )
        if action == "undo" or pending and action == "edit":
            drafts[id] = row
        else:
            drafts.pop(id, None)


def discard_drafts(path: Path, thread_id: str) -> None:
    """Declining notes in one conversation leaves explicit saves untouched."""
    with _lock:
        drafts = _drafts.get(Path(path), {})
        for key in [k for k, r in drafts.items() if r["thread_id"] == thread_id]:
            del drafts[key]


def dropped(path: Path, thread_id: str) -> None:
    with _lock:
        discard_drafts(path, thread_id)
        if Path(path).is_file():
            with daily.connect(path, write=True) as db:
                if decision_notes._exists(db, "today_requests"):
                    db.execute(
                        "DELETE FROM today_requests WHERE thread_id=?", (thread_id,)
                    )


def close(path: Path) -> None:
    with _lock:
        _drafts.pop(Path(path), None)


def purge(path: Path) -> None:
    """Sweep old rows even with general chat preparation off. Reads also filter by day."""
    today = clock.local_now().date().isoformat()
    with _lock:
        drafts = _drafts.get(Path(path), {})
        for key in [k for k, r in drafts.items() if r["day"] < today]:
            del drafts[key]
        with daily.connect(path) as db:
            if (
                not decision_notes._exists(db, "today_requests")
                or not db.execute(
                    "SELECT 1 FROM today_requests WHERE day<? LIMIT 1", (today,)
                ).fetchone()
            ):
                return
        with daily.connect(path, write=True) as db:
            db.execute("DELETE FROM today_requests WHERE day<?", (today,))


def due(db: sqlite3.Connection, at: datetime) -> list[Finding]:
    """Visible directly on the local day, including a cold launch after a missed night."""
    return [
        Finding(
            id=row["id"],
            kind="pickup",
            summary=row["text"],
            version=fingerprint([row["id"], row["revision"]]),
            expires_at=(at.date() + timedelta(days=1)).isoformat() + "T00:00:00",
            pickup=Pickup(revision=row["revision"], detail=row["detail"]),
            sources=[
                Source(
                    title="Your request",
                    text=row["source"],
                    published=row["requested_at"],
                )
            ],
        )
        for row in _stored(db, at.date().isoformat(), due_only=True)
    ]
