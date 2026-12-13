"""Per-document one-liner (KC): a short "what is this document" line, generated at
ingest by the local model.

It's the **verify + evidence** signal in conflict detection — embedding similarity
*trips* the tripwire, the title *corroborates* (similar titles → likely a version;
"Auto Policy" vs "Home Policy" → siblings the centroids blur) and gives the human a
one-glance basis to decide. Because it's model-generated (fuzzy) it never *gates* — a
bad title can't hide a conflict.

Runs in the background worker, so we can use the full generation model and a careful
prompt (accuracy over latency). Grounded: it must only name what the text shows.
"""

from ..models import gateway

_SAMPLE_CHARS = 4000  # the opening of the document is plenty to name it

_TITLE_SYSTEM = (
    "You name documents. Given the text of ONE document, reply with a single short "
    "line (at most 12 words) naming what it is — its kind and specific subject, e.g. "
    "'Geico auto insurance policy for 2024' or 'Resume — Jane Doe, software engineer'. "
    "Use ONLY what the text shows; never invent names, dates, or numbers. No preamble, "
    "no quotes, no trailing punctuation — just the line."
)


def make_title(text: str) -> str:
    """A one-line description of the document, or '' if the text is empty / the model
    is unreachable (titling must never fail an ingest). Asked of the model chosen in
    Settings as of the call. A call that gave the model to a person's call raises the
    gateway's `Preempted`: the title is not '' then, it is not known yet."""
    sample = text.strip()[:_SAMPLE_CHARS]
    if not sample:
        return ""
    try:
        out = gateway.chat(
            [
                {"role": "system", "content": _TITLE_SYSTEM},
                {"role": "user", "content": sample},
            ],
            model=gateway.primary_model(),
            purpose="ingest_title",
            lane="background",  # the ingestion worker: nobody is waiting on a title
            options={"temperature": 0, "num_predict": 40},
        ).content
    except gateway.Preempted:
        raise  # not now: the worker gives the file back for a later run
    except Exception:  # noqa: BLE001 — titling must never fail an ingest; empty is fine
        return ""
    if not out.strip():
        return ""
    return out.strip().splitlines()[0].strip().strip("\"'").rstrip(".")[:300]
