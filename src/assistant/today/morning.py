"""Today on a fictional profile, with an optional week of local investigations."""

import json
import sqlite3
from contextlib import closing
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, Response
from pydantic import Field, ValidationError, model_validator
from starlette.exceptions import HTTPException

from . import (
    brief,
    continuity,
    decision,
    decision_notes,
    demo_calendar,
    ideas,
    initiative,
    investigation,
    mira,
    personal_timing,
    placement,
    practical,
    recall,
    research,
    service,
    task_report,
    task_updates,
    update_review,
    week,
    week_reply,
)
from .contract import Day, Label, Problem, Record, Time
from .findings import fingerprint

MOMENTS = (week.OPENING.strftime("%H:%M"), "09:18", "09:46", "13:15")
DURATION = 5
BUFFER = personal_timing.BUFFER


class ChangeMorning(Record):
    revision: int = Field(ge=0)
    action: Literal[
        "advance",
        "next_day",
        "start",
        "reveal",
        "next",
        "pause",
        "resume",
        "later",
        "quiet",
        "reset",
        "place",
        "edit_item",
        "remove",
        "complete",
        "dismiss_finding",
        "handled",
        "ready_at",
        "answer_gap",
        "skip_gap",
        "keep_update",
        "undo_update",
    ]
    update_text: str | None = Field(default=None, min_length=1, max_length=300)
    keep_token: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    finding_id: str | None = Field(default=None, min_length=1, max_length=100)
    score: str | None = Field(default=None, pattern=r"^[0-9]{1,5}/[1-9][0-9]{0,4}$")
    version: str | None = Field(default=None, min_length=1, max_length=80)
    idea_id: str | None = Field(default=None, min_length=1, max_length=60)
    item_id: str | None = Field(default=None, min_length=1, max_length=96)
    minutes: int | None = Field(default=None, ge=1, le=1440)
    title: Label | None = None
    time: Time | None = None

    @model_validator(mode="after")
    def check_fields(self):
        if any(
            (value is not None)
            != (
                self.action
                in (
                    "dismiss_finding",
                    "answer_gap",
                    "skip_gap",
                    "handled",
                    "ready_at",
                    "keep_update",
                    "undo_update",
                )
            )
            for value in (self.finding_id, self.version)
        ):
            raise ValueError("Choose a current finding.")
        if any(
            (v is not None) != (self.action == "keep_update")
            for v in (self.update_text, self.keep_token)
        ):
            raise ValueError("Keep only the exact reviewed update.")
        if (self.action == "answer_gap") != (self.score is not None):
            raise ValueError("Provide a score only when answering a question.")
        if self.score and int(self.score.split("/")[0]) > int(self.score.split("/")[1]):
            raise ValueError("The score cannot exceed the total.")
        if (self.item_id is not None) != (self.action == "edit_item") or (
            self.title is not None and self.action != "edit_item"
        ):
            raise ValueError("Choose a current calendar item to edit.")
        if self.minutes is not None and self.action not in ("place", "edit_item"):
            raise ValueError("Duration is only available for calendar items.")
        if (self.idea_id is not None) != (
            self.action in ("place", "remove", "complete")
        ) or (self.time is not None) != (
            self.action in ("place", "ready_at", "edit_item")
        ):
            raise ValueError(
                "Choose a time only when scheduling an activity or answering a timing question."
            )
        return self


class _Progress(Record):
    quiet_leads: bool = False
    later_idea: str | None = None
    offset: int = Field(default=0, ge=0, le=6)
    moment: int = Field(default=0, ge=0, lt=len(MOMENTS))
    state: Literal["idle", "active", "paused", "later", "quiet", "done"] = "idle"
    index: int = Field(default=0, ge=0, le=1)
    revealed: bool = False
    completed: list[str] = Field(default_factory=list)


class _Update(Record):
    subject: str
    received: str
    body: str
    location: str


class _Item(Record):
    # Only synthetic work blocks carry an approved plan step. A calendar
    # entry named "Plan" must never grant access to its description.
    plan_work: bool = Field(default=False, exclude=True)
    item_id: str | None = None
    kind: Literal["event", "reminder", "upcoming"]
    title: str
    start: str
    end: str | None
    location: str | None
    note: str | None = Field(default=None, exclude_if=lambda v: v is None)
    leave_at: str | None
    update: _Update | None
    idea_id: str | None = None


class _Idea(Record):
    expires_at: str | None = None
    id: str
    title: str
    summary: str
    minutes: int
    reason: str
    steps: list[str]
    scheduled_at: str | None
    slots: list[str]
    completed: bool
    can_start: bool


class _Exercise(Record):
    title: str
    minutes: int
    total: int
    index: int
    prompt: str | None
    answer: str | None
    source: str | None
    feedback: str | None


class Morning(Record):
    live: bool = Field(default=False, exclude_if=lambda value: not value)
    view_id: str = ""
    brief_quiet: bool = False
    suggestions_paused: bool = False
    practical: bool = False
    continuity: bool = False
    suggested_id: str | None = None
    findings: list[week.Finding] | None = None
    # The brief can be usable even when one approved search failed.
    preparation_state: Literal["off", "idle", "ready", "partial", "failed"] | None = (
        None
    )
    night_status: Literal["ready", "partial", "missed"] | None = None
    next_date: str | None = None
    revision: int
    name: str
    at: str
    items: list[_Item]
    mail_available: bool
    minutes_free: int | None
    phase: Literal[
        "brief", "offer", "active", "paused", "later", "quiet", "done", "unavailable"
    ]
    can_start: bool
    exercise: _Exercise | None
    ideas: list[_Idea]
    next_time: Time | None
    nudge: str | None


class MorningDay(Day):
    morning: Morning


def _facts(
    db: sqlite3.Connection, row: sqlite3.Row, at: datetime, data: dict, day: Day
) -> dict:
    # Calendar edits and completed reminders are reflected immediately. The
    # scenario supplies only dated evidence outside those live tool tables.
    if row["mail_available"]:
        inbox = json.loads(row["inbox"])
        data.update(mail=inbox["mail"], updates=inbox["updates"])
    # A placement belongs to a day even when its underlying idea continues.
    prefix = at.date().isoformat() + "/" if week.enabled(db) else ""
    linked = {
        event: key.removeprefix(prefix)
        for key, event in placement.links(db).items()
        if key.startswith(prefix)
    }
    data["calendar"] = [
        {
            **{k: r[k] for k in ("id", "title", "start", "end", "location")},
            "description": dict(r).get("description"),
            "idea_id": linked.get(r["id"]),
            "item_id": token,
        }
        for r, token in placement.rows(db, at, "event")
    ]
    if day.accepted:
        from .live import planned_entries

        # Reserve the same windows for the brief, open slots and activities.
        # A plan block has no calendar write token or fictional travel evidence.
        events = [(event["start"], event["end"]) for event in data["calendar"]]
        for i, entry in enumerate(planned_entries(day, events)):
            data["calendar"].append(
                {
                    "id": f"plan-{i}",
                    "plan_work": entry.plan_work,
                    "title": entry.title,
                    "start": entry.start,
                    "end": entry.end,
                    "description": entry.note,
                }
            )
    data["reminders"] = [
        {
            "id": str(r["id"]),
            "item_id": token,
            "text": r["text"],
            "note": dict(r).get("note"),
            "due": f"{r['date']}T{r['time']}",
            "done": False,
        }
        for r, token in placement.rows(db, at, "reminder")
    ]
    data["mail_available"] = bool(row["mail_available"])
    return brief.project(data, at, checked_travel=week.enabled(db))


def _slots(
    at: datetime, duration: int, items: list[dict], until: str | None
) -> list[str]:
    """Offer three spaced drop targets when possible. The picker allows any minute."""
    candidate = at + timedelta(minutes=(-at.minute) % 15)
    times = []
    while candidate.date() == at.date() and len(times) < 3:
        if until and (candidate + timedelta(minutes=duration)).isoformat() > until:
            break
        time = candidate.strftime("%H:%M")
        try:
            placement.validate(time, duration, at, items)
        except placement.Conflict:
            candidate += timedelta(minutes=15)
        else:
            times.append(time)
            candidate += timedelta(hours=2)
    return times


def _choices(
    context: dict, at: datetime, facts: dict, ready: bool, progress: _Progress
) -> list[_Idea]:
    scheduled = {i["idea_id"]: i for i in facts["items"] if i.get("idea_id")}
    options = []
    proposals = ideas.proposals(context, bridge_ready=ready)
    activities = {f.id: f for f in facts.get("findings", []) if f.personal}
    for personal in reversed(activities.values()):
        plan = personal.personal
        proposals.insert(
            0,
            {
                "id": personal.id,
                "title": plan.title,
                "summary": plan.occasion or plan.rationale or plan.material,
                "minutes": plan.minutes,
                "reason": (plan.rationale + " " + plan.material)
                if plan.rationale
                else personal.initiative.reason.removesuffix(" " + plan.timing),
                "steps": plan.steps,
            },
        )
    for idea in proposals:
        key = idea["id"]
        item = scheduled.get(key)
        if item:
            idea = {
                **idea,
                "title": item["title"],
                "minutes": placement.minutes_for(item),
            }
        done = (
            progress.state == "done" if key == "bridge" else key in progress.completed
        )
        if done and not item:
            continue
        minutes = facts["minutes_free"]
        in_slot = bool(item and item["start"] <= at.isoformat() < item["end"])
        if in_slot:
            # An activity can use its own slot, subject to other commitments.
            other = brief.project(
                {
                    **context,
                    "calendar": [
                        e for e in context["calendar"] if e.get("idea_id") != key
                    ],
                },
                at,
                checked_travel="findings" in facts,
            )
            minutes = other["minutes_free"]
        deadline = (
            activities[key].expires_at
            if key in activities
            else next(
                (
                    k["until"]
                    for k in context["knowledge"]
                    if key == "bridge" and k.get("id") == "prepare-exam"
                ),
                None,
            )
        )
        options.append(
            _Idea(
                **idea,
                scheduled_at=item["start"] if item else None,
                completed=done,
                can_start=not done
                and (minutes or 0) >= idea["minutes"] + (0 if in_slot else BUFFER)
                and (
                    not deadline
                    or (at + timedelta(minutes=idea["minutes"])).isoformat() <= deadline
                ),
                slots=[]
                if item
                else _slots(at, idea["minutes"], facts["items"], deadline),
                expires_at=deadline,
            )
        )
    return options


def _instant(context: dict, progress: _Progress) -> datetime:
    day = date.fromisoformat(context["local_date"]) + timedelta(days=progress.offset)
    return datetime.fromisoformat(f"{day}T{MOMENTS[progress.moment]}")


def sample_now(db: sqlite3.Connection) -> datetime:
    """Use the same sample instant for a plan write and its freshness check."""
    row = db.execute("SELECT context, progress FROM morning_demo WHERE id=1").fetchone()
    try:
        return _instant(
            json.loads(row["context"]), _Progress.model_validate_json(row["progress"])
        )
    except (ValueError, TypeError, KeyError) as exc:
        raise service.Unavailable("I couldn’t verify the current sample day.") from exc


def _view(
    db: sqlite3.Connection,
    row: sqlite3.Row,
    progress: _Progress,
    *,
    product: bool = False,
) -> MorningDay:
    context = json.loads(row["context"])
    at = _instant(context, progress)
    context["local_date"] = at.date().isoformat()
    day = (
        service.plan_for(db, at)
        if product
        else Day(
            date=context["local_date"],
            today=context["local_date"],
            now=MOMENTS[progress.moment],
            revision=0,
        )
    )
    if product and decision_notes._exists(db, "today_preparation"):
        # The sample supplies a clock, a name and a simulated incoming
        # calendar change. Use the regular overview and task projection.
        from . import live
        from .findings import Finding, Source

        result = live.overview_for(db, day)
        m = result.morning
        changes = [
            Finding(
                kind="update",
                id="rescheduled-" + key,
                summary=summary,
                version=fingerprint([key, change.model_dump()]),
                expires_at=change.end,
                schedule_change=change,
                sources=[Source(title=t, text=s) for t, s in evidence],
            )
            for key, summary, change, evidence in demo_calendar.notices(db, at)
        ]
        return result.model_copy(
            update={
                "morning": m.model_copy(
                    update={
                        "live": False,
                        "name": context["profile"]["preferred_name"],
                        "revision": row["revision"],
                        "view_id": fingerprint([m.view_id, row["revision"]]),
                        "findings": [*changes, *(m.findings or ())],
                        "night_status": "ready",
                        "next_date": (at.date() + timedelta(days=1)).isoformat()
                        if at.date() < week.LAST
                        else None,
                        "next_time": MOMENTS[progress.moment + 1]
                        if progress.moment + 1 < len(MOMENTS)
                        else None,
                    }
                )
            }
        )
    facts = _facts(db, row, at, context, day)
    passages = mira.authorized_notes(db, row, at)
    items = json.loads(row["exercise"]) if passages and row["exercise"] else []
    ready = bool(items and recall.valid(items, passages))
    quiet = (
        progress.quiet_leads
        or progress.state == "quiet"
        or (continuity.enabled(db) and continuity.quiet_day(db, at))
    )
    facts.update(
        week.project(
            db,
            at,
            facts,
            ready,
            quiet=quiet,
        )
    )
    personal_offer = None
    if facts.get("continuity"):
        activities = continuity.projects(
            db,
            at,
            facts,
            opening=progress.moment == 0,
            quiet=quiet,
            deferred=progress.later_idea,
            competing=ready and progress.state in ("active", "paused"),
        )
        for index, (finding, surface) in enumerate(activities):
            if finding.personal and not any(
                i.get("idea_id") == finding.id for i in facts["items"]
            ):
                facts["findings"] = [
                    f.model_copy(update={"linked_idea": finding.personal.title})
                    if f.linked_key == finding.id
                    else f
                    for f in facts["findings"]
                ]
            facts["findings"].append(finding)
            if index == 0 and surface in ("offer", "suggest"):
                facts["suggested_id"] = finding.id
            if index == 0 and surface == "offer":
                personal_offer = finding.id
    choices = _choices(context, at, facts, ready, progress)
    if facts.get("continuity") and continuity.discovery_enabled(db):
        # These are requested, built-in activities. Add their live evidence
        # after the independent project choice, with no invitation rights.
        declined = {
            r[0] for r in db.execute("SELECT finding_id FROM research_declined")
        }
        visible = []
        for choice in choices:
            option = ideas.explain_option(context, at, facts, choice.model_dump())
            if option and not choice.completed:
                if option.id in declined:
                    continue
                facts["findings"].append(option)
            visible.append(choice)
        choices = visible
    bridge = next((i for i in choices if i.id == "bridge"), None)
    fits = bool(bridge and bridge.can_start)
    # The calendar is still open. A nudge would spend the last chance to act.
    # Include the same transition buffer as a normal activity. Manual choices
    # remain available in Schedule, and no calendar hold is created.
    suggested = next(
        (i for i in choices if i.can_start and not i.scheduled_at and not i.completed),
        None,
    )
    budget = max(
        bridge.minutes if fits and bridge else 0, suggested.minutes if suggested else 0
    )
    pause = any(
        f.logistics
        and f.logistics.last_start
        and at
        <= datetime.fromisoformat(f.logistics.last_start)
        < at + timedelta(minutes=budget + BUFFER)
        for f in facts.get("findings", [])
    )
    state = progress.state
    # A pending activity cannot outlive the notes or permission. If the
    # opening closes, retain the place but show no new prompt.
    if personal_offer:
        phase = "offer"
    elif not ready:
        phase = (
            "unavailable"
            if progress.moment == 1
            and state not in ("later", "quiet")
            and not progress.offset
            else "brief"
        )
    elif state == "idle":
        phase = (
            "offer"
            if progress.moment > 0
            and not facts.get("continuity")
            and bridge
            and fits
            and not bridge.scheduled_at
            and not pause
            and not progress.quiet_leads
            and facts.get("night_status", "ready") == "ready"
            else "brief"
        )
    elif state == "active" and not fits:
        phase = "paused"
    else:
        phase = state
    exercise = None
    if ready:
        current = items[progress.index]
        visible = phase == "active"
        revealed = visible and progress.revealed
        exercise = _Exercise(
            title=bridge.title if bridge else "Bridge practice",
            minutes=bridge.minutes if bridge else DURATION,
            total=len(items),
            index=progress.index,
            prompt=current["prompt"] if visible else None,
            answer=current["answer"] if revealed else None,
            source=current["source"] if revealed else None,
            feedback=current["feedback"] if revealed else None,
        )
    if product:
        from .live import date_reminders

        if reminders := date_reminders(db, at):
            facts["findings"] = [*reminders, *(facts.get("findings") or ())]
    result = MorningDay(
        **day.model_dump(),
        morning=Morning(
            # External edits need not advance the simulated clock. Bind screen
            # positions to this exact ordered set of visible entries as well.
            view_id=fingerprint(
                [
                    at.isoformat(),
                    row["revision"],
                    facts["items"],
                    [(f.id, f.version) for f in facts.get("findings") or ()],
                    [i.model_dump() for i in choices],
                ]
            ),
            name=context["profile"]["preferred_name"],
            at=at.isoformat(),
            revision=row["revision"],
            phase=phase,
            nudge=(personal_offer or "bridge") if phase == "offer" else None,
            brief_quiet=quiet,
            suggestions_paused=pause,
            ideas=choices,
            next_time=MOMENTS[progress.moment + 1]
            if progress.moment + 1 < len(MOMENTS)
            else None,
            exercise=exercise,
            can_start=bool(personal_offer)
            or (ready and fits and phase not in ("active", "done")),
            **facts,
        ),
    )
    if product:
        from . import personal_day

        return personal_day.enrich(db, result)
    return result


def _transition(
    db: sqlite3.Connection,
    p: _Progress,
    current: MorningDay,
    change: ChangeMorning,
    path: Path,
    *,
    product: bool,
) -> _Progress:
    m = current.morning
    if change.revision != m.revision:
        raise HTTPException(409, "This morning changed. Review the latest step.")
    if product:
        from . import personal_day

        if personal_day.owns(change):
            personal_day.change(db, current, change)
            return p
    action = change.action
    if action in ("keep_update", "undo_update"):
        item = next(
            (
                f
                for f in m.findings or []
                if f.record and (f.id, f.version) == (change.finding_id, change.version)
            ),
            None,
        )
        if (
            not item
            or (
                action == "keep_update"
                and not update_review.matches(
                    path, m.revision, item, change.update_text, change.keep_token
                )
            )
            or not task_updates.change(
                db, datetime.fromisoformat(m.at), item, change.update_text
            )
        ):
            raise HTTPException(409, "This update changed. Review the latest task.")
        return p
    if action in ("answer_gap", "skip_gap"):
        item = next(
            (
                f
                for f in m.findings or []
                if (f.id, f.version) == (change.finding_id, change.version)
            ),
            None,
        )
        score = None
        if change.score:
            first, second = change.score.split("/")
            score = int(first), int(second)
        if not item or not initiative.record(db, item, m.at, score):
            raise HTTPException(409, "This question changed. Check the latest brief.")
        return p.model_copy(update={"quiet_leads": action == "skip_gap"})
    if action in ("handled", "ready_at"):
        item = next(
            (
                f
                for f in m.findings or []
                if (f.id, f.version) == (change.finding_id, change.version)
            ),
            None,
        )
        ready_at = m.at[:10] + "T" + change.time + ":00" if change.time else None
        if not item or not practical.respond(
            db, item, datetime.fromisoformat(m.at), ready_at=ready_at
        ):
            raise HTTPException(409, "This decision changed. Check the latest brief.")
        return p.model_copy(
            update={"quiet_leads": p.quiet_leads or action == "handled"}
        )
    if action == "dismiss_finding":
        if not any(
            (
                f.research
                or f.comparison
                or f.logistics
                or f.personal
                or f.kind == "investigation"
            )
            and f.id == change.finding_id
            and f.version == change.version
            for f in m.findings or []
        ):
            raise HTTPException(409, "This finding changed. Check the latest brief.")
        db.execute("INSERT INTO research_declined VALUES(?)", (change.finding_id,))
        if practical.enabled(db):
            db.execute("DELETE FROM practical_work WHERE id=?", (change.finding_id,))
            db.execute(
                "DELETE FROM practical_response WHERE id=?", (change.finding_id,)
            )
        if initiative.enabled(db):
            db.execute(
                "DELETE FROM initiative_answers WHERE id=?", (change.finding_id,)
            )
            db.execute("DELETE FROM initiative_work WHERE id=?", (change.finding_id,))
            if any(
                f.id == change.finding_id
                and f.initiative
                and f.initiative.surface == "brief"
                for f in m.findings or []
            ):
                return p.model_copy(update={"quiet_leads": True})
        return p
    if action == "edit_item":
        if m.phase == "active":
            raise HTTPException(409, "Pause the current question first.")
        item = next((i for i in m.items if i.item_id == change.item_id), None)
        if not item or not change.time:
            raise HTTPException(409, "This item changed. Check today’s schedule.")
        expires = None
        if item.idea_id:
            source = next((i for i in m.ideas if i.id == item.idea_id), None)
            if not source:
                raise HTTPException(409, "This activity is no longer available.")
            expires = source.expires_at
        placement.edit(
            db,
            item=item.model_dump(),
            title=change.title,
            start=change.time,
            minutes=change.minutes,
            now=datetime.fromisoformat(m.at),
            items=[i.model_dump() for i in m.items],
            allow_due_start=m.practical,
            expires_at=expires,
        )
        return p
    if change.idea_id:
        if m.phase == "active":
            raise HTTPException(409, "Pause the current question first.")
        key = change.idea_id
        link = f"{m.at[:10]}/{key}" if m.night_status else key
        if action == "remove":
            # Unlink only calendar entries created here, even after a source disappears.
            if not any(i.idea_id == key for i in m.items):
                raise HTTPException(409, "This activity isn't on today's calendar.")
            placement.remove(db, idea_id=link)
            return p
        idea = next((i for i in m.ideas if i.id == key and not i.completed), None)
        if not idea:
            raise HTTPException(409, "This activity is no longer available.")
        if action == "place" and change.time:
            duration = change.minutes or idea.minutes
            begin = datetime.fromisoformat(f"{m.at[:10]}T{change.time}")
            if (
                idea.expires_at
                and (begin + timedelta(minutes=duration)).isoformat() > idea.expires_at
            ):
                raise HTTPException(
                    409,
                    "Choose a time before the exam."
                    if key == "bridge"
                    else "Choose an earlier time for this activity.",
                )
            placement.schedule(
                db,
                idea_id=link,
                title=idea.title,
                minutes=duration,
                allow_due_start=m.practical,
                start=change.time,
                now=datetime.fromisoformat(m.at),
                items=[item.model_dump() for item in m.items],
            )
            return p
        if action == "complete" and key != "bridge":
            return p.model_copy(update={"completed": [*p.completed, key]})
        raise HTTPException(409, "Finish the questions to complete this activity.")
    if action == "reset":
        task_updates.clear(db)
        if practical.enabled(db):
            db.execute("DELETE FROM practical_response")
        if m.continuity:
            db.execute("DELETE FROM personal_invites")
        if initiative.enabled(db):
            db.execute("DELETE FROM initiative_answers")
        if research.enabled(db):
            # Only the explicit reset of this fictional scenario restores dismissed leads.
            db.execute("DELETE FROM research_declined")
        return _Progress()
    if action == "next_day" and m.next_date and m.phase != "active":
        # A pause keeps the exact question. A decline or quiet request is scoped to today.
        state = p.state if p.state in ("done", "paused") else "idle"
        return p.model_copy(
            update={
                "offset": p.offset + 1,
                "moment": 0,
                "state": state,
                "quiet_leads": False,
                "later_idea": None,
            }
        )
    if action == "advance" and p.moment + 1 < len(MOMENTS) and m.phase != "active":
        return p.model_copy(update={"moment": p.moment + 1})
    if m.continuity and m.nudge and action in ("later", "quiet"):
        if action == "later":
            return p.model_copy(update={"later_idea": m.nudge})
        return p.model_copy(update={"quiet_leads": True})
    if (
        m.can_start
        and m.exercise
        and any(i.id == "bridge" and i.can_start for i in m.ideas)
    ):
        if action == ("resume" if m.phase == "paused" else "start"):
            return p.model_copy(update={"state": "active"})
        if m.phase == "offer" and action in ("later", "quiet"):
            return p.model_copy(update={"state": action})
    if m.phase == "active" and m.exercise:
        if action == "pause":
            return p.model_copy(update={"state": "paused"})
        if action == "reveal" and not p.revealed:
            return p.model_copy(update={"revealed": True})
        if action == "next" and p.revealed:
            if p.index + 1 == m.exercise.total:
                return p.model_copy(update={"state": "done", "revealed": False})
            return p.model_copy(update={"index": p.index + 1, "revealed": False})
    raise HTTPException(409, "This step is no longer available. Check Today again.")


def _remember_invite(db, morning: Morning):
    # Allocate only this window, even across restarts or a correction.
    if morning.continuity and morning.nudge:
        db.execute(
            "INSERT OR IGNORE INTO personal_invites VALUES(?,?)",
            (morning.nudge, morning.at),
        )


def access(
    path: Path,
    change: ChangeMorning | None = None,
    *,
    after_prepare: int | None = None,
    product: bool = False,
) -> MorningDay:
    try:
        with closing(sqlite3.connect(path, timeout=5)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute(
                "BEGIN IMMEDIATE" if change or after_prepare is not None else "BEGIN"
            )
            row = db.execute("SELECT * FROM morning_demo WHERE id=1").fetchone()
            if not row:
                raise ValueError("Missing demo")
            p = _Progress.model_validate_json(row["progress"])
            view = _view(db, row, p, product=product)
            if change is None:
                if after_prepare == view.morning.revision:
                    _remember_invite(db, view.morning)
                return view
            p = _transition(db, p, view, change, path, product=product)
            if (
                change.action in ("next_day", "reset")
                and (
                    decision.enabled(db)
                    or initiative.enabled(db)
                    or continuity.enabled(db)
                )
            ) or (change.action == "advance" and continuity.enabled(db)):
                at = datetime.fromisoformat(
                    f"{week.FIRST + timedelta(days=p.offset)}T{MOMENTS[p.moment]}"
                )
                decision_notes.sync(db, at)
                demo_calendar.sync(db, at)
                task_updates.retire(db, at)
            updated = db.execute(
                "UPDATE morning_demo SET progress=?,revision=revision+1 WHERE id=1 RETURNING *",
                (p.model_dump_json(),),
            ).fetchone()
            result = _view(db, updated, p, product=product)
            _remember_invite(db, result.morning)
            return result
    except (placement.Conflict, service.Conflict) as exc:
        raise HTTPException(409, str(exc)) from exc
    except service.Unavailable as exc:
        raise HTTPException(503, str(exc)) from exc
    except Problem as exc:
        raise HTTPException(422, str(exc)) from exc
    except (
        sqlite3.Error,
        ValidationError,
        ValueError,
        KeyError,
        TypeError,
        IndexError,
    ) as exc:
        raise HTTPException(
            503, "This morning could not be checked. Please try again."
        ) from exc


def decision_answer(path: Path, text: str, *, model: str | None = None) -> str:
    """Same scope and current evidence as Today. Never feed old turns to the model."""
    if not text.strip() or len(text) > 500:
        return "Ask one short question about the comparison in Today."

    def current():
        day = access(path).morning
        return next((f for f in day.findings or () if f.comparison), None)

    item = current()
    if not item:
        return "There’s no current comparison to discuss. Check Today for what’s available."
    reply = week_reply.answer(item, text, model=model)
    if current() != item:
        return "The evidence changed while I was checking. Open Today for the latest comparison."
    return reply.answer


def install(app: FastAPI, prefix: str, path: Path, *, product: bool = False) -> None:
    if product:
        from . import routes

        routes.install(app, prefix, path, product=True)
    else:

        @app.get(f"{prefix}/day")
        def read_morning(response: Response, offset: int = 0) -> MorningDay:
            if offset != 0:
                raise HTTPException(422, "This demo covers one morning.")
            response.headers["Cache-Control"] = "no-store"
            return access(path)

    @app.post(f"{prefix}/day/morning")
    def change_morning(response: Response, body: ChangeMorning) -> MorningDay:
        response.headers["Cache-Control"] = "no-store"
        shared = product and getattr(app.state, "shared_preparation", False)
        if not shared and body.action == "next_day":
            current = access(path, product=product).morning
            if (
                current.next_date
                and current.revision == body.revision
                and current.phase != "active"
            ):
                week.prepare(
                    path,
                    date.fromisoformat(current.next_date),
                    model=getattr(app.state, "week_model", None),
                )
        result = access(path, body, product=product)
        opening = body.action in ("next_day", "reset")
        if (opening or body.action == "advance") and hasattr(app.state, "pin_morning"):
            app.state.pin_morning(result.morning.at)
        if shared:
            if opening or body.action == "advance":
                app.state.daily_worker.run()
                return access(path, product=True)
            return result
        # A later explicit clock step retries incomplete checks. GET stays read-only.
        if (
            opening or body.action == "advance"
        ) and result.morning.night_status == "partial":
            for prepare in (
                decision.prepare,
                initiative.prepare,
                practical.prepare,
                continuity.prepare,
            ):
                prepare(
                    path,
                    datetime.fromisoformat(result.morning.at),
                    model=getattr(app.state, "week_model", None),
                )
            result = access(
                path, after_prepare=result.morning.revision, product=product
            )
        if (opening or body.action == "advance") and getattr(
            app.state, "local_project", False
        ):
            investigation.prepare(
                path, model=getattr(app.state, "week_model", None), publish_local=True
            )
            result = access(path, product=product)
        return result

    @app.post(f"{prefix}/day/ask")
    def ask(response: Response, body: week_reply.Question) -> week_reply.Reply:
        response.headers["Cache-Control"] = "no-store"

        def resolve():
            current = access(path, product=product).morning
            if current.revision == body.revision:
                for item in current.findings or []:
                    if (item.id, item.version) == (body.id, body.version):
                        return item, [
                            f.summary.partition(" · ")[0]
                            for f in current.findings or []
                            if f.record and f.id != item.id
                        ]
            raise HTTPException(409, "This finding changed. Check the latest brief.")

        item, others = resolve()
        model = getattr(app.state, "week_model", None)
        report = task_report.clarified_text(
            item, others, body.prior_report, body.question
        )
        direct = (
            None if body.prior_report else update_review.progress_reply(item, report)
        )
        outcome = (
            "keep"
            if direct
            else (
                task_report.assess(item, report, others, model=model)
                if item.record
                else None
            )
        )
        if outcome == "keep":
            result = week_reply.Reply(
                answer=(
                    "I can keep this open and show the activity when it fits."
                    if direct == "pending"
                    else "I can keep that with this task. Your original notes will stay as they are."
                ),
                sources=[],
                record_reply="update",
                can_keep=True,
                reviewed_text=report if report != body.question else None,
                keep_token=update_review.token(path, body.revision, item, report),
            )
        elif outcome in ("who", "which"):
            result = week_reply.Reply(
                answer=task_report.clarification(item, others, outcome),
                sources=[],
                clarify=outcome,
            )
        elif outcome == "open" and others and update_review.valid_text(report):
            result = week_reply.Reply(
                answer="I’ll leave this task as it is. I haven’t changed your notes or schedule.",
                sources=[],
            )
        else:
            result = week_reply.answer(item, body.question, model=model)
        # Never hold a database transaction while waiting for the model.
        if resolve() != (item, others):
            raise HTTPException(409, "The projects changed. Check the latest brief.")
        return result
