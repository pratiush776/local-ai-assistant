"""Phase 5 — the harvest floor: a retired thread's person-facts become People notes,
silently only when it is unmistakably safe, otherwise an ask the user approves in the
Inbox, and otherwise nothing is lost.

The distiller tags each takeaway with a `subject` — the user, or a person they name.
A fact about a person comes here, and the routing is DETERMINISTIC (principle 4 — never
the model's judgement):

  1. Already in the consent ledger (silent-written, asked, declined or voided)? Do
     nothing — a re-harvest, however it rewords the fact, acts on it at most once, and a
     removed person's fact never returns.
  2. Else, when the silent branch is on AND every guard below holds, add the note now and
     record it (the morning brief shows it):
       - the thread read no outside (stranger-written) text;
       - the fact's verbatim evidence sits in ONE of the user's OWN messages (not an
         assistant line a prior injection could have written, not a long text they
         pasted, and not in a message with a quoted block), with no injection
         scaffolding in it;
       - the subject names exactly ONE person in the store by exact or whole-token name;
       - a CONFIRMED handle in their own words of THAT SAME message resolves to exactly
         that one person.
     The same-message, same-person rule is what stops a second contact's address elsewhere
     in the thread aiming the note at the wrong person.
  3. Else, when the subject still names exactly one person, propose the note as an ask the
     user approves in the Inbox (a job thread paused on `update_person`, with an origin
     cue; a tainted source is flagged, never silent).
  4. Else — the fact is about nobody the store curates — it falls back to memory, as it
     did before People, so a takeaways-only thread loses nothing. The ledger check in (1)
     comes first, so a deleted person's fact does not sneak back this way.

A silent note (2) lands in the People lane, which everyday search treats as trusted and
unfenced; its safety net is the brief's "what I learned".
"""

import logging
import re
from collections.abc import Callable

from ..agent import security
from ..people import store as people
from ..tools import store as toolstore
from . import record
from . import store as convstore

log = logging.getLogger(__name__)

# The silent branch (guard 2), ON per the PM's call (D2): a person-fact from the user's own
# words about a confirmed contact, in a clean thread, is saved without asking, and surfaced
# the next morning in the brief's "what I learned" (the safety net). The measured residual —
# a short header-less paste (under `agent.notes.PASTED_CHARS`) quoting a REAL confirmed
# handle — passes the guards; it shows in that brief and is deletable. Everything else is
# still an ask or memory.
SILENT_HARVEST_ENABLED = True

HARVEST_JOB_ID = "people-harvest"

# At most this many asks per harvested thread, so one long conversation can't flood the
# Inbox. A person-fact past the cap falls back to memory rather than being dropped.
ASK_CAP = 5

# Lines that mark a message as quoting or pasting someone else's text rather than being the
# user's own words. A confirmed handle inside such a block is not the user vouching for it,
# so the fact goes to an ask even when every other silent guard holds. (A header-less paste
# still slips this — the measured residual the PM weighs before the silent branch goes on.)
_QUOTED = re.compile(
    r"(?im)^\s*(from|to|cc|bcc|sent|subject|date|reply-to)\s*:|^\s*>|\bwrote:\s*$"
)

# The fixed message of an ask's turn — no stranger text ever reaches the model; the fact is
# the assistant's own distilled words, scripted straight into the write it pauses on.
_ASK_TEXT = (
    "A fact about a person came up in an earlier conversation. Adding it to their People "
    "profile waits for your approval below. After the decision, say in one short sentence "
    "what happened."
)


def thread_is_clean(entries: list[record.Entry]) -> bool:
    """True when nothing stranger-written was ever read in this thread — no tool result
    that actually ran was recorded untrusted. Mirrors the engine's per-turn taint test
    (`agent.engine._tainted`) but over the WHOLE thread, since a fact distilled from one
    turn may have been shaped by untrusted text read in another."""
    return not any(
        e.kind == "tool" and not e.payload["trusted"] and e.payload["ms"] is not None
        for e in entries
    )


def _fold(text: str) -> str:
    return re.sub(r"\s+", " ", str(text).strip())


def _evidence_host(
    evidence: str, messages: list[convstore.Message]
) -> convstore.Message | None:
    """The user's OWN message that contains the verbatim evidence, or None. A fact is the
    user's own only when its grounding quote sits in their own words of a single message —
    an assistant line (which a prior injection could have written) never counts, nor does
    a long text they pasted."""
    folded = _fold(evidence)
    if not folded:
        return None
    for m in messages:
        if m.role == "user" and folded in _fold(m.own):
            return m
    return None


def decide_fact(
    subject: str,
    evidence: str,
    messages: list[convstore.Message],
    *,
    clean: bool,
) -> int | None:
    """The one person to silently write to, or None (→ ask or fall back). Every guard of
    step 2 must hold; the host-message rule ties the fact, its grounding and the confirming
    handle to the same user message and the same single person. A handle that stands only
    in a text they pasted is not the user vouching for it; a quoted header or injection
    scaffolding anywhere in the message, pasted or not, rules the silent write out."""
    if not clean:
        return None
    host = _evidence_host(evidence, messages)
    if host is None:
        return None
    if security.has_injection_markers(host.content) or _QUOTED.search(host.content):
        return None
    named = people.resolve_exact(subject)
    if named is None:
        return None
    confirmed_here = {
        pid
        for addr in security.addresses(host.own)
        if (pid := people.resolve_confirmed(addr)) is not None
    }
    return named if confirmed_here == {named} else None


def _write_silently(
    source: str,
    subject: str,
    essence: str,
    evidence: str,
    person_id: int,
    *,
    check_source: Callable[[], None] | None = None,
) -> str:
    """Add the note and bind its accepted ledger row in ONE transaction, so a crash leaves
    neither (an unbound note would dupe on the next harvest). The embedding is computed
    first, outside the transaction. A row already present means a prior harvest wrote it —
    do nothing."""
    text = essence.strip()
    embedding = people._embed_note(text)  # best-effort, outside the transaction
    with toolstore.connect() as conn:
        rec = people.record_proposal(
            source=source,
            evidence=evidence,
            subject=subject,
            kind="note",
            person_id=person_id,
            payload={"note": text},
            state="accepted",
            conn=conn,
        )
        if not rec["new"]:
            return "handled"
        if check_source is not None:
            check_source()  # after embedding, under the proposal's write lock
        people._insert_note(conn, person_id, text, source=source, embedding=embedding)
    return "silent"


def _open_ask_thread(
    source_thread_id: str,
    subject: str,
    essence: str,
    person_id: int,
    *,
    evidence: str,
    tainted: bool,
    db_path,
) -> str:
    """Open the ask's job thread and run its turn to the pause: `update_person` adds the
    note and waits for the user's decision (its `asks` is True). No model call is made. The
    origin cue — the source thread, the person, the user's own sentence the fact came from,
    and whether that source was tainted — rides in a `people_harvest` note the Inbox
    surfaces as the item's `about`, so the card can show where the fact came from. The
    model never reads it."""
    from ..agent import engine  # lazy: the floor loads without the turn loop

    title = f"A note about {subject}"
    if tainted:
        title = f"⚠ {title} — from a thread that read outside content"
    thread_id = convstore.create_thread(
        title=title, job_id=HARVEST_JOB_ID, db_path=db_path
    )
    record.append_note(
        thread_id,
        None,
        "people_harvest",
        {
            "source_thread": source_thread_id,
            "subject": subject,
            "note": essence.strip(),
            "evidence": evidence.strip(),
            "tainted": tainted,
        },
        db_path=db_path,
    )
    for _ in engine.run_turn(
        thread_id,
        _ASK_TEXT,
        surface=f"job:{HARVEST_JOB_ID}",
        settings=engine.Settings(tools=(), lane="background"),
        requests=[
            {
                "name": "update_person",
                "arguments": {"person_id": person_id, "note": essence.strip()},
            }
        ],
        db_path=db_path,
    ):
        pass
    return thread_id


def _ask(
    source_thread_id: str,
    source: str,
    subject: str,
    essence: str,
    evidence: str,
    person_id: int,
    *,
    tainted: bool,
    db_path,
    check_source: Callable[[], None] | None = None,
) -> str:
    """Propose the note as an Inbox ask. Record the pending ledger row, then open the
    paused thread; if opening fails, delete the row so the fact is retried cleanly rather
    than suppressed by an orphan (the row and the surfaced ask stand or fall together)."""
    with toolstore.connect() as conn:
        rec = people.record_proposal(
            source=source,
            evidence=evidence,
            subject=subject,
            kind="note",
            person_id=person_id,
            payload={"note": essence.strip()},
            state="pending",
            conn=conn,
        )
        if not rec["new"]:
            return "handled"
        if check_source is not None:
            check_source()
    try:
        _open_ask_thread(
            source_thread_id,
            subject,
            essence,
            person_id,
            evidence=evidence,
            tainted=tainted,
            db_path=db_path,
        )
    except Exception:
        people.delete_proposal(rec["id"])
        raise
    return "asked"


def harvest_fact(
    thread: convstore.Thread,
    messages: list[convstore.Message],
    entries: list[record.Entry],
    *,
    subject: str,
    essence: str,
    evidence: str,
    can_ask: bool,
    db_path,
    check_source: Callable[[], None] | None = None,
) -> str:
    """Route one person-fact. Returns 'silent', 'asked', 'handled' (already in the ledger,
    or the cap/compensation left nothing to do), or 'fallback' (write it to memory, as
    before People). The ledger check is first, so a re-harvest and a removed person are
    both honoured before any new write."""
    source = f"thread:{thread.thread_id}"
    if (
        people.proposal_state(people.proposal_key(source, evidence, subject))
        is not None
    ):
        return "handled"

    clean = thread_is_clean(entries)
    if SILENT_HARVEST_ENABLED:
        target = decide_fact(subject, evidence, messages, clean=clean)
        if target is not None:
            return _write_silently(
                source, subject, essence, evidence, target, check_source=check_source
            )

    named = people.resolve_exact(subject)
    if named is not None and can_ask:
        return _ask(
            thread.thread_id,
            source,
            subject,
            essence,
            evidence,
            named,
            tainted=not clean,
            db_path=db_path,
            check_source=check_source,
        )
    return "fallback"
