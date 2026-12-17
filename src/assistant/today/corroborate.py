"""Compare permitted local publications about one opportunity.

The caller supplies the shared reference, original publishing organization and
typed facts. Free text can be cited but cannot change the terms of the offer.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from unicodedata import normalize

from assistant.agent.security import has_injection_markers


@dataclass(frozen=True)
class Verdict:
    state: Literal["confirmed", "uncertain", "blocked", "missing"]
    reason: str
    records: list[dict]


_COMMON = {"id", "ref", "publisher", "title", "start", "end", "cost_cents"}
_NOTICE = _COMMON | {"text"}
_REPORT = _COMMON | {"published", "valid_until", "status", "detail"}


def _key(value: str) -> str:
    """Collapse superficial differences in a byline or a copied excerpt."""
    return "".join(c for c in normalize("NFKC", value).casefold() if c.isalnum())


def _stamp(value: str) -> datetime:
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is not None or stamp.isoformat(timespec="seconds") != value:
        raise ValueError
    return stamp


def _cents(value: int) -> bool:
    return type(value) is int and value >= 0


def _validate(row: dict, keys: set[str]) -> None:
    if not isinstance(row, dict) or row.keys() != keys or not _cents(row["cost_cents"]):
        raise ValueError
    for key in keys - {"cost_cents"}:
        text = row[key]
        if (
            not isinstance(text, str)
            or len(text) > 1000
            or not text.isprintable()
            or not _key(text)
            or has_injection_markers(text)
        ):
            raise ValueError
    if _stamp(row["start"]) >= _stamp(row["end"]):
        raise ValueError
    if "status" in keys and row["status"] not in {"open", "cancelled", "full"}:
        raise ValueError


def _current(ref: str, records: list[dict], now: datetime) -> list[dict]:
    """Keep simultaneous revisions. Expiring a correction never revives its predecessor."""
    latest: dict[str, list[dict]] = {}
    for row in records:
        if not isinstance(row, dict):
            raise TypeError
        if row["ref"] != ref or _stamp(row["published"]) > now:
            continue
        publisher = _key(row["publisher"])
        group = latest.setdefault(publisher, [])
        if group and row["published"] > group[0]["published"]:
            group.clear()
        if not group or row["published"] == group[0]["published"]:
            group.append(row)

    current = []
    for group in latest.values():
        for row in group:
            if _stamp(row["valid_until"]) <= now:
                continue
            _validate(row, _REPORT)
            current.append(row)
    # Source order is part of the brief version, even when reporting a dispute.
    return sorted(current, key=lambda r: (_key(r["publisher"]), sorted(r.items())))


def check(
    notice: dict, records: list[dict], *, as_of: datetime, budget_cents: int
) -> Verdict:
    """One independent publication must support the listing. Any dispute matters."""
    try:
        _validate(notice, _NOTICE)
        if not isinstance(records, list) or not _cents(budget_cents):
            raise ValueError
        if as_of >= _stamp(notice["start"]):
            return Verdict("missing", "The listed start time has passed.", [])
        current = _current(notice["ref"], records, as_of)
    except (KeyError, TypeError, ValueError):
        return Verdict("missing", "I couldn’t verify the source details.", [])

    origins = {}
    for row in current:
        publisher = _key(row["publisher"])
        if publisher in origins:
            previous = origins[publisher]
            fields = ("start", "end", "cost_cents", "status", "detail")
            if any(row[f] != previous[f] for f in fields):
                return Verdict(
                    "uncertain", "One source has conflicting updates.", current
                )
        else:
            origins[publisher] = row

    reports = list(origins.values())
    for status, reason in (
        ("cancelled", "A current source reports a cancellation."),
        ("full", "A current source says all places are taken."),
    ):
        if any(row["status"] == status for row in reports):
            return Verdict("blocked", reason, reports)
    if any((r["start"], r["end"]) != (notice["start"], notice["end"]) for r in reports):
        return Verdict("uncertain", "The published times disagree.", reports)
    if any(r["cost_cents"] != notice["cost_cents"] for r in reports):
        return Verdict("uncertain", "The published prices disagree.", reports)

    # Copies and same-origin updates can flag a problem but cannot confirm a lead.
    origin = _key(notice["publisher"])
    seen = {_key(notice["text"])}
    if origin in origins:
        seen.add(_key(origins[origin]["detail"]))
    independent = []
    for row in reports:
        excerpt = _key(row["detail"])
        if row["id"] != notice["id"] and excerpt not in seen:
            independent.append(row)
            seen.add(excerpt)
    if not independent:
        return Verdict("missing", "I couldn’t find a current independent source.", [])
    if notice["cost_cents"] > budget_cents:
        return Verdict("blocked", "The price is above your budget.", independent)
    return Verdict("confirmed", "The sources agree on the time and price.", independent)
