"""Translate prepared evidence into the same typed Today entries on both clocks."""

import json
from datetime import datetime, timedelta

from . import daily, investigate
from .findings import Correction, Finding, Personal, Source, WebNote, fingerprint


def enrich(db, day):
    row = daily.read(db)
    if not row and not day.morning.live:
        return day
    state = row["state"] if row and json.loads(row["preferences"])["enabled"] else "off"
    if state == "ready" and row["checked_day"] != day.date:
        state = "idle"
    day = day.model_copy(
        update={"morning": day.morning.model_copy(update={"preparation_state": state})}
    )
    projects, studies = daily.current(db)
    if not projects and not studies:
        return day
    m = day.morning
    at = datetime.fromisoformat(m.at)
    expires = (at + timedelta(days=1)).date().isoformat() + "T00:00:00"
    findings = list(m.findings or ())
    for item in studies.values():
        if item["day"] != day.date:
            continue
        findings.append(
            Finding(
                id="research-" + fingerprint(item["summary"])[:32],
                kind="study",
                version=fingerprint(item),
                summary=item["summary"],
                expires_at=expires,
                sources=[Source(**s) for s in item["sources"]],
                web=WebNote(
                    insight=item["insight"],
                    next_step=item["next_step"],
                    limit=item["limit"],
                    checked_on=item["day"],
                ),
            )
        )
    # Recent intentions and explicit next steps take priority over older work.
    # A short opening may surface a different project without changing progress.
    active = [p for p in projects if not p["done"]]
    # Within a day favor the longer guided activity when there is
    # room. Recency breaks ties between equally long starting points.
    active.sort(
        key=lambda p: (bool(p["next_step"]), p["at"][:10], p["minutes"], p["at"]),
        reverse=True,
    )
    for item in active:
        key = item["key"]
        action = item["action"].strip().rstrip(".?!")
        title = action[:1].upper() + action[1:]
        quote = Source(title="Your conversation", text=item["quote"])
        sources = [Source(**source) for source in item["sources"]]
        question = "Did I " + action + "?"
        version = fingerprint(item)
        next_step = item["next_step"]
        # Match on this machine only. A suggestion can use a checked public
        # result, but its private wording can never become search terms.
        terms = investigate._terms(action)
        study = next(
            (
                s
                for topic, s in studies.items()
                if len(terms & investigate._terms(topic)) >= 2
            ),
            None,
        )
        if study:
            sources.extend(Source(**s) for s in study["sources"])
            version = fingerprint([version, study])
        correction = (
            Correction(text=next_step, at=item["changed"]) if next_step else None
        )
        check_sources = [Source(title="Progress check", text=question)]
        check_sources.extend(sources[1:] or [sources[0]])
        check_sources.append(quote)
        findings.append(
            Finding(
                id="check-" + key,
                kind="investigation",
                record="answer",
                summary=question,
                correction=correction,
                linked_idea=title,
                version=version,
                sources=check_sources,
                expires_at=expires,
            )
        )
        minutes = 5 if next_step else item["minutes"]
        reason = "From your latest progress update." if next_step else item["reason"]
        steps = [next_step] if next_step else item["steps"]
        if study and not next_step:
            steps = [*steps, study["next_step"]]
        personal = Personal(
            title=next_step or title,
            minutes=minutes,
            steps=steps,
            rationale=reason,
            material=quote.text,
            timing="A suggested starting time, based on your current schedule.",
        )
        findings.append(
            Finding(
                id=key,
                idea_id=key,
                kind="personal",
                personal=personal,
                web=WebNote(
                    insight=study["insight"],
                    next_step=study["next_step"],
                    limit=study["limit"],
                    checked_on=study["day"],
                )
                if study
                else None,
                correction=correction,
                summary=title,
                sources=sources,
                expires_at=expires,
                version=version,
            )
        )
    return day.model_copy(
        update={
            "morning": m.model_copy(
                update={
                    "findings": findings,
                    "night_status": "ready",
                    "continuity": True,
                    "view_id": fingerprint(
                        [m.view_id, [(f.id, f.version) for f in findings]]
                    ),
                }
            )
        }
    )
