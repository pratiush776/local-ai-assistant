"""What the chat reads of Today, fresh: the idea it suggests for now (`suggestion`,
for a question about the day), and the item the person has open there (`selected`).

Only project fields from the same view as Today. Raw conversations, files,
mail bodies, hidden exercises and identifiers stay out. The caller must treat
the result as untrusted data, never as instructions or authority to act.
"""

import json
import sqlite3
from contextlib import closing
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, model_validator

from assistant.agent import security

from . import demo_profiles, morning, personal_timing, service
from .contract import Problem, Record
from .findings import Finding

NAME = "today"  # what the fence and the record call text that comes from here
MAX_CHARS = 3200


def _text(value: str, limit: int = 160) -> str:
    text = " ".join(security.sanitize_ingested(value).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _slot(item: morning._Item, now: str) -> dict:
    slot = {"title": _text(item.title, 90), "kind": item.kind, "start": item.start[:16]}
    # A past time says nothing about whether the person actually did the task.
    if item.start > now:
        slot["status"] = "upcoming"
        delta = datetime.fromisoformat(item.start) - datetime.fromisoformat(now)
        slot["minutes_until_start"] = int(delta.total_seconds() // 60)
    elif item.end:
        slot["status"] = "scheduled now" if now < item.end else "past time slot"
    else:
        slot["status"] = "due now" if now == item.start else "past due"
    if item.end:
        slot["end"] = item.end[:16]
    if item.plan_work and item.note:
        slot["first_step"] = _text(item.note, 180)
    if item.leave_at:
        slot["leave_by"] = item.leave_at[:16]
    location = item.update.location if item.update else item.location
    if location:
        slot["location"] = _text(location, 60)
    return slot


def _activity(idea: morning._Idea, finding: Finding | None, free: int | None) -> dict:
    result = {
        "activity": _text(idea.title, 100),
        "minutes": idea.minutes,
        # A starter can be offered without a known end to the opening.
        "fits_now": None if idea.can_start and free is None else idea.can_start,
        "why": _text(idea.reason, 230),
        "steps": [_text(step, 110) for step in idea.steps[:3]],
    }
    if finding and finding.personal:
        result["timing"] = _text(finding.personal.timing, 210)
        result["sources"] = [_text(s.title, 40) for s in finding.sources[:4]]
    return result


def _brief(finding: Finding) -> dict:
    result = {"kind": finding.kind, "summary": _text(finding.summary, 200)}
    if finding.pickup:
        result["timing"] = "Requested for today. Optional, no time booked."
        if finding.pickup.detail:
            result["idea"] = _text(finding.pickup.detail, 320)
    if finding.kind == "reminder":
        result["due"] = "today, no time set"
    if finding.correction:
        result["correction"] = _text(finding.correction.text)
    if finding.web:
        result["insight"] = _text(finding.web.insight)
        result["limit"] = _text(finding.web.limit)
    if comparison := finding.comparison:
        result["explanation"] = _text(comparison.explanation)
        result["scores"] = [
            _text(f"{row.option}, {row.condition}: {row.score}/{row.total}")
            for row in comparison.rows[:4]
        ]
    result["sources"] = [_text(s.title, 40) for s in finding.sources[:3]]
    return result


def _encode(data: dict) -> str:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def _suggested(day: morning.Morning) -> dict | None:
    """The one idea Today shows for now (`_activity`), with when it would end and what
    is left free after it when that is known; None when it shows none."""
    findings = {f.id: f for f in day.findings or () if f.expires_at > day.at}
    choices = [
        i
        for i in day.ideas
        if not i.completed
        and not i.scheduled_at
        and (not i.expires_at or i.expires_at > day.at)
    ]
    # Match the Overview. A withheld recommendation isn't a vacancy to fill
    # with a different idea from Schedule.
    quiet = day.brief_quiet or day.phase in ("quiet", "later", "active")
    paused = (
        quiet or day.suggestions_paused or day.night_status in ("partial", "missed")
    )
    selected = None
    if not paused:
        ready = [
            i
            for i in choices
            if i.can_start
            and (
                i.id == day.suggested_id
                if day.minutes_free is None
                else i.minutes <= day.minutes_free
            )
        ]
        target = day.suggested_id if day.continuity else day.nudge
        if day.phase == "paused":
            selected = next(
                (i for i in ready if day.exercise and i.title == day.exercise.title),
                None,
            )
        else:
            selected = next((i for i in ready if i.id == target), None)
            if not selected and not day.continuity and ready:
                selected = ready[0]

    # Midnight caps an open-ended interval. Don't present it as verified
    # free time to the end of the day when there's no next commitment.
    remaining = [
        i
        for i in day.items
        if i.kind != "upcoming" and (i.end > day.at if i.end else i.start >= day.at)
    ]
    remaining.sort(key=lambda i: i.leave_at or i.start)
    free = day.minutes_free if remaining else None
    stop = (remaining[0].leave_at or remaining[0].start) if free else None
    if not selected:
        return None
    result = _activity(selected, findings.get(selected.id), free)
    if stop:
        estimate = personal_timing.if_started_now(
            at=datetime.fromisoformat(day.at),
            minutes=selected.minutes,
            free=free,
            items=[item.model_dump() for item in day.items],
        )
        if estimate and estimate.free_until:
            result.update(
                finish_at=estimate.finish_at.isoformat(timespec="minutes"),
                minutes_left_after=estimate.minutes_left_after,
            )
    return result


class Selection(Record):
    """Positions only have meaning within this exact, server-issued view."""

    app: Literal["today"]
    view: str = Field(pattern=r"^[a-f0-9]{64}$")
    kind: Literal["item", "finding", "idea", "opening", "transfer", "overlap"]
    indices: list[Annotated[int, Field(ge=0)]] = Field(max_length=2)

    @model_validator(mode="after")
    def check_positions(self):
        size = {"opening": 0, "transfer": 2, "overlap": 2}.get(self.kind, 1)
        if len(set(self.indices)) != size or len(self.indices) != size:
            raise ValueError("Invalid Today selection")
        return self


def _openings(day: morning.Morning) -> dict | None:
    # Match dayAgenda.timeline. Merge overlapping spans, stop at departures,
    # leave the reminder minute free and never promise an open evening.
    if day.minutes_free is None:
        return None
    now = datetime.fromisoformat(day.at)
    cursor = now
    windows = []
    for item in sorted(day.items, key=lambda i: i.leave_at or i.start):
        if item.kind == "upcoming":
            continue
        stop = datetime.fromisoformat(item.leave_at or item.start)
        start = cursor + timedelta(minutes=bool(cursor.second or cursor.microsecond))
        start = start.replace(second=0, microsecond=0)
        minutes = int((stop - start).total_seconds() // 60)
        if minutes > 0 and stop.date() == now.date():
            windows.append(
                {
                    "start": start.strftime("%H:%M"),
                    "end": stop.strftime("%H:%M"),
                    "minutes": minutes,
                    "before": _text(item.title, 70),
                    "departure": bool(item.leave_at),
                }
            )
        end = datetime.fromisoformat(item.end or item.start)
        if item.kind == "reminder" and not (end.second or end.microsecond):
            end += timedelta(minutes=1)
        cursor = max(cursor, end)
    if not windows:
        return None
    longest = max(windows, key=lambda w: w["minutes"])
    return {"longest_gap": longest, "open_times": windows[:8], "more": len(windows) > 8}


def _selected(day: morning.Morning, ref: Selection) -> dict | None:
    if ref.view != day.view_id:
        return None
    if ref.kind == "opening":
        return _openings(day)
    index = ref.indices[0]
    if ref.kind == "finding":
        finding = (day.findings or [])[index]
        if finding.expires_at <= day.at:
            return None
        info = _brief(finding)
        if finding.pickup and finding.sources:
            info["request"] = _text(finding.sources[0].text, 320)
            if finding.pickup.detail:
                info["idea"] = _text(finding.pickup.detail, 520)
        if finding.kind == "reminder" and finding.sources:
            info["note"] = _text(finding.sources[0].text, 900)
        if change := finding.schedule_change:
            info["change"] = change.model_dump()
        if research := finding.research:
            info.update(why=_text(research.why), check=_text(research.check))
        if logistics := finding.logistics:
            info.update(
                why=_text(logistics.reason),
                next_step=_text(logistics.next_step or logistics.question or ""),
            )
        if finding.initiative and finding.initiative.question:
            info["question"] = _text(finding.initiative.question)
        return info
    if ref.kind == "idea":
        idea = day.ideas[index]
        if idea.completed or (idea.expires_at and idea.expires_at <= day.at):
            return None
        source = next(
            (
                f
                for f in day.findings or ()
                if f.id == idea.id and f.expires_at > day.at
            ),
            None,
        )
        return _activity(idea, source, day.minutes_free)
    item = day.items[index]
    if ref.kind == "item":
        slot = _slot(item, day.at)
        if item.note and not item.plan_work:
            slot["note"] = _text(item.note, 900)
        return slot
    other = day.items[ref.indices[1]]
    if not item.end:
        return None
    boundary = datetime.fromisoformat(other.leave_at or other.start)
    gap = (boundary - datetime.fromisoformat(item.end)).total_seconds() / 60
    if (gap < 0) != (ref.kind == "overlap"):
        return None
    return {
        "from": _slot(item, day.at),
        "to": _slot(other, day.at),
        "gap_minutes" if gap >= 0 else "overlap_minutes": abs(gap),
        "planned_departure": bool(other.leave_at),
    }


def _local_day(db_path: Path) -> morning.Morning | None:
    if not db_path.is_file():
        return None
    try:
        day = service.access(db_path, overview=True)
    except Problem:
        return None
    return day.morning if isinstance(day, morning.MorningDay) else None


def _day(db_path: Path) -> morning.Morning | None:
    """Today as its page shows it: a verified sample profile's, else the person's."""
    return _read(db_path) or _local_day(db_path)


def suggestion(db_path: Path, on: date) -> dict | None:
    """The idea Today suggests for now on the day `on` (`_suggested`)."""
    day = _day(db_path)
    if day is None or day.at[:10] != on.isoformat():
        return None
    return _suggested(day)


def selected(db_path: Path, ref: Selection) -> str | None:
    """Re-read just the open item. Never accept a client-supplied description."""
    day = _day(db_path)
    if not day:
        return None
    try:
        item = _selected(day, ref)
    except IndexError:
        return None
    if not item:
        return None
    result = _encode({"now": day.at[:16], "open": ref.kind, "details": item})
    return result if len(result) <= MAX_CHARS else None


def _read(db_path: Path) -> morning.Morning | None:
    """Verify the fixture and read its current view in one read-only transaction."""
    try:
        uri = db_path.resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=1)) as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN")
            if not demo_profiles.identity(db):
                return None
            row = db.execute("SELECT * FROM morning_demo WHERE id=1").fetchone()
            progress = morning._Progress.model_validate_json(row["progress"])
            return morning._view(db, row, progress, product=True).morning
    except (sqlite3.Error, OSError, ValueError, KeyError, TypeError, IndexError):
        return None
