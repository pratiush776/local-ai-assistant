"""Per-document primary date (K1): the single date a document is *about* — a policy's
effective date, an invoice's date, the date a letter is dated — as distinct from
`created_at`, which is when *we* ingested it (re-ingesting a 2019 policy today must not
make it "recent").

Model-extracted at ingest, grounded, best-effort. Like the title it is a *fuzzy* signal
that never gates and never fails an ingest: no clear date => "". It feeds temporal
reasoning ("my latest policy", "the newer bill") and gives the conflict Review panel a
principled newer/older cue. Stored normalised to an ISO `YYYY-MM-DD` string so dates
sort and compare as plain text.

Runs in the background worker beside the title, so it can use the full generation model
and a careful, grounded prompt (accuracy over latency).
"""

import re
from datetime import date

from ..models import gateway

_SAMPLE_CHARS = 4000  # the opening of the document carries the date it is dated with

_DATE_SYSTEM = (
    "You find the single date a document is primarily about — its effective date, its "
    "issue date, or the date it is dated with. Reply with ONLY that date in the form "
    "YYYY-MM-DD. If only a month is given use the 1st (YYYY-MM-01); if only a year, use "
    "YYYY-01-01. If the document shows no such date, reply exactly: none. Use ONLY a "
    "date the text actually shows — never guess or infer one. No other words."
)

_FULL = re.compile(r"(\d{4})-(\d{2})-(\d{2})")
_YEAR_MONTH = re.compile(r"(\d{4})-(\d{2})(?!\d)")
_YEAR = re.compile(r"(\d{4})")


def _normalize(out: str) -> str:
    """Pull an ISO date out of the model's reply, padding a bare month/year to the 1st,
    and validate it is a real calendar date. Anything else -> '' (no date)."""
    line = out.strip().splitlines()[0].strip() if out.strip() else ""
    if not line or line.lower().startswith("none"):
        return ""
    m = _FULL.search(line)
    if m:
        iso = m.group(0)
    elif (m := _YEAR_MONTH.search(line)) is not None:
        iso = f"{m.group(1)}-{m.group(2)}-01"
    elif (m := _YEAR.search(line)) is not None:
        iso = f"{m.group(1)}-01-01"
    else:
        return ""
    try:
        date.fromisoformat(iso)  # reject 2024-13-40 and friends
    except ValueError:
        return ""
    return iso


def extract_date(text: str) -> str:
    """The one date the document is about as ISO `YYYY-MM-DD`, or '' if the text is
    empty, the model is unreachable, or no date is shown (dating must never fail an
    ingest). Asked of the model chosen in Settings as of the call. A call that gave the
    model to a person's call raises the gateway's `Preempted`: the date is not known
    yet."""
    sample = text.strip()[:_SAMPLE_CHARS]
    if not sample:
        return ""
    try:
        out = gateway.chat(
            [
                {"role": "system", "content": _DATE_SYSTEM},
                {"role": "user", "content": sample},
            ],
            model=gateway.primary_model(),
            purpose="ingest_date",
            lane="background",  # the ingestion worker: nobody is waiting on a date
            options={"temperature": 0, "num_predict": 16},
        ).content
    except gateway.Preempted:
        raise  # not now: the worker gives the file back for a later run
    except Exception:  # noqa: BLE001 — dating must never fail an ingest; empty is fine
        return ""
    return _normalize(out)
