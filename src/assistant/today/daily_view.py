"""Show what the daily look-up found as typed Today entries, on both clocks."""

import json
from datetime import datetime, timedelta

from . import daily
from .findings import Finding, Source, WebNote, fingerprint


def enrich(db, day):
    row = daily.read(db)
    if not row and not day.morning.live:
        return day
    state = row["state"] if row and json.loads(row["preferences"])["topics"] else "off"
    if state == "ready" and row["checked_day"] != day.date:
        state = "idle"
    day = day.model_copy(
        update={"morning": day.morning.model_copy(update={"preparation_state": state})}
    )
    studies = daily.found(db)
    if not studies:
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
