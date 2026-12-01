"""The suggestion trigger (Lesson 9.3): one email in → a proposed reminder, or silence.

This is the first time the assistant acts on its *own* initiative: a background scan
reads new mail, and when an email carries a real dated commitment it proposes an
`add_reminder` for the user's approval. Each proposal is a job thread in the Inbox,
paused on that `add_reminder`. Nothing runs unapproved.

The hard part is not the plumbing — it is *precision*. A proactive assistant that
proposes on junk gets muted, so a missed commitment is cheaper than a false one. Two
layers enforce that: the PROMPT biases the model toward silence (the ceiling), and a
CODE guard refuses anything ungrounded or undated (the floor a prompt can't give).

The model reads; its count is not trusted. It says whether there is a commitment,
describes it, and copies the words that state the date. The day is worked out from those
words on the calendar (`dates.days_named`), from the day the email was sent: the model's
own date put one reminder in three on a day the email rules out. It is still asked for
that date, and the instruction is otherwise as it was: without the question it flagged
mail it should pass over and copied worse phrases (measured on `evals --suggest`).

Reuses the structured-extraction pattern from `memory/` — a tool-call the model fills,
validated by pydantic, then dropped unless a literal quote backs it.
"""

import logging
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from pydantic import BaseModel, ValidationError

from ..agent import engine
from ..conversations import record, store
from ..models import gateway
from ..storage import APP_DB_PATH
from ..tools import mail
from . import dates

log = logging.getLogger(__name__)


class _Report(BaseModel):
    """What is kept of the model's report on one email. Its own date (`when`) is not:
    the day is worked out from `evidence`."""

    has_commitment: bool
    what: str = ""  # "Hiking with Mark at the island trailhead, 8 AM"
    evidence: str = ""  # the words of the email that state the date, copied


@dataclass(frozen=True)
class Proposal:
    """A reminder worth proposing: the model's description, the email's own words for
    the day, and the day those words name."""

    what: str
    when: str  # "YYYY-MM-DD", worked out from `evidence` by `dates.days_named`
    evidence: str


# The structured-output channel: we hand the model ONE tool and let it fill the fields.
# Tool-call (not forced JSON) parses cleanly here on both the primary (Spark-X2.6) and
# qwen3.5: short single-email inputs fire the call reliably (unlike the long-transcript
# distiller, which needs forced JSON). Validated on the commitments eval — Spark matched
# qwen's precision and beat its recall, so no forced-JSON conversion is needed.
REPORT_TOOL = {
    "type": "function",
    "function": {
        "name": "report_commitment",
        "description": "Report whether this email contains a dated commitment for Emma.",
        "parameters": {
            "type": "object",
            "properties": {
                "has_commitment": {
                    "type": "boolean",
                    "description": "True only if a real, dated commitment for Emma is present.",
                },
                "what": {
                    "type": "string",
                    "description": "Short description of the commitment (who/what/where).",
                },
                "when": {
                    "type": "string",
                    "description": "The commitment's calendar date as YYYY-MM-DD, resolved from the email.",
                },
                "evidence": {
                    "type": "string",
                    "description": "The exact phrase, copied verbatim from the email, that states the date.",
                },
            },
            "required": ["has_commitment", "what", "when", "evidence"],
        },
    },
}

# ---- KERNEL: the precision-first instruction (the ceiling) ----
SUGGEST_SYSTEM = """You scan ONE email and report, via report_commitment, whether it \
contains a concrete dated commitment that Emma should be reminded about.

Today is {today}.

Set has_commitment = true ONLY when BOTH hold:
- the email is a genuine event, meeting, or personal commitment for Emma, from a real \
person (not a company blast); and
- it names a specific date, a relative date you can resolve against today (e.g. \
"Saturday 18th", "next Wednesday", "tomorrow"), or a relative period like "this \
weekend" or "next weekend" — resolve a weekend to its Saturday.

Set has_commitment = false for: promotions, marketing, newsletters, event offers, \
social-network notifications, security or verification codes, two-factor codes, \
password resets and other automated system mail; and for any request that has no date \
("when you get a chance", "sometime soon").

When has_commitment = true:
- what: a short phrase — who, what, where.
- when: the resolved calendar date as YYYY-MM-DD.
- evidence: copy, word for word, the phrase in the email that states the date.

When unsure, set has_commitment = false. A wrong reminder is worse than a missed one, \
because a noisy assistant gets switched off."""


def _reported(message: dict) -> _Report | None:
    """Pull the one report_commitment tool-call out and validate it. Any deviation
    (no call, wrong name, bad shape) -> None: no clean signal means stay silent."""
    calls = message.get("tool_calls") or []
    if len(calls) != 1:
        return None
    fn = calls[0].get("function", {})
    if fn.get("name") != "report_commitment" or not isinstance(
        fn.get("arguments"), dict
    ):
        return None
    try:
        return _Report.model_validate(fn["arguments"])
    except ValidationError:
        return None


def propose_reminder(email: dict, *, today: str, model: str) -> Proposal | None:
    """One email -> a proposal its own words back, or None (propose nothing).

    Precision floor (the code guard a prompt can't replace): keep the proposal only if
    the model flagged a commitment and named something, the words it copied for the day
    literally stand in the email, those words name a day on the calendar counted from
    the day the email was sent, and that day has not passed on `today`. Where the words
    allow several days, the nearest one still ahead is proposed.

    The model call is a background one: this is the unattended scan, nobody is waiting.
    An email too long for the model's window raises the gateway's `ContextOverflow`.
    """
    text = mail.format_email(email)
    message = gateway.chat(
        [
            {"role": "system", "content": SUGGEST_SYSTEM.format(today=today)},
            {"role": "user", "content": f"<email>\n{text}\n</email>"},
        ],
        model=model,
        purpose="suggest",
        lane="background",
        tools=[REPORT_TOOL],
        options={"temperature": 0, "num_predict": 300},
    ).message

    report = _reported(message)
    if report is None or not report.has_commitment:
        return None  # model reported nothing, or an unparseable report
    what, evidence = report.what.strip(), report.evidence.strip()
    if not what:
        return None  # a commitment with no description is not actionable
    if not evidence or evidence not in text:
        return (
            None  # grounding: the words for the day come from the email, not the model
        )
    try:
        sent = date.fromisoformat(str(email["timestamp"])[:10])
    except ValueError:
        log.warning("email [%s] has no readable sending date", email["id"])
        return None  # nothing to count the day from
    ahead = [
        day
        for day in dates.days_named(evidence, sent)
        if day >= date.fromisoformat(today)
    ]
    if not ahead:
        return None  # the words name no day, contradict the calendar, or it has passed
    return Proposal(what=what, when=ahead[0].isoformat(), evidence=evidence)


# ============================================================================
# GLUE (tutor-written): the background scan that turns one-email proposals into a
# real behavior — read unread mail, dedup, cap, and open a job thread per hit.
# ============================================================================

SUGGEST_JOB_ID = "suggest-reminders"

# The message of a suggestion's turn. Fixed text: a stranger's words (the email's
# subject, the evidence phrase) never go into a user message. They reach the model only
# inside the email's tool result, fenced as untrusted, and the Inbox reads them from the
# thread's `suggestion` note, which the model never reads.
SUGGEST_TEXT = (
    "An unread email looks like it holds a dated commitment. It is read right after this "
    "message, and a reminder for it is proposed for the user's approval. After the "
    "decision, say in one short sentence what happened."
)

# Every thread of this job is read for dedup. They expire after
# `harvest.JOB_THREAD_TTL`, and a scan opens at most `cap` of them.
_THREADS_READ = 10_000


def _key(date: str, text: str) -> tuple[str, str]:
    return date, text.strip().lower()


def _covered(path: Path) -> tuple[set[str], set[tuple[str, str]]]:
    """What a scan does not propose again.

    The ids of the emails that already have a suggestion thread, whatever was decided on
    it (waiting, approved or declined): an email is proposed from once while that thread
    exists, however the model would word it on another day, and it is not read by the
    model again. And the (date, lowercased text) of every reminder and of every
    `add_reminder` this job has asked for, so a commitment the user already holds is
    not proposed from a second email."""
    emails: set[str] = set()
    keys: set[tuple[str, str]] = set()
    with closing(sqlite3.connect(path)) as db:
        try:
            for text, date in db.execute("SELECT text, date FROM reminders"):
                keys.add(_key(date, text))
        except sqlite3.OperationalError:
            pass  # no reminders table yet (fresh DB) -> nothing to dedup against
    for thread in store.list_threads(jobs=True, limit=_THREADS_READ, db_path=path):
        if thread.job_id != SUGGEST_JOB_ID:
            continue
        for entry in record.entries(thread.thread_id, db_path=path):
            if entry.kind == "note" and entry.payload["what"] == "suggestion":
                emails.add(entry.payload["data"]["email_id"])
            elif entry.kind == "assistant":
                for request in entry.payload["requests"]:
                    if request["name"] == "add_reminder":
                        args = request["arguments"]
                        keys.add(_key(args.get("date", ""), args.get("text", "")))
    return emails, keys


def _propose(email: dict, proposal: Proposal, path: Path) -> str:
    """Open the job thread of one proposal and run its turn to the pause: the email is
    read (`get_email`), then `add_reminder` waits for the user's decision. No model call
    is made here. Returns the thread id."""
    thread_id = store.create_thread(
        title=f"Reminder: {proposal.what}", job_id=SUGGEST_JOB_ID, db_path=path
    )
    record.append_note(
        thread_id,
        None,
        "suggestion",
        {
            "email_id": str(email["id"]),
            "subject": email["subject"],
            "sender": email["sender"],
            "evidence": proposal.evidence,
        },
        db_path=path,
    )
    for _ in engine.run_turn(
        thread_id,
        SUGGEST_TEXT,
        surface=f"job:{SUGGEST_JOB_ID}",
        settings=engine.Settings(tools=(), lane="background"),
        requests=[
            {"name": "get_email", "arguments": {"email_id": str(email["id"])}},
            {
                "name": "add_reminder",
                "arguments": {"text": proposal.what, "date": proposal.when},
            },
        ],
        db_path=path,
    ):
        pass
    return thread_id


def scan_inbox(
    *, model: str, today: str, cap: int = 5, path: Path = APP_DB_PATH
) -> int:
    """Read unread email and propose reminders, each as a job thread waiting for the
    user's decision. Returns how many were proposed.

    Three precision protections beyond the kernel's own guard:
    - dedup: skip an email that already has a suggestion, before the model reads it,
      and a proposal a reminder already covers (`_covered`);
    - cap: never propose more than `cap` per run, so a flood of mail can't spam the Inbox;
    - taint: the email is read in the proposal's own turn, so the approval carries the
      'read untrusted content' mark the Inbox shows before you approve.
    """
    emails, seen = _covered(path)
    proposed = 0
    unread = sorted(
        (e for e in mail.inbox() if not e["read"]),
        key=lambda e: e["timestamp"],
        reverse=True,
    )
    for email in unread:
        if proposed >= cap:
            break
        if str(email["id"]) in emails:
            continue  # it has its suggestion: waiting, approved or declined
        try:
            proposal = propose_reminder(email, today=today, model=model)
        except gateway.ContextOverflow as exc:
            # One email too long for the model to read. The server used to cut it down
            # silently; now it is refused. Skip that email, loudly, rather than let it
            # abort this scan — and every later one, for as long as it stays unread.
            log.warning("suggestion scan skipped email [%s]: %s", email["id"], exc)
            continue
        if proposal is None:
            continue
        key = _key(proposal.when, proposal.what)
        if key in seen:
            continue  # already a reminder, or proposed from another email
        _propose(email, proposal, path)
        seen.add(key)
        proposed += 1
    log.info(
        "suggestion scan proposed %d reminder(s) from %d unread", proposed, len(unread)
    )
    return proposed
